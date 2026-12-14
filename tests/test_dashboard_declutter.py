"""Deterministic unit tests for dashboard declutter, clamping & disclosures (TKT-0004)."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle


class _DeclutterHtmlParser(HTMLParser):
    """Inspect structural markup, badge discipline, and disclosure elements in index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.section_classes_in_order: list[str] = []
        self.details_ids: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        attr_map = dict(attrs)
        elem_id = attr_map.get("id")
        if elem_id:
            self.elements_by_id[elem_id] = (lower_tag, attr_map)
        if lower_tag == "section" and attr_map.get("class"):
            self.section_classes_in_order.append(str(attr_map["class"]))
        if lower_tag == "details" and elem_id:
            self.details_ids.append(elem_id)
        if (
            lower_tag == "link"
            and (attr_map.get("rel") or "").lower() == "stylesheet"
            and attr_map.get("href")
        ):
            self.stylesheets.append(str(attr_map["href"]))
        if lower_tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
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


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6, f"Expected 6-digit hex color, got {hex_color!r}"
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def test_index_html_declutter_structure_disclosures_and_badge_restraint(tmp_path: Path) -> None:
    """Verify v6 asset URLs, Overview panel order, Boss disclosures, and badge restraint."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"

    parser = _DeclutterHtmlParser()
    parser.feed(resp.text)

    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    css_plain = client.get("/static/styles.css")
    js_plain = client.get("/static/app.js")
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )

    # Overview places Active Agent Workloads (Row 2 strip) before Agent Telemetry (Row 3).
    workloads_idx = next(
        i for i, cls in enumerate(parser.section_classes_in_order) if "panel-workloads" in cls
    )
    telemetry_idx = next(
        i for i, cls in enumerate(parser.section_classes_in_order) if "panel-telemetry" in cls
    )
    assert workloads_idx < telemetry_idx

    # Progressive disclosure containers exist and Boss secondary disclosures start collapsed.
    assert "boss-crew-log-details" in parser.details_ids
    assert "boss-agent-details" in parser.details_ids
    assert "open" not in parser.elements_by_id["boss-agent-details"][1]
    assert "open" not in parser.elements_by_id["boss-crew-log-details"][1]
    assert "telemetry-disclosure-bar" in parser.elements_by_id
    assert "boss-ticket-list-disclosure" in parser.elements_by_id
    assert "boss-dialogue-disclosure-bar" in parser.elements_by_id
    assert "boss-ticket-description-actions" in parser.elements_by_id

    # Boss ticket detail header keeps project and type IDs as quiet inline text, not badges.
    project_tag, project_attrs = parser.elements_by_id["boss-ticket-project"]
    type_tag, type_attrs = parser.elements_by_id["boss-ticket-type"]
    key_tag, key_attrs = parser.elements_by_id["boss-ticket-key"]
    status_tag, status_attrs = parser.elements_by_id["boss-ticket-status"]

    assert project_tag == "span"
    assert type_tag == "span"
    assert key_tag == "span"
    assert status_tag == "span"
    assert "badge" not in (project_attrs.get("class") or "")
    assert "badge" not in (type_attrs.get("class") or "")
    assert "meta-inline" in (project_attrs.get("class") or "")
    assert "meta-inline" in (type_attrs.get("class") or "")
    assert "badge" in (key_attrs.get("class") or "")
    assert "badge" in (status_attrs.get("class") or "")

    # Composer textarea is tightened to 2 rows.
    textarea_tag, textarea_attrs = parser.elements_by_id["boss-dialogue-input"]
    assert textarea_tag == "textarea"
    assert textarea_attrs.get("rows") == "2"


def test_styles_css_grid_balance_measure_cap_clamping_and_wcag_aa(tmp_path: Path) -> None:
    """Verify full-width workloads, 78ch measure cap, line clamps, mobile ergonomics & contrast."""
    client = _make_client(tmp_path)
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    css = resp.text

    # Full-width Row 2 & Row 3 on Overview eliminate the right-column void.
    assert "grid-column: span 12;" in _extract_css_rule_block(css, ".panel-workloads")
    assert "grid-column: span 12;" in _extract_css_rule_block(css, ".panel-telemetry")

    # Readable prose measure cap (78ch) applied to notes, structured notes & md prose/preview.
    for selector in (
        ".note-text",
        ".note-structured-lead",
        ".note-structured-list",
        ".md-prose p",
        ".md-prose li",
        ".md-prose .md-blockquote",
        ".md-preview p",
        ".md-preview li",
        ".md-preview .md-blockquote",
    ):
        block = _extract_css_rule_block(css, selector)
        assert "max-width: 78ch;" in block, f"Expected max-width: 78ch in {selector}"

    # Line clamp utilities exist for 2, 3, and 4 lines.
    assert "-webkit-line-clamp: 2;" in _extract_css_rule_block(css, ".is-clamped-2")
    assert "-webkit-line-clamp: 3;" in _extract_css_rule_block(css, ".is-clamped-3")
    assert "-webkit-line-clamp: 4;" in _extract_css_rule_block(css, ".is-clamped-4")

    # Boss ticket list and dialogue thread do not impose nested scroll traps.
    ticket_list_block = _extract_css_rule_block(css, ".boss-ticket-list")
    dialogue_thread_block = _extract_css_rule_block(css, ".boss-dialogue-thread")
    assert "overflow-y: auto" not in ticket_list_block
    assert "overflow-y: auto" not in dialogue_thread_block

    # Mobile rules enforce 220px min-width on clamped notes and >= 34px touch targets.
    mobile_idx = css.index("@media (max-width: 640px)")
    mobile_css = css[mobile_idx:]
    assert "min-width: 220px;" in mobile_css
    assert "min-height: 34px;" in mobile_css
    assert ".btn-text-toggle" in mobile_css
    assert ".artifact-mode-btn" in mobile_css
    assert "details > summary" in mobile_css

    # WCAG AA contrast checks for decluttered tokens & interactive triggers.
    palette: dict[str, str] = {}
    for var_name, hex_val in re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        palette[var_name] = hex_val

    pairs = [
        ("clamp toggle on card", palette["--accent"], palette["--bg-card"]),
        ("clamp toggle on input", palette["--accent"], palette["--bg-input"]),
        ("clamp toggle on hover", palette["--accent"], palette["--bg-hover"]),
        ("muted metadata on card", palette["--text-muted"], palette["--bg-card"]),
        ("muted metadata on input", palette["--text-muted"], palette["--bg-input"]),
        ("muted metadata on panel", palette["--text-muted"], palette["--bg-panel"]),
        ("disclosure cue on panel", palette["--accent"], palette["--bg-panel"]),
        ("primary CTA button", "#ffffff", palette["--accent-strong"]),
    ]
    for label, fg_hex, bg_hex in pairs:
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, f"Contrast failure for {label}: {ratio:.2f}:1 < 4.5:1"


def test_app_js_clamping_collision_safe_persistence_and_limits(tmp_path: Path) -> None:
    """Verify clamp thresholds, bounded FIFO expansion state, safe keys & default limits."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    js = resp.text

    # Required constants from DESIGN.md (workloads migrated to bounded 20-item ring buffer).
    for const_decl in (
        "const DEFAULT_OVERVIEW_TELEMETRY_LIMIT = 8;",
        "const DEFAULT_AGENT_RUNS_LIMIT = 5;",
        "const WORKLOAD_RETENTION_MS = 60 * 1000;",
        "const WORKLOAD_RING_BUFFER_MAX = 20;",
        "const DEFAULT_BOSS_TICKETS_LIMIT = 8;",
        "const DEFAULT_BOSS_DIALOGUE_LIMIT = 5;",
        "const MAX_EXPANDED_NOTES = 200;",
        "const NOTE_CLAMP_2_CHARS = 140;",
        "const DESC_CLAMP_3_CHARS = 220;",
        "const MSG_CLAMP_4_CHARS = 280;",
    ):
        assert const_decl in js, f"Missing constant declaration: {const_decl}"

    # Bounded FIFO cap on expandedNotes.
    set_exp_fn = _extract_js_function(js, "setNoteExpanded")
    assert "state.expandedNotes.size >= MAX_EXPANDED_NOTES" in set_exp_fn
    assert "state.expandedNotes.values().next().value" in set_exp_fn
    assert "state.expandedNotes.delete(oldestKey)" in set_exp_fn

    # Threshold helper guards null/empty/whitespace and checks both length and newline counts.
    should_clamp_fn = _extract_js_function(js, "shouldClampText")
    assert "normalizeClampText(rawText)" in should_clamp_fn
    assert 'normalized.split("\\n").length' in should_clamp_fn
    assert "normalized.length > maxChars || lineCount > maxLines" in should_clamp_fn

    # Collision-safe keys include hash and duplicate render index.
    key_fn = _extract_js_function(js, "buildRunNoteKey")
    sig_fn = _extract_js_function(js, "buildRunSignature")
    assert "shortHash(run.notes ||" in sig_fn
    assert "#${dupIdx}" in key_fn

    # Clampable note builder uses native button with ARIA attributes and zero network calls.
    clamp_fn = _extract_js_function(js, "createClampableNote")
    assert 'el("button", "btn-text-toggle"' in clamp_fn
    assert 'toggleBtn.type = "button"' in clamp_fn
    assert 'toggleBtn.setAttribute("aria-expanded"' in clamp_fn
    assert 'toggleBtn.setAttribute("aria-controls", noteId)' in clamp_fn
    assert '"Show more"' in clamp_fn
    assert '"Show less"' in clamp_fn
    assert "fetch(" not in clamp_fn

    # Refresh preserves expanded note/disclosure state; Reset clears overviewTelemetryExpanded.
    refresh_fn = _extract_js_function(js, "refreshDashboard")
    for preserved_field in (
        "expandedNotes",
        "overviewTelemetryExpanded",
        "agentRunsExpanded",
        "workloadsExpanded",
        "bossAgentCoreExpanded",
        "bossCrewLogExpanded",
        "bossThreadExpanded",
    ):
        assert preserved_field not in refresh_fn

    bind_fn = _extract_js_function(js, "bindEvents")
    assert "state.overviewTelemetryExpanded = false;" in bind_fn
    assert "state.bossAgentCoreExpanded = els.bossAgentDetails.open;" in bind_fn


