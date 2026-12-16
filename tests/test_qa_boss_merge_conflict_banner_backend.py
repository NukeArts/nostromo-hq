"""QA GÖDEL Check adversarial regression tests for TKT-0026 Boss merge conflict banner."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import (
    MAX_FAILURE_REASON_CHARS,
    CrewManager,
    _merge_memory_and_state_run,
    _sanitize_failure_reason,
    _TrackedCrewRun,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)
from tests._test_helpers import contrast_ratio as _contrast_ratio

# ---------------------------------------------------------------------------
# GÖDEL Probe 1 & 2: Stale Failure Bleed, UI Rebase Merge & Re-Run Isolation
# ---------------------------------------------------------------------------


def test_qa_godel_ui_launched_rebase_conflict_merge_and_rerun_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe 1 & 2: UI-launched rebase conflict retains stage/reason; reruns never bleed."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    conflict_reason = (
        "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews "
        "(TKT-0016)): 2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), "
        "48 line(s)) — 10 hunk(s), 668 line(s) total; aborted so you can review."
    )

    # Mixed-case whitespace current_stage in state JSON must still trigger MERGE-CONFLICT preference
    mem_failed = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=7777,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:10:00+01:00",
        exit_code=2,
        current_stage="UI-GRADER-C1",
        friction_summary="Aborted: UI-GRADER-C1 exited with code 2",
        failure_reason=None,
        source="ui",
    )
    state_conflict_ws = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=7777,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:10:00+01:00",
        exit_code=2,
        current_stage="  merge-conflict  ",
        friction_summary="Aborted: MERGE-CONFLICT exited with code 2",
        failure_reason=conflict_reason,
        source="ui",
    )
    merged = _merge_memory_and_state_run(mem_failed, state_conflict_ws)
    assert merged.current_stage == "  merge-conflict  "
    assert merged.failure_reason == conflict_reason

    # State succeeded + mem failed must NOT copy any stale state failure_reason
    state_stale_succeeded = state_conflict_ws.model_copy(
        update={"status": "succeeded", "failure_reason": "Should never leak from succeeded state"}
    )
    merged_mismatch = _merge_memory_and_state_run(mem_failed, state_stale_succeeded)
    assert merged_mismatch.failure_reason is None

    # End-to-end CrewManager.list_runs() with in-memory tracked run + persistent state JSON
    log_path = tmp_path / "TKT-0026.log"
    log_path.write_text(
        "[2026-12-10 03:00:00] === Cycle 1: UI-Grader ===\n",
        encoding="utf-8",
    )
    (state_dir / "TKT-0026.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0026",
                "project": "nostromo-hq",
                "status": "failed",
                "pid": 7777,
                "source": "ui",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T03:00:00+01:00",
                "finished_at": "2026-12-10T03:10:00+01:00",
                "failure_reason": conflict_reason,
            }
        ),
        encoding="utf-8",
    )

    exited_proc = MagicMock()
    exited_proc.pid = 7777
    exited_proc.poll.return_value = 2

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
        allow_insecure_bind=True,
    )
    manager = CrewManager(settings, proc_root=proc_root)
    manager._runs.append(
        _TrackedCrewRun(
            ticket_id=26,
            ticket_key="TKT-0026",
            project="nostromo-hq",
            started_at="2026-12-10T03:00:00+01:00",
            skip_ui=False,
            log_path=log_path,
            command="nostromo-crew --ticket TKT-0026",
            process=exited_proc,
            max_cycles=3,
            crew_id="Crew 1",
            source="ui",
            ui_port=18082,
            title="Test",
            branch="feat/TKT-0026",
        )
    )

    payload = manager.list_runs()
    assert len(payload.runs) == 1
    assert payload.runs[0].status == "failed"
    assert payload.runs[0].current_stage == "MERGE-CONFLICT"
    assert payload.runs[0].failure_reason == conflict_reason

    # Now launch a fresh running rerun in memory while old failed JSON is still on disk
    live_pid = os.getpid()
    live_proc = MagicMock()
    live_proc.pid = live_pid
    live_proc.poll.return_value = None
    manager._runs.insert(
        0,
        _TrackedCrewRun(
            ticket_id=26,
            ticket_key="TKT-0026",
            project="nostromo-hq",
            started_at="2026-12-10T03:20:00+01:00",
            skip_ui=False,
            log_path=log_path,
            command="nostromo-crew --ticket TKT-0026",
            process=live_proc,
            max_cycles=3,
            crew_id="Crew 1",
            source="ui",
            ui_port=18082,
            title="Test",
            branch="feat/TKT-0026",
        ),
    )

    rerun_payload = manager.list_runs()
    # Active running run must be ordered first and carry failure_reason=None
    assert rerun_payload.runs[0].status == "running"
    assert rerun_payload.runs[0].pid == live_pid
    assert rerun_payload.runs[0].failure_reason is None

    # API parity check: /api/crew & /api/dashboard must not leak failure_reason on running/succeeded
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
    (state_dir / "TKT-0099.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0099",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "exit_code": 0,
                "started_at": "2026-12-10T01:00:00+01:00",
                "finished_at": "2026-12-10T01:30:00+01:00",
                "failure_reason": "Stale conflict on shipped ticket",
            }
        ),
        encoding="utf-8",
    )
    client = TestClient(create_app(settings))
    api_crew = {r["ticket_key"]: r for r in client.get("/api/crew").json()["runs"]}
    api_dash = {r["ticket_key"]: r for r in client.get("/api/dashboard").json()["crew"]["runs"]}
    assert api_crew["TKT-0099"]["failure_reason"] is None
    assert api_dash["TKT-0099"]["failure_reason"] is None


# ---------------------------------------------------------------------------
# GÖDEL Probe 4 (Backend): Unicode, Control Characters & Oversized Sanitization
# ---------------------------------------------------------------------------


def test_qa_godel_sanitize_failure_reason_unicode_and_control_edge_cases() -> None:
    """Probe 4 (Backend): Unicode separators, C0/DEL control chars, NBSP & 50KB cap."""
    raw = (
        "Conflict\u2028in\u2029src/nostromo_hq/__init__.py\u00a0"
        "\x00\x01\x02\x08\x0b\x0c\x0e\x1f\x7f"
        "with emoji 🚨 and `VIRTUAL_ENV=/tmp/a`"
    )
    sanitized = _sanitize_failure_reason(raw)
    assert sanitized == (
        "Conflict in src/nostromo_hq/__init__.py with emoji 🚨 and `VIRTUAL_ENV=/tmp/a`"
    )

    # Boundary: 1001 chars with trailing spaces around cut point
    padded = ("a" * 995) + "     " + ("b" * 20)
    capped = _sanitize_failure_reason(padded)
    assert capped is not None
    assert len(capped) <= MAX_FAILURE_REASON_CHARS
    assert capped.endswith("…")
    assert not capped.endswith(" …")

    # 50KB pathological input
    huge = ("x" * 100 + "\n\t\x00") * 500
    capped_huge = _sanitize_failure_reason(huge)
    assert capped_huge is not None
    assert len(capped_huge) == MAX_FAILURE_REASON_CHARS
    assert capped_huge.endswith("…")


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Chip Inline Display, Focus-Visible Contrast & Mobile 390x844 Rules
# ---------------------------------------------------------------------------


def test_qa_godel_css_chip_inline_focus_contrast_and_mobile_wrap_rules(tmp_path: Path) -> None:
    """Probe 6: Inline code chips, focus-visible WCAG AA >= 4.5:1 & 390x844 wrap/tap targets."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    css = client.get("/static/styles.css").text

    # Inline code chip wrap rules prevent horizontal overflow on long unspaced VIRTUAL_ENV paths
    code_rule = re.search(r"\.crew-friction\s+\.md-inline-code\s*\{([^}]+)\}", css)
    assert code_rule is not None
    assert "overflow-wrap: anywhere;" in code_rule.group(1)
    assert "word-break: break-word;" in code_rule.group(1)

    # Focus-visible indicator contrast against both danger (#3b131b) and warn (#36290c) surfaces
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    assert _contrast_ratio(palette["--accent"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--accent"], palette["--warn-bg"]) >= 4.5

    # Mobile (@media (max-width: 640px)) vertical stacking, full body width, >=34px toggle height
    mobile_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{([\s\S]+)$", css)
    assert mobile_match is not None
    mobile_css = mobile_match.group(1)
    assert re.search(r"\.crew-friction\s*\{[^}]*flex-direction:\s*column;", mobile_css)
    assert re.search(r"\.crew-friction-body\s*\{[^}]*flex:\s*0\s+1\s+auto;", mobile_css)
    assert re.search(r"\.crew-friction-body\s*\{[^}]*width:\s*100%;", mobile_css)
    assert re.search(
        r"\.crew-friction\s+\.btn-text-toggle\s*\{[^}]*min-height:\s*34px;",
        mobile_css,
    )


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 7: Stale-PID Transition, Symlink Escape & Exact Cap
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_stale_pid_transition_symlink_escape_and_exact_cap(
    tmp_path: Path,
) -> None:
    """Cycle 2 Probe 7: Dead-PID transition keeps sanitized reason; live PID & symlink blocked."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    # Create a live PID directory in proc_root matching current process with nostromo-crew cmdline
    live_pid = os.getpid()
    (proc_root / str(live_pid)).mkdir()
    (proc_root / str(live_pid) / "stat").write_text(
        f"{live_pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8"
    )
    (proc_root / str(live_pid) / "cmdline").write_bytes(
        b"python3\x00/home/agent/.local/bin/nostromo-crew\x00--ticket\x00TKT-0210\x00"
    )

    # 1. Dead-PID "running" JSON transitions to "failed" and preserves sanitized failure_reason
    exact_1000 = "x" * MAX_FAILURE_REASON_CHARS
    (state_dir / "TKT-0201.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0201",
                "project": "nostromo-hq",
                "status": "running",
                "pid": 99999999,
                "current_stage": "MERGE-CONFLICT",
                "started_at": "2026-12-10T01:00:00+01:00",
                "failure_reason": exact_1000,
            }
        ),
        encoding="utf-8",
    )

    # 2. Dead-PID "running" JSON with non-string failure_reason safely yields None
    for idx, bad_val in enumerate((True, 42, ["a"], {"err": "x"}, "   \x00\t\n  "), start=2):
        (state_dir / f"TKT-020{idx}.json").write_text(
            json.dumps(
                {
                    "ticket_key": f"TKT-020{idx}",
                    "project": "nostromo-hq",
                    "status": "running",
                    "pid": 99999999,
                    "current_stage": "MERGE-CONFLICT",
                    "started_at": "2026-12-10T01:00:00+01:00",
                    "failure_reason": bad_val,
                }
            ),
            encoding="utf-8",
        )

    # 3. Live-PID "running" JSON with stale failure_reason MUST force failure_reason=None
    (state_dir / "TKT-0210.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0210",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "current_stage": "DEV-C1",
                "started_at": "2026-12-10T02:00:00+01:00",
                "failure_reason": "Stale conflict must never surface while running",
            }
        ),
        encoding="utf-8",
    )

    # 4. Symlink escaping crew-state directory MUST be skipped
    escaped_file = outside_dir / "TKT-0299.json"
    escaped_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0299",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "failure_reason": "Escaped symlink secret",
            }
        ),
        encoding="utf-8",
    )
    (state_dir / "TKT-0299.json").symlink_to(escaped_file)

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
        allow_insecure_bind=True,
    )
    manager = CrewManager(settings, proc_root=proc_root)
    runs = {r.ticket_key: r for r in manager._read_state_files()}

    assert runs["TKT-0201"].status == "failed"
    assert runs["TKT-0201"].failure_reason == exact_1000
    assert len(runs["TKT-0201"].failure_reason) == MAX_FAILURE_REASON_CHARS

    for idx in range(2, 7):
        key = f"TKT-020{idx}"
        assert runs[key].status == "failed"
        assert runs[key].failure_reason is None

    assert runs["TKT-0210"].status == "running"
    assert runs["TKT-0210"].failure_reason is None

    assert "TKT-0299" not in runs


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 9: Exhaustive WCAG AA Contrast Matrix for All Banner Chips
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_exhaustive_wcag_aa_contrast_matrix(tmp_path: Path) -> None:
    """Cycle 2 Probe 9: Verify every danger/warn text, chip, and toggle state meets >= 4.5:1."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    css = client.get("/static/styles.css").text
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))

    def resolve_color(expr: str) -> str:
        expr = expr.strip()
        m = re.match(r"var\((--[a-z0-9-]+)\)", expr)
        if m:
            return palette[m.group(1)]
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", expr), f"Unexpected color token: {expr}"
        return expr

    def extract_rule_colors(selector_pattern: str) -> tuple[str | None, str | None]:
        match = re.search(selector_pattern + r"\s*\{([^}]+)\}", css)
        assert match is not None, f"Missing CSS rule matching {selector_pattern}"
        body = match.group(1)
        fg_m = re.search(r"(?:^|[\s;])color\s*:\s*([^;]+);", body)
        bg_m = re.search(r"background(?:-color)?\s*:\s*([^;]+);", body)
        return (
            resolve_color(fg_m.group(1)) if fg_m else None,
            resolve_color(bg_m.group(1)) if bg_m else None,
        )

    # Every inline chip inside danger and warn must have >= 4.5:1 fg/bg contrast
    chip_selectors = [
        r"\.crew-friction\.is-danger\s+\.md-inline-code",
        r"\.crew-friction\.is-danger\s+\.note-token-ticket",
        r"\.crew-friction\.is-danger\s+\.note-token-sha",
        r"\.crew-friction\.is-warn\s+\.md-inline-code",
        r"\.crew-friction\.is-warn\s+\.note-token-ticket",
        r"\.crew-friction\.is-warn\s+\.note-token-sha",
    ]
    for sel in chip_selectors:
        fg, bg = extract_rule_colors(sel)
        assert fg is not None and bg is not None, f"Expected fg and bg in {sel}"
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"{sel}: contrast {ratio:.2f}:1 ({fg} on {bg}) < 4.5:1"

    # Toggle default & hover states on danger and warn
    toggle_fg, _ = extract_rule_colors(r"\.crew-friction\s+\.btn-text-toggle")
    assert toggle_fg is not None
    assert _contrast_ratio(toggle_fg, palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(toggle_fg, palette["--warn-bg"]) >= 4.5

    for variant in ("is-danger", "is-warn"):
        h_fg, h_bg = extract_rule_colors(rf"\.crew-friction\.{variant}\s+\.btn-text-toggle:hover")
        assert h_fg is not None and h_bg is not None
        assert _contrast_ratio(h_fg, h_bg) >= 4.5

    # Body text & label text on danger and warn surfaces
    assert _contrast_ratio(palette["--text-primary"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--danger-text"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--text-primary"], palette["--warn-bg"]) >= 4.5
    assert _contrast_ratio(palette["--warn-text"], palette["--warn-bg"]) >= 4.5
