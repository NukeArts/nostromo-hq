"""Deterministic backend, API, CSS, and Node-DOM tests for TKT-0026 Boss merge conflict banner."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import (
    MAX_FAILURE_REASON_CHARS,
    CrewManager,
    _merge_memory_and_state_run,
    _sanitize_failure_reason,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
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


class _BannerHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.all_ids: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "id" in attr_map and attr_map["id"]:
            self.all_ids.append(attr_map["id"])
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.native_titles.append((tag, str(attr_map.get("title") or "")))


# ---------------------------------------------------------------------------
# AC-1: Backend failure_reason schema, sanitization, state parsing & merging
# ---------------------------------------------------------------------------


def test_crew_run_info_failure_reason_default_and_serialization() -> None:
    """AC-1.1: CrewRunInfo defaults failure_reason=None and serializes explicit values."""
    default_run = CrewRunInfo(
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        started_at="2026-12-10T03:00:00+01:00",
    )
    assert default_run.failure_reason is None
    assert "failure_reason" in default_run.model_dump()
    assert default_run.model_dump()["failure_reason"] is None

    reason = (
        "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews "
        "(TKT-0016)): 2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), "
        "48 line(s)) — 10 hunk(s), 668 line(s) total; aborted so you can review."
    )
    with_reason = CrewRunInfo(
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        current_stage="MERGE-CONFLICT",
        started_at="2026-12-10T03:00:00+01:00",
        failure_reason=reason,
    )
    assert with_reason.failure_reason == reason
    assert with_reason.model_dump()["failure_reason"] == reason


def test_sanitize_failure_reason_normalization_cap_and_type_rejection() -> None:
    """AC-1.2 & Probe 4: Sanitizer preserves >140-char prose, caps at 1000, rejects bad types."""
    long_real = (
        "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews "
        "(TKT-0016)): 2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), "
        "48 line(s)) — 10 hunk(s), 668 line(s) total; aborted so you can review."
    )
    assert len(long_real) > 140
    assert _sanitize_failure_reason(long_real) == long_real

    messy = (
        "  Post-rebase check failed (uv run pytest):\x00\x07\n\t"
        "warning: `VIRTUAL_ENV=/home/agent/.venv`   does not match `.venv`;\r\n"
        "pass `--active`.\x1b  "
    )
    assert _sanitize_failure_reason(messy) == (
        "Post-rebase check failed (uv run pytest): "
        "warning: `VIRTUAL_ENV=/home/agent/.venv` does not match `.venv`; pass `--active`."
    )

    exact_limit = "x" * MAX_FAILURE_REASON_CHARS
    assert _sanitize_failure_reason(exact_limit) == exact_limit

    oversized = "a" * 50_000
    capped = _sanitize_failure_reason(oversized)
    assert capped is not None
    assert len(capped) == MAX_FAILURE_REASON_CHARS
    assert capped.endswith("…")

    for bad in (None, True, False, 42, 3.14, ["a"], {"a": 1}, "", "   \n\t  ", "\x00\x07\x1b"):
        assert _sanitize_failure_reason(bad) is None


def test_read_state_files_failure_reason_parsing_and_soundness(tmp_path: Path) -> None:
    """AC-1.3 & GÖDEL Probes 1 & 4: State JSON parsing, backward compat, stale-PID & soundness."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    # Fake live process directory for current PID so one running record stays running
    live_pid = os.getpid()
    live_proc = proc_root / str(live_pid)
    live_proc.mkdir()
    (live_proc / "stat").write_text(f"{live_pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8")
    (live_proc / "cmdline").write_bytes(
        b"python3\x00/usr/local/bin/nostromo-crew\x00--ticket\x00TKT-0030\x00"
    )

    conflict_reason = (
        "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews "
        "(TKT-0016)): 2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), "
        "48 line(s)) — 10 hunk(s), 668 line(s) total; aborted so you can review."
    )

    # 1. Failed MERGE-CONFLICT with >140-char failure_reason
    (state_dir / "TKT-0026.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0026",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T03:00:00+01:00",
                "finished_at": "2026-12-10T03:10:00+01:00",
                "failure_reason": conflict_reason,
            }
        ),
        encoding="utf-8",
    )

    # 2. Legacy failed state missing failure_reason key
    (state_dir / "TKT-0015.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0015",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T02:00:00+01:00",
                "finished_at": "2026-12-10T02:10:00+01:00",
            }
        ),
        encoding="utf-8",
    )

    # 3. Failed state with pathological non-string failure_reason
    (state_dir / "TKT-0027.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0027",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T02:15:00+01:00",
                "failure_reason": ["invalid", "list"],
            }
        ),
        encoding="utf-8",
    )

    # 4. Stale-PID running -> failed transition carrying failure_reason
    (state_dir / "TKT-0028.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0028",
                "project": "nostromo-hq",
                "status": "running",
                "pid": 999_999_999,
                "current_stage": "MERGE-CONFLICT",
                "started_at": "2026-12-10T02:20:00+01:00",
                "failure_reason": "Post-rebase check failed (uv run pytest): 1 failed",
            }
        ),
        encoding="utf-8",
    )

    # 5. Succeeded run carrying stale failure_reason (MUST be forced to None)
    (state_dir / "TKT-0029.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0029",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "exit_code": 0,
                "started_at": "2026-12-10T02:25:00+01:00",
                "finished_at": "2026-12-10T02:30:00+01:00",
                "failure_reason": "Stale merge conflict that must NEVER bleed",
            }
        ),
        encoding="utf-8",
    )

    # 6. Active live running run carrying stale failure_reason (MUST be forced to None)
    (state_dir / "TKT-0030.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0030",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "current_stage": "DEV-C1",
                "started_at": "2026-12-10T03:05:00+01:00",
                "failure_reason": "Stale conflict from prior attempt",
            }
        ),
        encoding="utf-8",
    )

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
    )
    manager = CrewManager(settings, proc_root=proc_root)
    runs_by_key = {run.ticket_key: run for run in manager._read_state_files()}

    assert runs_by_key["TKT-0026"].failure_reason == conflict_reason
    assert runs_by_key["TKT-0015"].failure_reason is None
    assert runs_by_key["TKT-0027"].failure_reason is None
    assert runs_by_key["TKT-0028"].status == "failed"
    assert (
        runs_by_key["TKT-0028"].failure_reason
        == "Post-rebase check failed (uv run pytest): 1 failed"
    )
    assert runs_by_key["TKT-0029"].status == "succeeded"
    assert runs_by_key["TKT-0029"].failure_reason is None
    assert runs_by_key["TKT-0030"].status == "running"
    assert runs_by_key["TKT-0030"].failure_reason is None