def test_app_js_agent_deduplication_badge_discipline_and_idle_workloads(tmp_path: Path) -> None:
    """Verify latest_run deduplication, single-run fallback, badge discipline & idle strips."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Exact deduplication predicate.
    same_fn = _extract_js_function(js, "isSameRun")
    for field in ("a.ts", "a.project", "a.role", "a.status", "a.notes"):
        assert field in same_fn

    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert 'el("h4", "agent-subsection-title", "Run History")' in agent_fn
    assert "run-row-latest" in agent_fn
    assert 'row.setAttribute("data-latest-run", "true")' in agent_fn
    assert 'el("span", "run-latest-tag mono", "Latest")' in agent_fn
    assert "NOTE_CLAMP_1_LINES" in agent_fn
    assert 'latestBox.classList.toggle("hidden", !showReport)' in agent_fn
    assert "Earlier Runs" not in agent_fn
    assert "Latest run is shown in Latest Activity above" not in agent_fn
    assert "DEFAULT_AGENT_RUNS_LIMIT" in agent_fn
    assert "agent-workloads-list" in agent_fn
    assert "workload-idle-strip" in agent_fn

    # Badge discipline in renderAgentView: no redundant Available badge in Artifact Preview header.
    assert '"Available"' not in agent_fn
    # Zero network calls inside renderAgentView.
    assert "fetch(" not in agent_fn

    # Overview workloads uses fixed-height viewport, ring buffer, and compact idle strip.
    wl_fn = _extract_js_function(js, "renderWorkloads")
    wl_vp_fn = _extract_js_function(js, "renderOverviewWorkloadsViewport")
    assert "syncWorkloadBuffer(" in wl_fn
    assert 'classList.toggle("is-idle", isIdle)' in wl_vp_fn
    assert "Idle — no active workloads" in wl_vp_fn
    assert "fetch(" not in wl_fn

    # Overview telemetry uses 8-item disclosure limit and client-side re-render.
    tel_fn = _extract_js_function(js, "renderTelemetry")
    assert "DEFAULT_OVERVIEW_TELEMETRY_LIMIT" in tel_fn
    assert "createClampableNote(" in tel_fn
    assert "fetch(" not in tel_fn

    # Workspaces condense >= 3 .agent-board files into <details> disclosure.
    ws_fn = _extract_js_function(js, "renderWorkspaces")
    assert "boardFiles.length >= 3" in ws_fn
    assert "board-files-disclosure" in ws_fn
    assert "summarizeBoardFiles(boardFiles)" in ws_fn
    assert "setCustomTooltip(branchBadge, project.branch);" in ws_fn
    assert "file-chip" not in ws_fn


def test_cycle2_mobile_badge_containment_workload_clamp_and_state_soundness(
    tmp_path: Path,
) -> None:
    """Verify UI-DEF-1 badge truncation, workload command clamp, and DEF-1/DEF-2 guards."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # UI-DEF-1: Workspace badges stay strictly contained inside mobile cards with ellipsis.
    badges_block = _extract_css_rule_block(css, ".workspace-badges")
    assert "max-width: 100%;" in badges_block
    assert "min-width: 0;" in badges_block

    badge_item_block = _extract_css_rule_block(css, ".workspace-badges .badge")
    assert "display: inline-block;" in badge_item_block
    assert "max-width: 100%;" in badge_item_block
    assert "overflow: hidden;" in badge_item_block
    assert "text-overflow: ellipsis;" in badge_item_block

    # Workload commands truncate on 1 line with in-viewport click-to-expand & micro-hint tooltip.
    cmd_text_block = _extract_css_rule_block(css, ".workload-command-text")
    assert "white-space: nowrap;" in cmd_text_block
    assert "text-overflow: ellipsis;" in cmd_text_block
    assert "overflow: hidden;" in cmd_text_block
    cmd_fn = _extract_js_function(js, "createWorkloadCommandBox")
    assert "workload-command-text" in cmd_fn
    assert '"Click to expand full command"' in cmd_fn

    # DEF-1: Shared bossCrewLogDetails tracks ticketId & programmaticOpen without state poisoning.
    crew_fn = _extract_js_function(js, "renderBossCrewControls")
    assert "els.bossCrewLogDetails.dataset.ticketId = ticketIdKey;" in crew_fn
    assert "if (els.bossCrewLogDetails.open !== shouldOpen)" in crew_fn
    assert "els.bossCrewLogDetails.dataset.programmaticOpen = String(shouldOpen);" in crew_fn

    bind_fn = _extract_js_function(js, "bindEvents")
    assert "els.bossCrewLogDetails.dataset.programmaticOpen" in bind_fn
    assert "els.bossCrewLogDetails.dataset.ticketId" in bind_fn

    # DEF-2: Clamp click handlers read visible DOM state (!el.classList.contains(clampClass)).
    assert (
        "const currentlyExpanded = !textEl.classList.contains(clampClass);"
        in _extract_js_function(js, "createClampableNote")
    )
    for fn_name in ("applyClampToMarkdownElement", "createClampableMarkdown"):
        fn_src = _extract_js_function(js, fn_name)
        assert "const currentlyExpanded = !bodyEl.classList.contains(clampClass);" in fn_src

    # Prototype-safe dictionary state maps.
    for map_field in (
        "agentRunsExpanded",
        "workloadsExpanded",
        "workspaceBoardExpanded",
        "bossCrewLogExpanded",
        "bossThreadExpanded",
    ):
        assert f"{map_field}: Object.create(null)" in js
