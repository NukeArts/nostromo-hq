"""QA GÖDEL Check adversarial & regression tests for TKT-0004 dashboard declutter."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle
from tests._test_helpers import contrast_ratio as _contrast_ratio


class _IdAndAssetAuditParser(HTMLParser):
    """Collect all element IDs, classes, and external URLs from index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.classes: list[str] = []
        self.external_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if value is None:
                continue
            if name == "id":
                self.all_ids.append(value)
            elif name == "class":
                self.classes.extend(value.split())
            elif name in {"href", "src"} and re.match(r"^(?:https?:)?//", value.strip(), re.I):
                self.external_urls.append(value)


def _make_client(tmp_path: Path, telemetry_file: Path | None = None) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path / "workspaces",
            telemetry_file=telemetry_file or (tmp_path / "runs.jsonl"),
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _extract_js_function(js_source: str, func_name: str) -> str:
    """Extract a named JS function block via balanced brace scanning."""
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Function {func_name!r} not found in app.js"
    start = match.start()
    idx = match.end() - 1
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    in_line_comment = False
    in_block_comment = False
    escaped = False

    while idx < len(js_source):
        ch = js_source[idx]
        nxt = js_source[idx + 1] if idx + 1 < len(js_source) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                idx += 1
        elif in_single:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "'":
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_template:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "`":
                in_template = False
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                idx += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                idx += 1
            elif ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "`":
                in_template = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return js_source[start : idx + 1]
        idx += 1

    raise AssertionError(f"Unclosed braces in JS function {func_name!r}")