def test_merge_memory_and_state_run_preserves_merge_conflict_and_blocks_stale_bleed() -> None:
    """AC-1.4 & Probes 1-2: Merge retains MERGE-CONFLICT + failure_reason on failure only."""
    reason = (
        "Non-tiny merge conflict against main (2283e07 feat: parallel crews (TKT-0016)): "
        "2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), 48 line(s))."
    )

    # Probe 2: UI-launched run exits 2 with log-parsed UI-GRADER-C1 while state has MERGE-CONFLICT
    mem_failed = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=4242,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:12:00+01:00",
        exit_code=2,
        current_stage="UI-GRADER-C1",
        friction_summary="Crew exited with code 2",
        failure_reason=None,
        source="ui",
    )
    state_conflict = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=4242,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:12:00+01:00",
        exit_code=2,
        current_stage="MERGE-CONFLICT",
        friction_summary="Aborted: MERGE-CONFLICT exited with code 2",
        failure_reason=reason,
        source="ui",
    )
    merged_conflict = _merge_memory_and_state_run(mem_failed, state_conflict)
    assert merged_conflict.current_stage == "MERGE-CONFLICT"
    assert merged_conflict.failure_reason == reason

    # Non-conflict failed state does not clobber mem.current_stage, still merges failure_reason
    state_other_fail = state_conflict.model_copy(
        update={"current_stage": "DEV-C1", "failure_reason": "Unit tests failed"}
    )
    merged_other = _merge_memory_and_state_run(mem_failed, state_other_fail)
    assert merged_other.current_stage == "UI-GRADER-C1"
    assert merged_other.failure_reason == "Unit tests failed"

    # Explicit mem.failure_reason wins over state.failure_reason
    mem_with_reason = mem_failed.model_copy(update={"failure_reason": "Primary failure reason"})
    merged_mem_wins = _merge_memory_and_state_run(mem_with_reason, state_conflict)
    assert merged_mem_wins.failure_reason == "Primary failure reason"

    # Probe 1: Running or succeeded mem MUST force failure_reason=None even if state carries one
    for non_failed_status in ("running", "succeeded"):
        mem_healthy = CrewRunInfo(
            ticket_id=26,
            ticket_key="TKT-0026",
            project="nostromo-hq",
            status=non_failed_status,
            pid=4242,
            started_at="2026-12-10T03:00:00+01:00",
            current_stage="DEV-C1" if non_failed_status == "running" else "BOSS-SHIP",
            failure_reason="Stale mem failure",
            source="ui",
        )
        merged_healthy = _merge_memory_and_state_run(mem_healthy, state_conflict)
        assert merged_healthy.failure_reason is None