def _extract_css_rule_block(css_source: str, selector: str) -> str:
    """Extract the declaration block for an exact standalone CSS selector."""
    pattern = re.compile(rf"(?:\A|\}}\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css_source)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


def test_note_clamping_boundaries_unbroken_tokens_newlines_empty_and_xss_safety(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Verify clamp thresholds, unbroken tokens, empty guards & XSS safety."""
    runs_file = tmp_path / "runs.jsonl"
    unbroken_token = "https://example.invalid/" + ("a" * 300)
    xss_payload = "<img src=x onerror=alert(1)><script>window.__xss=1</script> " + ("x" * 160)
    short_multi_line = "line1\nline2\nline3"
    rows = [
        {
            "ts": "2026-12-09T18:00:01+01:00",
            "project": "nostromo-hq",
            "role": "qa",
            "status": "pass",
            "notes": xss_payload,
        },
        {
            "ts": "2026-12-09T18:00:02+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": unbroken_token,
        },
        {
            "ts": "2026-12-09T18:00:03+01:00",
            "project": "nostromo-hq",
            "role": "boss",
            "status": "ok",
            "notes": short_multi_line,
        },
        {
            "ts": "2026-12-09T18:00:04+01:00",
            "project": "nostromo-hq",
            "role": "ui-grader",
            "status": "pass",
            "notes": "   \r\n\t  ",
        },
    ]
    runs_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    client = _make_client(tmp_path, telemetry_file=runs_file)
    tel_resp = client.get("/api/telemetry")
    assert tel_resp.status_code == 200
    tel_data = tel_resp.json()
    assert tel_data["total_runs"] == 4
    notes_returned = {r["role"]: r["notes"] for r in tel_data["runs"]}
    assert notes_returned["qa"] == xss_payload
    assert notes_returned["dev"] == unbroken_token
    assert notes_returned["boss"] == short_multi_line

    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Zero unsafe DOM sinks anywhere in app.js.
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "srcdoc",
        "javascript:",
    ):
        assert sink not in js, f"Forbidden DOM/script sink found in app.js: {sink}"

    # Zero external URLs across HTML and CSS.
    parser = _IdAndAssetAuditParser()
    parser.feed(html)
    assert parser.external_urls == []
    assert re.search(r"https?://", css) is None

    # Empty/null/whitespace normalization and CRLF handling in JS clamp helpers.
    norm_fn = _extract_js_function(js, "normalizeClampText")
    assert "rawText === null || rawText === undefined" in norm_fn
    assert 'replace(/\\r\\n?/g, "\\n").trim()' in norm_fn

    clamp_fn = _extract_js_function(js, "createClampableNote")
    assert "if (!normalized)" in clamp_fn
    assert "if (needsClamp)" in clamp_fn

    # Unbroken single-token strings wrap cleanly inside 78ch without blowing out layout.
    for selector in (".note-text", ".md-prose p", ".md-prose li", ".md-prose .md-blockquote"):
        block = _extract_css_rule_block(css, selector)
        assert "max-width: 78ch;" in block
        assert "overflow-wrap: anywhere;" in block
        assert "word-break: break-word;" in block

    for outer_selector in (".boss-reasoning-text", ".boss-dialogue-msg-body"):
        outer_block = _extract_css_rule_block(css, outer_selector)
        assert "max-width: 100%;" in outer_block
        assert "overflow-wrap: anywhere;" in outer_block
        assert "word-break: break-word;" in outer_block

    # Wide Markdown tables and fenced code blocks remain unconstrained by 78ch.
    for wide_selector in (
        ".md-preview .md-table-wrap",
        ".md-preview .md-code-block",
        ".md-prose .md-table-wrap",
        ".md-prose .md-code-block",
    ):
        wide_block = _extract_css_rule_block(css, wide_selector)
        assert "78ch" not in wide_block


def test_single_run_empty_and_hundred_run_agent_boundaries_and_dedup_fallback(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Verify 0, 1, and 100 agent runs plus null/mismatched latest_run fallback."""
    runs_file = tmp_path / "runs.jsonl"
    # boss: 0 runs; dev: 1 run; qa: 100 runs; ui-grader: 0 runs
    entries: list[dict[str, str]] = [
        {
            "ts": "2026-12-09T12:00:00+01:00",
            "project": "nostromo-hq",
            "role": "dev",
            "status": "ok",
            "notes": "Single dev run note " + ("z" * 180),
        }
    ]
    for i in range(100):
        entries.append(
            {
                "ts": f"2026-12-09T10:{i // 60:02d}:{i % 60:02d}+01:00",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass" if i % 2 == 0 else "fail",
                "notes": f"QA run #{i} " + ("n" * 160),
            }
        )
    runs_file.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

    client = _make_client(tmp_path, telemetry_file=runs_file)
    agents_resp = client.get("/api/agents")
    assert agents_resp.status_code == 200
    by_role = {a["role"]: a for a in agents_resp.json()["agents"]}

    # 0 runs (boss)
    assert by_role["boss"]["total_runs"] == 0
    assert by_role["boss"]["latest_run"] is None
    assert by_role["boss"]["runs"] == []

    # Exactly 1 run (dev): latest_run === runs[0]
    assert by_role["dev"]["total_runs"] == 1
    assert len(by_role["dev"]["runs"]) == 1
    assert by_role["dev"]["latest_run"] == by_role["dev"]["runs"][0]

    # 100 runs (qa): bounded to MAX_AGENT_RUNS=50 while preserving total_runs=100
    assert by_role["qa"]["total_runs"] == 100
    assert len(by_role["qa"]["runs"]) == 50
    assert by_role["qa"]["latest_run"] == by_role["qa"]["runs"][0]
    assert by_role["qa"]["pass_count"] == 50
    assert by_role["qa"]["fail_count"] == 50

    # Verify JS handles 0 runs, 1 run at row 1, 100 runs disclosed, and latest_run fallback.
    js = client.get("/static/app.js").text
    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert "if (historyRuns.length === 0)" in agent_fn
    assert 'el("h4", "agent-subsection-title", "Run History")' in agent_fn
    assert "Showing ${visibleHistoryRuns.length} of ${historyRuns.length} runs" in agent_fn
    assert "run-row-latest" in agent_fn
    assert "Earlier Runs" not in agent_fn
    assert "if (historyRuns.length > DEFAULT_AGENT_RUNS_LIMIT)" in agent_fn


def test_state_persistence_duplicate_timestamps_filter_shrink_and_r_shortcut(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Verify collision-safe keys, filter->0 safety, DOM parity & R shortcut."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Every HTML id is unique and every document.getElementById(...) in app.js exists in index.html.
    parser = _IdAndAssetAuditParser()
    parser.feed(html)
    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate IDs found in index.html"
    js_ids = set(re.findall(r'document\.getElementById\("([^"]+)"\)', js))
    assert js_ids - set(parser.all_ids) == set()

    # Zero leftover file-chip soup in HTML or JS.
    assert "file-chip" not in parser.classes
    assert "file-chip" not in js

    # Duplicate timestamps get distinct keys via content hash + per-render duplicate counter.
    tel_fn = _extract_js_function(js, "renderTelemetry")
    telemetry_row_fn = _extract_js_function(js, "buildTelemetryRunRow")
    assert "const seenSignatures = new Map();" in tel_fn
    assert "nextDuplicateIndex(seenSignatures, buildRunSignature(run))" in telemetry_row_fn
    assert 'buildRunNoteKey("overview", run, dupIdx)' in telemetry_row_fn

    # Filtering down to 0 matching runs clears and hides the disclosure bar.
    empty_branch = tel_fn.split("if (runs.length === 0)", 1)[1].split("return;", 1)[0]
    assert "renderTelemetryDisclosureBar(runs, visibleRuns, isExpanded);" in empty_branch
    disclosure_fn = _extract_js_function(js, "renderTelemetryDisclosureBar")
    assert "runs.length <= DEFAULT_OVERVIEW_TELEMETRY_LIMIT" in disclosure_fn
    assert "replaceNodeChildren(bar);" in disclosure_fn
    assert 'bar.classList.add("hidden");' in disclosure_fn

    # R shortcut stays active on Show more / disclosure buttons / <details><summary>
    # and stays suppressed only on editable inputs/selects/textareas/contentEditable.
    editable_fn = _extract_js_function(js, "isEditableElement")
    assert '"INPUT"' in editable_fn
    assert '"SELECT"' in editable_fn
    assert '"TEXTAREA"' in editable_fn
    assert '"BUTTON"' not in editable_fn
    assert '"SUMMARY"' not in editable_fn
    assert '"DETAILS"' not in editable_fn

    # Hover contrast for muted metadata and accent toggles still passes WCAG AA (>= 4.5:1).
    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    assert _contrast_ratio(palette["--text-muted"], palette["--bg-hover"]) >= 4.5
    assert _contrast_ratio(palette["--accent"], palette["--bg-hover"]) >= 4.5


def test_boss_crew_log_details_programmatic_sync_does_not_poison_toggle_state(
    tmp_path: Path,
) -> None:
    """DEF-1 Regression: Programmatic .open sync must not fire persistent toggle overrides."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    crew_controls_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("renderBossCrewControls", "_renderBossCrewLogPanel")
    )
    bind_events_fn = "\n".join(
        _extract_js_function(js, name) for name in ("bindEvents", "bindBossDialogueEvents")
    )

    # Extract the bossCrewLogDetails toggle listener block inside bindEvents().
    listener_match = re.search(
        r'els\.bossCrewLogDetails\.addEventListener\(\s*"toggle"\s*,\s*\(\)\s*=>\s*\{(.*?)\}\s*\)\s*;',
        bind_events_fn,
        re.DOTALL,
    )
    assert listener_match is not None, "Expected toggle listener on els.bossCrewLogDetails"
    listener_body = listener_match.group(1)

    # Programmatic `.open = shouldOpen` in renderBossCrewControls queues a native HTML `toggle`
    # event whenever `.open` transitions (e.g., switching from a running ticket to an inactive
    # ticket flips true -> false). Without a programmatic-sync guard checked by the `toggle`
    # listener, switching tickets silently poisons `state.bossCrewLogExpanded[ticketId] = false`
    # and breaks auto-open when a crew later starts running on that ticket.
    has_programmatic_guard_in_render = (
        "els.bossCrewLogDetails.open !== shouldOpen" in crew_controls_fn
        or "bossCrewLogSync" in crew_controls_fn
        or "programmatic" in crew_controls_fn.lower()
        or "syncing" in crew_controls_fn.lower()
    )
    has_programmatic_guard_in_listener = (
        "bossCrewLogSync" in listener_body
        or "programmatic" in listener_body.lower()
        or "syncing" in listener_body.lower()
        or "dataset." in listener_body
    )
    assert has_programmatic_guard_in_render and has_programmatic_guard_in_listener, (
        "DEF-1: renderBossCrewControls mutates els.bossCrewLogDetails.open programmatically "
        "without guarding the native HTML 'toggle' listener, poisoning state.bossCrewLogExpanded "
        "on ticket switches and breaking auto-open for active running crews."
    )


def test_clamp_toggle_click_uses_visible_dom_state_after_fifo_eviction(
    tmp_path: Path,
) -> None:
    """DEF-2 Regression: Clicking 'Show less' collapses on first click after FIFO eviction."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    for fn_name, expected_expr in (
        ("createClampableNote", "!textEl.classList.contains(clampClass)"),
        ("applyClampToMarkdownElement", "!bodyEl.classList.contains(clampClass)"),
        ("createClampableMarkdown", "!bodyEl.classList.contains(clampClass)"),
    ):
        fn_src = _extract_js_function(js, fn_name)
        click_match = re.search(
            r'toggleBtn\.addEventListener\(\s*"click"\s*,\s*\(\)\s*=>\s*\{(.*?)\}\s*\)\s*;',
            fn_src,
            re.DOTALL,
        )
        assert click_match is not None, f"Expected click handler on toggleBtn in {fn_name}"
        click_body = click_match.group(1)
        assert "state.expandedNotes.has(key)" not in click_body, (
            f"DEF-2: {fn_name} click handler reads state.expandedNotes.has(key) instead of the "
            f"visible DOM state ({expected_expr}), causing FIFO-evicted "
            "expanded notes to ignore the first 'Show less' click."
        )
        assert expected_expr in click_body


def test_cycle2_boss_crew_log_state_machine_and_null_prototype_soundness(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6 (Cycle 2): Verify DEF-1 ordering, key normalization, and null-proto maps."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    crew_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("renderBossCrewControls", "_renderBossCrewLogPanel")
    )
    start_fn = _extract_js_function(js, "handleStartCrewClick")
    bind_fn = "\n".join(
        _extract_js_function(js, name) for name in ("bindEvents", "bindBossDialogueEvents")
    )
    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    refresh_fn = _extract_js_function(js, "refreshDashboard")

    # 1. renderBossCrewControls stamps dataset.ticketId BEFORE checking/mutating .open,
    #    and records dataset.programmaticOpen BEFORE mutating .open.
    stamp_idx = crew_fn.index("els.bossCrewLogDetails.dataset.ticketId = ticketIdKey;")
    guard_idx = crew_fn.index("if (els.bossCrewLogDetails.open !== shouldOpen)")
    mark_idx = crew_fn.index(
        "els.bossCrewLogDetails.dataset.programmaticOpen = String(shouldOpen);"
    )
    open_idx = crew_fn.index("els.bossCrewLogDetails.open = shouldOpen;")
    assert stamp_idx < guard_idx < mark_idx < open_idx

    # 2. toggle listener unconditionally consumes programmaticOpen BEFORE checking match,
    #    and prefers dataset.ticketId over mutable state.selectedBossTicketId.
    listener_match = re.search(
        r'els\.bossCrewLogDetails\.addEventListener\(\s*"toggle"\s*,\s*\(\)\s*=>\s*\{(.*?)\}\s*\)\s*;',
        bind_fn,
        re.DOTALL,
    )
    assert listener_match is not None
    listener_body = listener_match.group(1)
    read_idx = listener_body.index("els.bossCrewLogDetails.dataset.programmaticOpen")
    del_idx = listener_body.index("delete els.bossCrewLogDetails.dataset.programmaticOpen;")
    cmp_idx = listener_body.index("expectedProgrammatic === String(els.bossCrewLogDetails.open)")
    assert read_idx < del_idx < cmp_idx
    assert "els.bossCrewLogDetails.dataset.ticketId ||" in listener_body

    # 3. handleStartCrewClick leaves bossCrewLogExpanded untouched (collapsed by default).
    assert "state.bossCrewLogExpanded" not in start_fn

    # 4. bossAgentDetails is never programmatically mutated inside renderAgentView or refresh,
    #    preventing the same toggle-event poisoning trap on the secondary Boss disclosure.
    assert "bossAgentDetails.open" not in agent_fn
    assert "bossAgentDetails.open" not in refresh_fn

    # 5. All five disclosure maps use Object.create(null) so keys like "toString"/"__proto__"
    #    cannot inherit truthy Object.prototype properties.
    for map_name in (
        "agentRunsExpanded",
        "workloadsExpanded",
        "workspaceBoardExpanded",
        "bossCrewLogExpanded",
        "bossThreadExpanded",
    ):
        assert f"{map_name}: Object.create(null)," in js


def test_cycle2_adversarial_long_branch_prototype_name_and_workload_containment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 7 (Cycle 2): Long branch, 'toString' repo name & workload command containment."""
    ws_dir = tmp_path / "workspaces"
    repo_dir = ws_dir / "toString"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / ".agent-board" / "screenshots").mkdir(parents=True)
    (repo_dir / ".agent-board" / "SPEC.md").write_text("# spec\n", encoding="utf-8")
    (repo_dir / ".agent-board" / "DESIGN.md").write_text("# design\n", encoding="utf-8")
    (repo_dir / ".agent-board" / "screenshots" / "mobile-390x844.png").write_bytes(b"png")

    long_branch = (
        "feat/TKT-9999-adversarial-extremely-long-branch-name-"
        "that-must-truncate-cleanly-inside-mobile-390px-card"
    )

    from nostromo_hq.collectors._git_trust import GIT_HARDENING_FLAGS

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, f"{long_branch}\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(
                cmd,
                0,
                (
                    "deadbeef12345678\x1fAdversarial long branch test\x1f"
                    "2026-12-09T18:30:00+01:00\x1fQA\n"
                ),
                "",
            )
        raise AssertionError(f"Unexpected git command: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    client = _make_client(tmp_path)
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    ws_data = ws_resp.json()
    assert ws_data["status"] == "ok"
    assert len(ws_data["projects"]) == 1
    proj = ws_data["projects"][0]
    assert proj["name"] == "toString"
    assert proj["branch"] == long_branch
    assert len(proj["agent_board_files"]) == 3

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Full flex-shrink chain prevents mobile protrusion on long branch or container badges.
    for selector in (
        ".workspace-card",
        ".workspace-top",
        ".workspace-name",
        ".workspace-badges",
        ".workload-item",
    ):
        assert "min-width: 0;" in _extract_css_rule_block(css, selector)

    # display: inline-block is required so text-overflow: ellipsis actually triggers on pills.
    badge_pill_block = _extract_css_rule_block(css, ".workspace-badges .badge")
    assert "display: inline-block;" in badge_pill_block
    assert "max-width: 100%;" in badge_pill_block
    assert "overflow: hidden;" in badge_pill_block
    assert "text-overflow: ellipsis;" in badge_pill_block

    # Hover tooltips expose branch and clamped container names via dark-mode data-tooltip.
    ws_fn = "\n".join(
        _extract_js_function(js, name) for name in ("renderWorkspaces", "buildWorkspaceCard")
    )
    assert "setCustomTooltip(branchBadge, project.branch);" in ws_fn
    container_fn = _extract_js_function(js, "createWorkloadContainerItem")
    assert (
        "setCustomTooltip(identNode, truncateWorkloadTooltip(displayName, tipLimit));"
        in container_fn
    )

    # Workload command box truncates on 1 line with click-to-expand & overflow-wrap: anywhere.
    cmd_box_block = _extract_css_rule_block(css, ".workload-command")
    assert "line-height: 1.45;" in cmd_box_block
    assert "max-height:" not in cmd_box_block
    assert "overflow-y: auto;" not in cmd_box_block
    cmd_text_block = _extract_css_rule_block(css, ".workload-command-text")
    assert "text-overflow: ellipsis;" in cmd_text_block
    assert "overflow: hidden;" in cmd_text_block
    assert "overflow-wrap: anywhere;" in cmd_text_block
    cmd_fn = _extract_js_function(js, "createWorkloadCommandBox")
    assert "const commandStr = String(text ||" in cmd_fn
    assert 'el("span", "workload-command-text", commandStr)' in cmd_fn


def test_cycle2_static_cache_parity_css_balance_and_no_stale_v3_refs(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8 (Cycle 2): Verify hash byte parity, no-cache headers, and CSS balance."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", index_resp.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", index_resp.text)
    assert css_match is not None
    assert js_match is not None

    css_v6_resp = client.get(css_match.group(0))
    css_raw_resp = client.get("/static/styles.css")
    js_v6_resp = client.get(js_match.group(0))
    js_raw_resp = client.get("/static/app.js")

    for resp in (index_resp, css_v6_resp, css_raw_resp, js_v6_resp, js_raw_resp):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert css_v6_resp.content == css_raw_resp.content
    assert js_v6_resp.content == js_raw_resp.content
    assert css_match.group(1) == hashlib.sha256(css_raw_resp.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_raw_resp.content).hexdigest()[:8]

    # CSS brace balance check catches stray edits or unclosed media queries.
    css = css_v6_resp.text
    assert css.count("{") == css.count("}") and css.count("{") > 0