def test_api_crew_and_dashboard_expose_failure_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.5: GET /api/crew and GET /api/dashboard serialize failure_reason cleanly."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    reason = (
        "Post-rebase check failed (uv run pytest): warning: `VIRTUAL_ENV=/home/agent/.venv` "
        "does not match `.venv`; pass `--active`."
    )
    (state_dir / "TKT-0017.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0017",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T02:00:00+01:00",
                "finished_at": "2026-12-10T02:10:00+01:00",
                "failure_reason": reason,
            }
        ),
        encoding="utf-8",
    )
    (state_dir / "TKT-0015.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0015",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "exit_code": 0,
                "started_at": "2026-12-10T01:00:00+01:00",
                "finished_at": "2026-12-10T01:30:00+01:00",
                "failure_reason": "Stale error should never leak",
            }
        ),
        encoding="utf-8",
    )

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
    )

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT",
        tmp_path / "empty-proc",
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _s: MetricsPayload(status="ok", source="test"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="test"),
    )

    client = TestClient(create_app(settings))

    crew_resp = client.get("/api/crew")
    assert crew_resp.status_code == 200
    crew_by_key = {run["ticket_key"]: run for run in crew_resp.json()["runs"]}
    assert crew_by_key["TKT-0017"]["failure_reason"] == reason
    assert crew_by_key["TKT-0015"]["failure_reason"] is None

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash_by_key = {run["ticket_key"]: run for run in dash_resp.json()["crew"]["runs"]}
    assert dash_by_key["TKT-0017"]["failure_reason"] == reason
    assert dash_by_key["TKT-0015"]["failure_reason"] is None


# ---------------------------------------------------------------------------
# AC-4 & AC-5: Static HTML/CSS hygiene, WCAG AA contrast & content-hash cache parity
# ---------------------------------------------------------------------------


def test_frontend_static_html_css_wcag_aa_and_v15_cache_parity(tmp_path: Path) -> None:
    """AC-4 & DES-5..DES-9: Verify hash parity, DOM structure, CSS tokens & WCAG AA >= 4.5:1."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    html_resp = client.get("/")
    parser = _BannerHtmlParser()
    parser.feed(html_resp.text)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_titles == []

    css_v15 = client.get(parser.stylesheets[0])
    css_plain = client.get("/static/styles.css")
    js_v15 = client.get(parser.scripts[0])
    js_plain = client.get("/static/app.js")

    for resp in (html_resp, css_v15, css_plain, js_v15, js_plain):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )

    assert css_v15.content == css_plain.content
    assert js_v15.content == js_plain.content

    html = html_resp.text
    css = css_v15.text
    js = js_v15.text

    # Preserve DOM placement and IDs between stepper and log box
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-crew-friction"')
    assert html.index('id="boss-crew-friction"') < html.index('id="boss-crew-log-box"')
    assert 'id="boss-crew-friction-label"' in html
    assert 'id="boss-crew-friction-text"' in html
    assert 'id="boss-crew-friction-actions"' in html
    assert 'class="crew-friction-body"' in html

    # Balanced CSS braces and required rules
    assert css.count("{") == css.count("}")
    for selector in (
        ".crew-friction-body",
        ".crew-friction-text.is-clamped-2",
        ".crew-friction .md-inline-code",
        ".crew-friction.is-danger .md-inline-code",
        ".crew-friction.is-danger .note-token-ticket",
        ".crew-friction.is-danger .note-token-sha",
        ".crew-friction.is-warn .md-inline-code",
        ".crew-friction.is-warn .note-token-ticket",
        ".crew-friction.is-warn .note-token-sha",
        ".crew-friction .btn-text-toggle",
        ".crew-friction.is-danger .btn-text-toggle:hover",
        ".crew-friction.is-warn .btn-text-toggle:hover",
        ".crew-friction .btn-text-toggle:focus-visible",
    ):
        assert selector in css, f"Missing expected CSS rule: {selector}"

    # Ensure inline code chips inside .crew-friction strictly use display: inline
    inline_rule = re.search(
        r"\.crew-friction\s+\.md-inline-code\s*,\s*\.crew-friction\s+\.note-token\s*\{([^}]+)\}",
        css,
    )
    assert inline_rule is not None
    assert "display: inline;" in inline_rule.group(1)

    # Ensure mobile .crew-friction-body sets explicit vertical flex sizing (flex: 0 1 auto)
    mobile_section = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{([\s\S]+)$", css)
    assert mobile_section is not None
    assert re.search(
        r"\.crew-friction-body\s*\{[^}]*flex:\s*0\s+1\s+auto;[^}]*width:\s*100%;",
        mobile_section.group(1),
    )

    # Verify WCAG AA >= 4.5:1 across all danger (#3b131b) & warn (#36290c) surface pairs
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    danger_bg = palette["--danger-bg"]
    warn_bg = palette["--warn-bg"]
    for label, fg, bg in (
        ("danger label", palette["--danger-text"], danger_bg),
        ("danger prose", palette["--text-primary"], danger_bg),
        ("danger md-inline-code", palette["--info-text"], "#210c12"),
        ("danger note-token-ticket", palette["--info-text"], "#161d2b"),
        ("danger note-token-sha", palette["--text-primary"], "#261219"),
        ("danger toggle default", "#93d5ff", danger_bg),
        ("danger toggle hover", "#bae6fd", "#521a25"),
        ("warn label", palette["--warn-text"], warn_bg),
        ("warn prose", palette["--text-primary"], warn_bg),
        ("warn md-inline-code", palette["--info-text"], "#221907"),
        ("warn note-token-ticket", palette["--info-text"], "#18232d"),
        ("warn note-token-sha", palette["--text-primary"], "#241b08"),
        ("warn toggle default", "#93d5ff", warn_bg),
        ("warn toggle hover", "#bae6fd", "#4a3811"),
    ):
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {ratio:.2f}:1 ({fg} on {bg})"

    # Zero XSS sinks or native title assignments in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js


# ---------------------------------------------------------------------------
# AC-2, AC-3, AC-5 & GÖDEL Probes 1, 3, 4, 5: Node-DOM Behavioral Suite
# ---------------------------------------------------------------------------


def test_frontend_node_dom_boss_merge_conflict_banner_behavior(tmp_path: Path) -> None:
    """AC-2, AC-3, AC-5 & GÖDEL Probes 1, 3, 4, 5: End-to-end Node VM DOM verification."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral frontend tests"

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() {
      return attrs.get("title") || "";
    },
    set title(v) {
      nativeTitleAssignments += 1;
      attrs.set("title", String(v));
    },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

function walkNodes(root, acc = []) {
  if (!root) return acc;
  acc.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) walkNodes(c, acc);
  }
  return acc;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const tabBtns = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  return btn;
});
const tabPanels = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const panel = createElementMock("section", `panel-tab-${tab}`);
  byId.set(panel.id, panel);
  return panel;
});

const documentMock = {
  body: createElementMock("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440 },
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const c of child.children) this.children.push(c);
          child.children = [];
          return child;
        }
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabBtns;
    if (sel === ".tab-panel") return tabPanels;
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const conflictReasonA =
  "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews (TKT-0016)): " +
  "2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), 48 line(s)) — " +
  "10 hunk(s), 668 line(s) total; aborted so you can review.";

const postRebaseReasonB =
  "Post-rebase check failed (uv run pytest): warning: " +
  "`VIRTUAL_ENV=/home/agent/.cache/uv/environments-v2/nostromo-hq/.venv` " +
  "does not match `.venv`; pass `--active` to resolve check failure in crew.py and models.py.";

const ticketsById = {
  "1": {
    id: 1,
    ticket_key: "TKT-0026",
    project: "nostromo-hq",
    type: "feature",
    title: "Conflict with failure_reason",
    description: "Desc 1",
    status: "in_progress",
    branch: "feat/TKT-0026-conflict",
    created_at: "2026-12-10T03:00:00+01:00",
    updated_at: "2026-12-10T03:10:00+01:00",
    context: [],
  },
  "2": {
    id: 2,
    ticket_key: "TKT-0017",
    project: "nostromo-hq",
    type: "feature",
    title: "Post-rebase failure with backticks",
    description: "Desc 2",
    status: "in_progress",
    branch: "feat/TKT-0017-post-rebase",
    created_at: "2026-12-10T02:00:00+01:00",
    updated_at: "2026-12-10T02:10:00+01:00",
    context: [],
  },
  "3": {
    id: 3,
    ticket_key: "TKT-0015",
    project: "nostromo-hq",
    type: "feature",
    title: "Historical comment fallback",
    description: "Desc 3",
    status: "blocked",
    branch: "feat/TKT-0015-fallback",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 101,
        ticket_id: 3,
        role: "boss",
        kind: "comment",
        content:
          "**Merge conflict needs your review on `feat/TKT-0015-old`:**\n\n" +
          "- Non-tiny merge conflict in old_file.py (1 hunk); aborted.",
        created_at: "2026-12-10T01:05:00+01:00",
      },
      {
        id: 102,
        ticket_id: 3,
        role: "boss",
        kind: "comment",
        content:
          "**Merge conflict needs your review on `feat/TKT-0015-fallback`:**\n\n" +
          "- **Non-tiny merge conflict** (4 file(s) (src/nostromo_hq/static/app.js, " +
          "pyproject.toml, src/nostromo_hq/__init__.py, `__main__.py`, " +
          "`tests/test__foo__bar.py`), " +
          "10 hunk(s), 668 line(s) exceeds tiny hunk limit (3)); aborted so you can review.\n" +
          "- `main` was left completely untouched (`git rebase --abort`).\n" +
          "- Reopen the ticket when ready to re-run cleanly on top of latest `main`.",
        created_at: "2026-12-10T01:10:00+01:00",
      },
      {
        id: 103,
        ticket_id: 3,
        role: "boss",
        kind: "comment",
        content: "Checked branch status and left notes for human review.",
        created_at: "2026-12-10T01:12:00+01:00",
      },
      {
        id: 104,
        ticket_id: 3,
        role: "user",
        kind: "comment",
        content:
          "User comment mentioning merge conflict in fake_user_file.py that must be ignored!",
        created_at: "2026-12-10T01:15:00+01:00",
      },
      {
        id: 105,
        ticket_id: 3,
        role: "system",
        kind: "status_change",
        content: "System event mentioning merge conflict that must be ignored!",
        created_at: "2026-12-10T01:16:00+01:00",
      },
    ],
  },
  "4": {
    id: 4,
    ticket_key: "TKT-0031",
    project: "nostromo-hq",
    type: "feature",
    title: "Zero-comment merge conflict",
    description: "Desc 4",
    status: "blocked",
    branch: "feat/TKT-0031-empty",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
  "5": {
    id: 5,
    ticket_key: "TKT-0032",
    project: "nostromo-hq",
    type: "feature",
    title: "Shipped ticket with historical conflict comment",
    description: "Desc 5",
    status: "done",
    branch: "feat/TKT-0032-shipped",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [
      {
        id: 201,
        ticket_id: 5,
        role: "boss",
        kind: "comment",
        content: "**Merge conflict needs your review:**\n- Non-tiny merge conflict in app.js",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },
  "6": {
    id: 6,
    ticket_key: "TKT-0033",
    project: "nostromo-hq",
    type: "bug",
    title: "Short aborted run",
    description: "Desc 6",
    status: "in_progress",
    branch: "fix/TKT-0033-abort",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
  "7": {
    id: 7,
    ticket_key: "TKT-0034",
    project: "nostromo-hq",
    type: "bug",
    title: "Warn fix loop",
    description: "Desc 7",
    status: "in_progress",
    branch: "fix/TKT-0034-loop",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
  "8": {
    id: 8,
    ticket_key: "TKT-0035",
    project: "nostromo-hq",
    type: "bug",
    title: "XSS payload conflict",
    description: "Desc 8",
    status: "blocked",
    branch: "fix/TKT-0035-xss",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
  "9": {
    id: 9,
    ticket_key: "TKT-0036",
    project: "nostromo-hq",
    type: "bug",
    title: "Escalated failure",
    description: "Desc 9",
    status: "blocked",
    branch: "fix/TKT-0036-escalated",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
  "10": {
    id: 10,
    ticket_key: "TKT-0037",
    project: "nostromo-hq",
    type: "feature",
    title: "Non-opaque merge conflict summary fallback",
    description: "Desc 10",
    status: "blocked",
    branch: "feat/TKT-0037-summary",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:30:00+01:00",
    context: [],
  },
};

let crewRuns = [
  {
    ticket_id: 1,
    ticket_key: "TKT-0026",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T03:00:00+01:00",
    finished_at: "2026-12-10T03:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: conflictReasonA,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 2,
    ticket_key: "TKT-0017",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T02:00:00+01:00",
    finished_at: "2026-12-10T02:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: postRebaseReasonB,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 3,
    ticket_key: "TKT-0015",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: null,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 4,
    ticket_key: "TKT-0031",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: null,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 5,
    ticket_key: "TKT-0032",
    project: "nostromo-hq",
    status: "succeeded",
    exit_code: 0,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:25:00+01:00",
    current_stage: "DONE",
    friction_summary: null,
    failure_reason: "Stale failure_reason must be ignored on succeeded",
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 6,
    ticket_key: "TKT-0033",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 1,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "DEV-C1",
    friction_summary: "Aborted: DEV-C1 exited with code 1",
    failure_reason: null,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 7,
    ticket_key: "TKT-0034",
    project: "nostromo-hq",
    status: "running",
    pid: 9999,
    started_at: "2026-12-10T01:00:00+01:00",
    current_stage: "DEV-C2",
    friction_summary: "Fix loop 2/3: QA failed Cycle 1 → Dev fixing",
    failure_reason: "Stale failure_reason must be ignored while running",
    stage_history: [],
    active_roles: ["dev"],
  },
  {
    ticket_id: 8,
    ticket_key: "TKT-0035",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "BOSS-SHIP",
    friction_summary: "Aborted: BOSS-SHIP exited with code 2",
    failure_reason:
      "Merge conflict with <img src=x onerror=alert(1)> and " +
      "<script>alert(2)</script> plus `unbalanced backtick in app.js",
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 9,
    ticket_key: "TKT-0036",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 1,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "QA-C3",
    friction_summary: "Escalated (3/3): QA failed Cycle 3",
    failure_reason: null,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 10,
    ticket_key: "TKT-0037",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Rebase required >2 conflict resolution steps; aborted for human review.",
    failure_reason: null,
    stage_history: [],
    active_roles: [],
  },
];

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T03:15:00+01:00",
    git_commit: "9085869",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: {
      status: "ok",
      source: "test",
      total: Object.keys(ticketsById).length,
      by_status: { in_progress: 4, blocked: 3, done: 1 },
      projects: ["nostromo-hq"],
      tickets: Object.values(ticketsById).map(({ context, ...summary }) => summary),
    },
    crew: {
      status: "ok",
      active_projects: ["nostromo-hq"],
      max_concurrent_crews: 2,
      runs: crewRuns,
    },
  };
}

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  const ticketMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (ticketMatch) {
    const detail = ticketsById[ticketMatch[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout,
    clearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout,
  clearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  const nodes = walkNodes(ticketList);
  return nodes.find((n) => n.tagName === "BUTTON" && n.textContent.includes(key));
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const ticketListDisclosure = getOrCreateById("boss-ticket-list-disclosure");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionLabel = getOrCreateById("boss-crew-friction-label");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Expand ticket list if paginated beyond 8 items so all 10 test tickets are clickable
  const showAllBtn = walkNodes(ticketListDisclosure).find((n) => n.tagName === "BUTTON");
  if (showAllBtn) {
    showAllBtn.click();
    await flush();
  }

  // 1. Ticket 1 (TKT-0026): MERGE-CONFLICT with failure_reason present
  findTicketButtonByKey(ticketList, "TKT-0026").click();
  await flush();

  assert.strictEqual(friction.classList.contains("hidden"), false);
  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(friction.getAttribute("role"), "alert");
  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(frictionText.textContent, conflictReasonA);
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);

  const codeNodesA = walkNodes(frictionText).filter((n) => n.tagName === "CODE");
  const shaNode = codeNodesA.find((n) => n.textContent === "2283e07");
  const tktNode = codeNodesA.find((n) => n.textContent === "TKT-0016");
  const appJsNode = codeNodesA.find((n) => n.textContent === "app.js");
  const indexHtmlNode = codeNodesA.find((n) => n.textContent === "index.html");
  assert.ok(shaNode && shaNode.classList.contains("note-token-sha"), "2283e07 SHA chip missing");
  assert.ok(tktNode && tktNode.classList.contains("note-token-ticket"), "TKT-0016 chip missing");
  assert.ok(appJsNode && appJsNode.classList.contains("md-inline-code"), "app.js chip missing");
  assert.ok(
    indexHtmlNode && indexHtmlNode.classList.contains("md-inline-code"),
    "index.html chip missing"
  );

  // Toggle Show more -> Show less + poll persistence (GÖDEL Probe 5)
  assert.strictEqual(frictionActions.children.length, 1);
  const toggleA = frictionActions.children[0];
  assert.strictEqual(toggleA.textContent, "Show more");
  assert.strictEqual(toggleA.getAttribute("aria-expanded"), "false");
  assert.strictEqual(toggleA.getAttribute("aria-controls"), "boss-crew-friction-text");
  toggleA.click();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(toggleA.textContent, "Show less");
  assert.strictEqual(toggleA.getAttribute("aria-expanded"), "true");

  // Simulate background dashboard refresh poll -> Ticket 1 MUST stay expanded
  refreshBtn.click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].textContent, "Show less");
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  // 2. Switch to Ticket 2 (TKT-0017): Post-rebase check failure with backticks; starts collapsed
  findTicketButtonByKey(ticketList, "TKT-0017").click();
  await flush();

  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);
  assert.strictEqual(frictionActions.children[0].textContent, "Show more");
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "false");
  assert.strictEqual(frictionText.textContent.includes("`"), false, "Backticks must be stripped");

  const codeNodesB = walkNodes(frictionText).filter((n) => n.tagName === "CODE");
  const codeTextsB = codeNodesB.map((n) => n.textContent);
  for (const expected of [
    "uv run pytest",
    "VIRTUAL_ENV=/home/agent/.cache/uv/environments-v2/nostromo-hq/.venv",
    ".venv",
    "--active",
    "crew.py",
    "models.py",
  ]) {
    assert.ok(
      codeTextsB.includes(expected),
      `Expected code chip for ${expected}, got ${JSON.stringify(codeTextsB)}`
    );
  }

  // Switch back to Ticket 1 -> still expanded from state.expandedNotes
  findTicketButtonByKey(ticketList, "TKT-0026").click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  // 3. Ticket 3 (TKT-0015): Comment fallback + ordering/role/boilerplate filtering (GÖDEL Probe 3)
  findTicketButtonByKey(ticketList, "TKT-0015").click();
  await flush();

  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.ok(
    frictionText.textContent.includes("src/nostromo_hq/static/app.js"),
    frictionText.textContent
  );
  assert.ok(frictionText.textContent.includes("pyproject.toml"), frictionText.textContent);
  assert.ok(
    frictionText.textContent.includes("src/nostromo_hq/__init__.py"),
    frictionText.textContent
  );
  assert.ok(frictionText.textContent.includes("__main__.py"), frictionText.textContent);
  assert.ok(frictionText.textContent.includes("tests/test__foo__bar.py"), frictionText.textContent);
  assert.ok(!frictionText.textContent.includes("old_file.py"), "Must pick newest boss comment");
  assert.ok(!frictionText.textContent.includes("fake_user_file.py"), "Must ignore user comments");
  assert.ok(!frictionText.textContent.includes("System event"), "Must ignore system events");
  assert.ok(!frictionText.textContent.includes("git rebase --abort"), "Must strip boilerplate");
  assert.ok(!frictionText.textContent.includes("Reopen the ticket"), "Must strip boilerplate");
  assert.ok(!frictionText.textContent.includes("**"), "Must strip Markdown bold wrappers");
  const codeTextsC = walkNodes(frictionText)
    .filter((n) => n.tagName === "CODE")
    .map((n) => n.textContent);
  assert.ok(codeTextsC.includes("src/nostromo_hq/static/app.js"));
  assert.ok(codeTextsC.includes("pyproject.toml"));
  assert.ok(codeTextsC.includes("src/nostromo_hq/__init__.py"));
  assert.ok(codeTextsC.includes("__main__.py"));
  assert.ok(codeTextsC.includes("tests/test__foo__bar.py"));

  // 4. Ticket 4 (TKT-0031): Zero-comment MERGE-CONFLICT -> clean fallback, never opaque exit code 2
  findTicketButtonByKey(ticketList, "TKT-0031").click();
  await flush();

  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(
    frictionText.textContent,
    "Merge conflict while rebasing onto main — review branch and ticket comments before rerunning."
  );
  assert.ok(!frictionText.textContent.includes("exited with code 2"));
  assert.strictEqual(frictionActions.children.length, 0);

  // 5. Ticket 5 (TKT-0032): Succeeded ticket with stale failure_reason & boss comment (Probe 1)
  findTicketButtonByKey(ticketList, "TKT-0032").click();
  await flush();

  assert.strictEqual(friction.classList.contains("hidden"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionLabel.textContent, "");
  assert.strictEqual(frictionText.textContent, "");
  assert.strictEqual(frictionActions.children.length, 0);

  // 6. Ticket 6 (TKT-0033): Short non-conflict aborted run -> compact, no toggle
  findTicketButtonByKey(ticketList, "TKT-0033").click();
  await flush();

  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(frictionLabel.textContent, "✕ Aborted");
  assert.strictEqual(frictionText.textContent, "Aborted: DEV-C1 exited with code 1");
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children.length, 0);

  // 7. Ticket 7 (TKT-0034): Running fix-loop -> warn, ignores stale failure_reason, no toggle
  findTicketButtonByKey(ticketList, "TKT-0034").click();
  await flush();

  assert.strictEqual(friction.classList.contains("is-warn"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionLabel.textContent, "⚠ Fix Loop");
  assert.strictEqual(frictionText.textContent, "Fix loop 2/3: QA failed Cycle 1 → Dev fixing");
  assert.strictEqual(frictionActions.children.length, 0);

  // 8. Ticket 8 (TKT-0035): XSS payload & unbalanced backticks (GÖDEL Probe 4)
  findTicketButtonByKey(ticketList, "TKT-0035").click();
  await flush();

  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.ok(frictionText.textContent.includes("<img src=x onerror=alert(1)>"));
  assert.ok(frictionText.textContent.includes("<script>alert(2)</script>"));
  assert.ok(frictionText.textContent.includes("`unbalanced backtick"));
  const allFrictionNodes = walkNodes(frictionText);
  assert.strictEqual(
    allFrictionNodes.some((n) => n.tagName === "IMG" || n.tagName === "SCRIPT"),
    false,
    "XSS tags must never be instantiated as DOM elements"
  );
  // 9. Ticket 9 (TKT-0036): Escalated failure -> ✕ Escalated, no toggle
  findTicketButtonByKey(ticketList, "TKT-0036").click();
  await flush();
  assert.strictEqual(friction.classList.contains("is-danger"), true);
  assert.strictEqual(frictionLabel.textContent, "✕ Escalated");
  assert.strictEqual(frictionText.textContent, "Escalated (3/3): QA failed Cycle 3");
  assert.strictEqual(frictionActions.children.length, 0);

  // 10. Ticket 10 (TKT-0037): MERGE-CONFLICT with non-opaque friction_summary fallback
  findTicketButtonByKey(ticketList, "TKT-0037").click();
  await flush();
  assert.strictEqual(frictionLabel.textContent, "✕ Merge Conflict");
  assert.strictEqual(
    frictionText.textContent,
    "Rebase required >2 conflict resolution steps; aborted for human review."
  );

  assert.strictEqual(innerHtmlAssignments, 0, "Zero innerHTML assignments permitted");
  assert.strictEqual(nativeTitleAssignments, 0, "Zero native title attributes permitted");

  console.log("ALL_MERGE_CONFLICT_BANNER_NODE_DOM_ASSERTIONS_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    result = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"Node DOM test failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_MERGE_CONFLICT_BANNER_NODE_DOM_ASSERTIONS_PASSED" in result.stdout
