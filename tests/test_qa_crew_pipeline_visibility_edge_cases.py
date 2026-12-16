"""QA GÖDEL Check adversarial & regression tests for TKT-0005 crew pipeline visibility."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.crew import (
    CrewManager,
    _read_log_for_parsing,
    parse_crew_log,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewStageStep,
    CrewStartRequest,
    TicketDetailProxy,
    WorkloadsPayload,
)


class _IdAuditParser(HTMLParser):
    """Collect all HTML element IDs from index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name == "id" and value is not None:
                self.all_ids.append(value)


class _FakeProcess:
    def __init__(self, pid: int = 7777, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode

    def poll(self) -> int | None:
        return self.returncode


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


def _make_ticket(ticket_id: int, project: str = "nostromo-hq") -> TicketDetailProxy:
    return TicketDetailProxy(
        id=ticket_id,
        ticket_key=f"TKT-{ticket_id:04d}",
        project=project,
        type="feature",
        title="QA adversarial ticket",
        description="Adversarial verification ticket",
        status="open",
        branch=f"feat/TKT-{ticket_id:04d}-qa",
        commit_hash=None,
        created_at="2026-12-09T23:59:50-05:00",
        updated_at="2026-12-09T23:59:50-05:00",
        context=[],
    )


def test_godel_probe_spoof_resistance_xss_payloads_and_invalid_clocks(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Anchored parser rejects stdout/stage spoofs, CRLF, invalid clocks & XSS."""
    spoofed_log = "\r\n".join(
        [
            "18:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "   18:00:05 [INFO] ==> Starting BOSS-SHIP in /tmp/evil",
            "agent stdout: ==> Starting DEV-C9 in /tmp/evil",
            "Cycle 1 results -> QA: True | UI Grader: True",
            "24:00:00 [INFO] ==> Starting DEV-C1 in /tmp/invalid-hour",
            "99:99:99 [INFO] <== Finished BOSS-PLAN (exit=1)",
            "18:00:10 [INFO] ==> Starting <script>alert(1)</script> in /tmp/xss",
            "18:00:11 [INFO] ==> Starting FAKE-C1 in /tmp/unknown",
            "18:00:12 [WARNING] ==> Starting BOSS-SHIP in /tmp/warn-level-ignored",
            "18:01:00 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "18:01:01 [INFO] --- Cycle 1/3 ---",
            "18:01:02 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "<img src=x onerror=alert(1)>",
        ]
    )

    parsed = parse_crew_log(
        spoofed_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
        max_cycles=3,
    )

    assert [s.stage for s in parsed.stage_history] == ["BOSS-PLAN", "DEV-C1"]
    assert parsed.active_roles == ["dev"]
    assert parsed.current_stage == "DEV-C1"
    assert parsed.current_cycle == 1
    assert parsed.friction_summary is None

    # Verify invalid/missing started_at degrades gracefully without crashing.
    parsed_bad_ts = parse_crew_log(
        spoofed_log,
        started_at="not-a-timestamp",
        run_status="running",
    )
    assert parsed_bad_ts.active_roles == ["dev"]
    assert all(step.started_at is None for step in parsed_bad_ts.stage_history)

    # Verify zero unsafe DOM/script sinks in all newly introduced frontend functions.
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                allow_insecure_bind=True,
            )
        )
    )
    js = client.get("/static/app.js").text
    for fn_name in (
        "formatCrewLiveActorLabel",
        "formatCrewRunLiveTooltip",
        "formatStageTooltip",
        "computeCrewPipelineSteps",
        "renderBossCrewStepper",
        "renderBossCrewFriction",
        "renderBossCrewControls",
    ):
        body = _extract_js_function(js, fn_name)
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert sink not in body, f"Unsafe sink {sink!r} found in {fn_name}"


def test_godel_probe_parallel_partial_completion_ui_designer_and_multi_project_concurrency(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Partial parallel failures, 4-role invariant & multi-project attribution."""
    # QA-C1 exits non-zero (crash/timeout) while UI-GRADER-C1 is still running.
    partial_fail_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 1/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:01:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:01:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:01:01 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo",
            "18:02:00 [INFO] <== Finished QA-C1 (exit=1)",
        ]
    )
    parsed_partial = parse_crew_log(
        partial_fail_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert parsed_partial.active_roles == ["ui-grader"]
    assert parsed_partial.current_stage == "UI-GRADER-C1"
    qa_step = next(s for s in parsed_partial.stage_history if s.stage == "QA-C1")
    ui_step = next(s for s in parsed_partial.stage_history if s.stage == "UI-GRADER-C1")
    assert qa_step.status == "failed"
    assert qa_step.exit_code == 1
    assert ui_step.status == "running"

    # Three concurrent projects: newest DEV-C2, older DEV-C1 + QA-C1, and UI-DESIGNER.
    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        allow_insecure_bind=True,
    )
    crew_payload = CrewRunsPayload(
        status="ok",
        active_projects=["host-pulse", "nostromo-hq", "nostromo-tickets"],
        runs=[
            CrewRunInfo(
                ticket_id=10,
                ticket_key="TKT-0010",
                project="nostromo-hq",
                status="running",
                pid=6001,
                started_at="2026-12-09T19:00:00+01:00",
                log_file="/tmp/tkt10.log",
                command="nostromo-crew /tmp/hq --ticket TKT-0010",
                current_cycle=2,
                max_cycles=3,
                active_roles=["dev"],
                current_stage="DEV-C2",
                stage_history=[
                    CrewStageStep(
                        stage="DEV-C2",
                        role="dev",
                        step="dev",
                        cycle=2,
                        status="running",
                    )
                ],
            ),
            CrewRunInfo(
                ticket_id=11,
                ticket_key="TKT-0011",
                project="nostromo-tickets",
                status="running",
                pid=6002,
                started_at="2026-12-09T18:55:00+01:00",
                log_file="/tmp/tkt11.log",
                command="nostromo-crew /tmp/tkt --ticket TKT-0011",
                current_cycle=1,
                max_cycles=3,
                active_roles=["dev", "qa"],
                current_stage="DEV-C1 + QA-C1",
                stage_history=[
                    CrewStageStep(
                        stage="DEV-C1",
                        role="dev",
                        step="dev",
                        cycle=1,
                        status="running",
                    ),
                    CrewStageStep(
                        stage="QA-C1",
                        role="qa",
                        step="verify",
                        cycle=1,
                        status="running",
                    ),
                ],
            ),
            CrewRunInfo(
                ticket_id=12,
                ticket_key="TKT-0012",
                project="host-pulse",
                status="running",
                pid=6003,
                started_at="2026-12-09T18:50:00+01:00",
                log_file="/tmp/tkt12.log",
                command="nostromo-crew /tmp/hp --ticket TKT-0012",
                active_roles=["ui-designer"],
                current_stage="UI-DESIGNER",
                stage_history=[
                    CrewStageStep(
                        stage="UI-DESIGNER",
                        role="ui-designer",
                        step="design",
                        cycle=None,
                        status="running",
                    )
                ],
            ),
        ],
    )

    agents = collect_agents(
        settings,
        workloads=WorkloadsPayload(status="ok", user="agent"),
        crew=crew_payload,
    )
    assert [a.role for a in agents.agents] == ["boss", "ui-designer", "dev", "qa", "ui-grader"]
    by_role = {a.role: a for a in agents.agents}
    # Newest-first deterministic attribution for dev (TKT-0010 beats TKT-0011)
    assert by_role["dev"].is_running is True
    assert by_role["dev"].active_ticket_key == "TKT-0010"
    assert by_role["dev"].active_stage == "DEV-C2"
    assert by_role["dev"].active_cycle == 2
    # QA attributes from second concurrent project TKT-0011
    assert by_role["qa"].is_running is True
    assert by_role["qa"].active_ticket_key == "TKT-0011"
    assert by_role["qa"].active_stage == "QA-C1"
    assert by_role["qa"].active_cycle == 1
    # UI-Designer attributes strictly to TKT-0012 (pre-cycle) without polluting Boss or UI-Grader
    assert by_role["ui-designer"].is_running is True
    assert by_role["ui-designer"].active_ticket_key == "TKT-0012"
    assert by_role["ui-designer"].active_stage == "UI-DESIGNER"
    assert by_role["ui-designer"].active_cycle is None
    assert by_role["boss"].is_running is False
    assert by_role["ui-grader"].is_running is False

    # Verify frontend strictly scopes stepper & friction to ticketRun (zero cross-ticket bleed).
    client = TestClient(create_app(settings))
    js = client.get("/static/app.js").text
    controls_fn = _extract_js_function(js, "renderBossCrewControls")
    assert "renderBossCrewStepper(ticketRun);" in controls_fn
    assert "renderBossCrewFriction(ticketRun, detail);" in controls_fn
    assert "renderBossCrewStepper(displayRun)" not in controls_fn
    assert "renderBossCrewFriction(displayRun)" not in controls_fn


def test_godel_probe_scroll_out_midnight_rollover_startup_skew_and_cache_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3: >150-line scroll-out past log_tail, midnight/skew & cache/DOM parity."""
    workspace = tmp_path / "workspace"
    (workspace / "nostromo-hq").mkdir(parents=True)
    fake_bin = tmp_path / "nostromo-crew"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(
        "nostromo_hq.collectors.crew.fetch_ticket_detail",
        lambda _s, tid: _make_ticket(int(tid)),
    )

    fake_proc = _FakeProcess(pid=8088, returncode=None)

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProcess:
        stdout = kwargs["stdout"]
        lines = [
            "23:59:55 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "23:59:59 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "00:00:05 [INFO] --- Cycle 1/3 ---",
            "00:00:06 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            *[f"build log line {i}" for i in range(1, 90)],
            "00:01:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "00:01:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            *[f"qa log line {i}" for i in range(1, 90)],
        ]
        stdout.write("\n".join(lines) + "\n")
        stdout.flush()
        return fake_proc

    monkeypatch.setattr("nostromo_hq.collectors.crew.subprocess.Popen", fake_popen)
    monkeypatch.setattr(
        "nostromo_hq.collectors.crew._now_iso",
        lambda: "2026-12-09T23:59:50-05:00",
    )

    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_bin=str(fake_bin),
        crew_log_dir=tmp_path / "logs",
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    manager = CrewManager(settings)
    info = manager.start_for_ticket("5", CrewStartRequest(skip_ui=True, max_cycles=3))

    # BOSS-PLAN and DEV-C1 completely scrolled out of 40-line log_tail yet remain in stage_history.
    assert "BOSS-PLAN" not in info.log_tail
    assert "DEV-C1" not in info.log_tail
    assert [s.stage for s in info.stage_history] == ["BOSS-PLAN", "DEV-C1", "QA-C1"]
    assert info.stage_history[0].started_at == "2026-12-09T23:59:55-05:00"
    assert info.stage_history[1].started_at == "2026-12-10T00:00:06-05:00"
    assert info.stage_history[2].started_at == "2026-12-10T00:01:01-05:00"
    assert info.active_roles == ["qa"]

    # Midnight startup skew: started_at is 1s after midnight while first log line is 23:59:59.
    skew_parsed = parse_crew_log(
        "23:59:59 [INFO] ==> Starting BOSS-PLAN in /tmp/repo\n"
        "00:01:00 [INFO] <== Finished BOSS-PLAN (exit=0)\n",
        started_at="2026-12-10T00:00:01+01:00",
        run_status="succeeded",
        run_exit_code=0,
    )
    assert skew_parsed.stage_history[0].started_at == "2026-12-09T23:59:59+01:00"
    assert skew_parsed.stage_history[0].finished_at == "2026-12-10T00:01:00+01:00"

    # DOM ID uniqueness & static asset cache/byte parity.
    client = TestClient(create_app(settings))
    index_resp = client.get("/")
    assert index_resp.headers.get("cache-control") == "no-cache"
    parser = _IdAuditParser()
    parser.feed(index_resp.text)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", index_resp.text)
    assert js_match is not None
    js_v6 = client.get(js_match.group(0))
    js_raw = client.get("/static/app.js")
    assert js_v6.headers.get("cache-control") == "no-cache"
    assert js_raw.headers.get("cache-control") == "no-cache"
    assert js_v6.content == js_raw.content
    assert js_match.group(1) == hashlib.sha256(js_raw.content).hexdigest()[:8]
    referenced_ids = set(re.findall(r'document\.getElementById\("([^"]+)"\)', js_v6.text))
    assert referenced_ids - set(parser.all_ids) == set()


def test_def1_post_bounce_mid_stage_crash_reports_abort_not_escalation_or_resolved() -> None:
    """DEF-1: Post-bounce mid-stage crash must report Aborted, not Escalated or Resolved."""
    # Scenario A: Cycle 1 failed -> Cycle 2 DEV-C2 crashed with SIGKILL (exit 137, no Finished).
    crash_in_c2_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 1/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:01:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:01:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:02:00 [INFO] <== Finished QA-C1 (exit=0)",
            "18:02:01 [INFO] Cycle 1 results -> QA: False | UI Grader: True",
            "18:02:02 [INFO] --- Cycle 2/3 ---",
            "18:02:03 [INFO] ==> Starting DEV-C2 in /tmp/repo",
        ]
    )
    parsed_c2_crash = parse_crew_log(
        crash_in_c2_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=137,
        max_cycles=3,
    )
    assert parsed_c2_crash.active_roles == []
    assert parsed_c2_crash.friction_summary is not None
    assert "DEV-C2" in parsed_c2_crash.friction_summary
    assert "137" in parsed_c2_crash.friction_summary
    assert not parsed_c2_crash.friction_summary.startswith("Escalated")

    # Scenario B: Cycle 1 failed -> Cycle 2 passed -> BOSS-SHIP crashed mid-stage (exit 137).
    crash_in_ship_log = "\n".join(
        [
            crash_in_c2_log,
            "18:03:00 [INFO] <== Finished DEV-C2 (exit=0)",
            "18:03:01 [INFO] ==> Starting QA-C2 in /tmp/repo",
            "18:04:00 [INFO] <== Finished QA-C2 (exit=0)",
            "18:04:01 [INFO] Cycle 2 results -> QA: True | UI Grader: True",
            "18:04:02 [INFO] ==> Starting BOSS-SHIP in /tmp/repo",
        ]
    )
    parsed_ship_crash = parse_crew_log(
        crash_in_ship_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=137,
        max_cycles=3,
    )
    assert parsed_ship_crash.active_roles == []
    assert parsed_ship_crash.friction_summary is not None
    assert "BOSS-SHIP" in parsed_ship_crash.friction_summary
    assert "resolved" not in parsed_ship_crash.friction_summary.lower()


def test_def2_unrelated_stdout_timestamp_lines_do_not_corrupt_stage_dates() -> None:
    """DEF-2: Unrelated HH:MM:SS [INFO] subprocess output must not shift stage dates +24h."""
    log_with_subprocess_timestamps = "\n".join(
        [
            "18:45:58 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "00:01:10 [INFO] pytest fixture emitted an unrelated timestamped log line",
            "00:02:00 [INFO] ==> Starting FAKE-STAGE in /tmp/unknown",
            "18:49:00 [INFO] <== Finished DEV-C1 (exit=0)",
        ]
    )
    parsed = parse_crew_log(
        log_with_subprocess_timestamps,
        started_at="2026-12-09T18:45:58+01:00",
        run_status="succeeded",
        run_exit_code=0,
    )
    assert len(parsed.stage_history) == 1
    assert parsed.stage_history[0].started_at == "2026-12-09T18:45:58+01:00"
    assert parsed.stage_history[0].finished_at == "2026-12-09T18:49:00+01:00"


def test_def3_frontend_verify_step_does_not_show_passed_on_failed_unverdicted_run(
    tmp_path: Path,
) -> None:
    """DEF-3: Unverdicted completed verify stages on a failed run must not render C# pass."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                allow_insecure_bind=True,
            )
        )
    )
    js = client.get("/static/app.js").text
    stepper_fn = _extract_js_function(js, "computeCrewPipelineSteps")

    # After the `every(passed || (completed && succeeded))` branch, hitting `some(completed)` with
    # `!isRunActive` means the run FAILED before a verdict arrived — it must NEVER map to "passed".
    assert 'verifyStep.state = isRunActive ? "active" : "passed";' not in stepper_fn
    assert "verifyStep.sub = isRunActive ? `${cTag}…` : `${cTag} pass`;" not in stepper_fn


def test_def4_large_log_over_2mib_does_not_leak_ghost_running_stages(tmp_path: Path) -> None:
    """DEF-4: Logs > 2 MiB must not drop middle Finished markers and leak ghost active roles."""
    log_path = tmp_path / "large-crew.log"
    head = (
        "18:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo\n"
        "18:01:00 [INFO] <== Finished BOSS-PLAN (exit=0)\n"
        "18:01:01 [INFO] --- Cycle 1/3 ---\n"
        "18:01:02 [INFO] ==> Starting DEV-C1 in /tmp/repo\n"
    )
    filler_before_finish = ("a" * 100 + "\n") * 6000  # ~606 KB
    mid_finish = "18:05:00 [INFO] <== Finished DEV-C1 (exit=0)\n"
    filler_after_finish = ("b" * 100 + "\n") * 17000  # ~1.72 MB
    tail = (
        "18:05:01 [INFO] ==> Starting QA-C1 in /tmp/repo\n"
        "18:05:01 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo\n"
    )
    log_path.write_text(
        head + filler_before_finish + mid_finish + filler_after_finish + tail,
        encoding="utf-8",
    )

    parsed = parse_crew_log(
        _read_log_for_parsing(log_path),
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert parsed.active_roles == ["qa", "ui-grader"]
    assert parsed.current_stage == "QA-C1 + UI-GRADER-C1"
    dev_step = next(s for s in parsed.stage_history if s.stage == "DEV-C1")
    assert dev_step.status == "passed"


def test_godel_cycle2_stream_seek_fallback_binary_bytes_and_eof_without_newline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cycle 2 GÖDEL Probe 4: Binary bytes, >64 KiB spoofs, EOF without NL, >max seek fallback."""
    import nostromo_hq.collectors.crew as crew_mod

    # 1. Non-UTF-8 binary garbage + >64 KiB line with embedded spoof + EOF line without trailing NL
    binary_log = tmp_path / "binary-and-eof.log"
    oversized_with_spoof = (
        b"stdout-"
        + b"\xff\xfe\x80\x00"
        + (b"z" * 70_000)
        + b"18:01:00 [INFO] ==> Starting BOSS-SHIP in /tmp/spoof"
        + (b"w" * 10_000)
        + b"\n"
    )
    payload = (
        b"18:00:00 [INFO] ==> Starting DEV-C1 in /tmp/bad\xffpath\n"
        + oversized_with_spoof
        + b"18:02:00 [INFO] <== Finished DEV-C1 (exit=0)\n"
        + b"18:02:01 [INFO] ==> Starting QA-C1 in /tmp/repo"  # intentionally no trailing \n
    )
    binary_log.write_bytes(payload)

    parsed_bin = parse_crew_log(
        _read_log_for_parsing(binary_log),
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert [s.stage for s in parsed_bin.stage_history] == ["DEV-C1", "QA-C1"]
    assert parsed_bin.stage_history[0].status == "passed"
    assert parsed_bin.active_roles == ["qa"]
    assert parsed_bin.current_stage == "QA-C1"

    # 2. File strictly larger than MAX_PARSE_LOG_BYTES exercising seek + partial-line discard
    monkeypatch.setattr(crew_mod, "MAX_PARSE_LOG_BYTES", 4096)
    monkeypatch.setattr(crew_mod, "_PARSE_TAIL_FALLBACK_BYTES", 1024)

    huge_log = tmp_path / "over-ceiling.log"
    head_part = (
        "18:00:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo\n"
        "18:00:30 [INFO] <== Finished BOSS-PLAN (exit=0)\n"
        "18:00:31 [INFO] --- Cycle 1/3 ---\n"
        "18:00:32 [INFO] ==> Starting DEV-C1 in /tmp/repo\n"
        "18:01:00 [INFO] <== Finished DEV-C1 (exit=0)\n"
    )
    # Pad well beyond 4096 bytes so seek lands mid-line before the tail events
    mid_pad = ("noise line with padding " + ("x" * 70) + "\n") * 80
    tail_part = (
        "18:05:00 [INFO] ==> Starting QA-C1 in /tmp/repo\n"
        "18:05:00 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo\n"
    )
    huge_log.write_text(head_part + mid_pad + tail_part, encoding="utf-8")
    assert huge_log.stat().st_size > 4096

    parsed_huge = parse_crew_log(
        _read_log_for_parsing(huge_log),
        started_at="2026-12-09T18:00:00+01:00",
        run_status="running",
    )
    assert [s.stage for s in parsed_huge.stage_history] == [
        "BOSS-PLAN",
        "DEV-C1",
        "QA-C1",
        "UI-GRADER-C1",
    ]
    assert parsed_huge.active_roles == ["qa", "ui-grader"]
    assert parsed_huge.current_stage == "QA-C1 + UI-GRADER-C1"

    # 3. Non-regular path (directory) and missing path return empty cleanly
    assert _read_log_for_parsing(tmp_path) == ""
    assert _read_log_for_parsing(tmp_path / "does-not-exist.log") == ""


def test_godel_cycle2_parallel_mid_stage_crash_jitter_and_skip_ui_escalation() -> None:
    """Cycle 2 GÖDEL Probe 5: Parallel SIGKILL crash, -1s thread jitter & skip_ui escalation."""
    # 1. Parallel QA-C2 + UI-GRADER-C2 both killed mid-stage after Cycle 1 bounce
    parallel_crash_log = "\n".join(
        [
            "18:00:00 [INFO] --- Cycle 1/3 ---",
            "18:00:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "18:01:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "18:01:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "18:01:01 [INFO] ==> Starting UI-GRADER-C1 in /tmp/repo",
            "18:02:02 [INFO] <== Finished QA-C1 (exit=0)",
            "18:02:01 [INFO] <== Finished UI-GRADER-C1 (exit=0)",  # -1s thread jitter
            "18:02:03 [INFO] Cycle 1 results -> QA: False | UI Grader: True",
            "18:02:04 [INFO] --- Cycle 2/3 ---",
            "18:02:05 [INFO] ==> Starting DEV-C2 in /tmp/repo",
            "18:03:00 [INFO] <== Finished DEV-C2 (exit=0)",
            "18:03:01 [INFO] ==> Starting QA-C2 in /tmp/repo",
            "18:03:01 [INFO] ==> Starting UI-GRADER-C2 in /tmp/repo",
        ]
    )
    parsed_kill = parse_crew_log(
        parallel_crash_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=137,
        max_cycles=3,
    )
    assert parsed_kill.active_roles == []
    assert parsed_kill.friction_summary == "Aborted: QA-C2 + UI-GRADER-C2 exited with code 137"
    qa_c2 = next(s for s in parsed_kill.stage_history if s.stage == "QA-C2")
    ui_c2 = next(s for s in parsed_kill.stage_history if s.stage == "UI-GRADER-C2")
    assert qa_c2.status == "failed"
    assert ui_c2.status == "failed"
    # Verify -1s parallel thread jitter did NOT roll current_date to tomorrow
    ui_c1 = next(s for s in parsed_kill.stage_history if s.stage == "UI-GRADER-C1")
    assert ui_c1.finished_at == "2026-12-09T18:02:01+01:00"
    assert qa_c2.started_at == "2026-12-09T18:03:01+01:00"

    # Without run_exit_code, reports terminated unexpectedly
    parsed_unknown_rc = parse_crew_log(
        parallel_crash_log,
        started_at="2026-12-09T18:00:00+01:00",
        run_status="failed",
        run_exit_code=None,
        max_cycles=3,
    )
    assert (
        parsed_unknown_rc.friction_summary
        == "Aborted: QA-C2 + UI-GRADER-C2 terminated unexpectedly"
    )

    # 2. skip_ui=True 3-cycle escalation + unrelated midnight noise before real midnight crossing
    skip_ui_esc_log = "\n".join(
        [
            "23:55:00 [INFO] ==> Starting BOSS-PLAN in /tmp/repo",
            "00:01:00 [INFO] subprocess printed unrelated timestamped output",
            "23:56:00 [INFO] <== Finished BOSS-PLAN (exit=0)",
            "23:57:00 [INFO] --- Cycle 1/3 ---",
            "23:57:01 [INFO] ==> Starting DEV-C1 in /tmp/repo",
            "23:58:00 [INFO] <== Finished DEV-C1 (exit=0)",
            "23:58:01 [INFO] ==> Starting QA-C1 in /tmp/repo",
            "23:59:00 [INFO] <== Finished QA-C1 (exit=0)",
            "23:59:01 [INFO] Cycle 1 results -> QA: False | UI Grader: True",
            "23:59:10 [INFO] --- Cycle 2/3 ---",
            "23:59:11 [INFO] ==> Starting DEV-C2 in /tmp/repo",
            "23:59:50 [INFO] <== Finished DEV-C2 (exit=0)",
            "23:59:51 [INFO] ==> Starting QA-C2 in /tmp/repo",
            "00:00:10 [INFO] <== Finished QA-C2 (exit=0)",
            "00:00:11 [INFO] Cycle 2 results -> QA: False | UI Grader: True",
            "00:00:12 [INFO] --- Cycle 3/3 ---",
            "00:00:13 [INFO] ==> Starting DEV-C3 in /tmp/repo",
            "00:00:50 [INFO] <== Finished DEV-C3 (exit=0)",
            "00:00:51 [INFO] ==> Starting QA-C3 in /tmp/repo",
            "00:01:20 [INFO] <== Finished QA-C3 (exit=0)",
            "00:01:21 [INFO] Cycle 3 results -> QA: False | UI Grader: True",
            "00:01:22 [ERROR] Max fix cycles (3) reached without full PASS. Escalating to user.",
        ]
    )
    parsed_esc = parse_crew_log(
        skip_ui_esc_log,
        started_at="2026-12-09T23:55:00+01:00",
        run_status="failed",
        run_exit_code=2,
        skip_ui=True,
        max_cycles=3,
    )
    assert parsed_esc.friction_summary == "Escalated (3/3): QA failed Cycle 3"
    assert len(parsed_esc.friction_summary) <= 140
    assert "\n" not in parsed_esc.friction_summary
    assert all(s.role not in {"ui-designer", "ui-grader"} for s in parsed_esc.stage_history)
    # BOSS-PLAN stayed on Dec 9 (immune to 00:01:00 subprocess noise), QA-C2 finished on Dec 10
    boss_plan = next(s for s in parsed_esc.stage_history if s.stage == "BOSS-PLAN")
    qa_c2_esc = next(s for s in parsed_esc.stage_history if s.stage == "QA-C2")
    assert boss_plan.finished_at == "2026-12-09T23:56:00+01:00"
    assert qa_c2_esc.started_at == "2026-12-09T23:59:51+01:00"
    assert qa_c2_esc.finished_at == "2026-12-10T00:00:10+01:00"


def test_godel_cycle2_synthetic_dead_run_defense_and_workload_coexistence(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe 6: Dead runs never leak live roles; crew & OS workloads coexist."""
    from nostromo_hq.models import ProcessWorkload

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        workload_user="agent",
        allow_insecure_bind=True,
    )

    # 1. Defense-in-depth: even a corrupted/synthetic dead run with active_roles is ignored
    corrupted_dead_crew = CrewRunsPayload(
        status="ok",
        active_projects=[],
        runs=[
            CrewRunInfo(
                ticket_id=99,
                ticket_key="TKT-0099",
                project="nostromo-hq",
                status="failed",
                pid=9999,
                started_at="2026-12-09T19:00:00+01:00",
                log_file="/tmp/dead.log",
                command="nostromo-crew /tmp/hq --ticket TKT-0099",
                current_cycle=2,
                active_roles=["boss", "dev", "qa", "ui-grader"],
                current_stage="QA-C2 + UI-GRADER-C2",
            )
        ],
    )
    agents_dead = collect_agents(
        settings,
        workloads=WorkloadsPayload(status="ok", user="agent"),
        crew=corrupted_dead_crew,
    )
    for agent in agents_dead.agents:
        assert agent.is_running is False
        assert agent.active_ticket_key is None
        assert agent.active_stage is None
        assert agent.active_cycle is None

    # 2. Coexistence: BOSS-SHIP live crew + synthetic parallel QA/UI without stage_history + pytest
    coexist_crew = CrewRunsPayload(
        status="ok",
        active_projects=["nostromo-hq", "nostromo-tickets"],
        runs=[
            CrewRunInfo(
                ticket_id=5,
                ticket_key="TKT-0005",
                project="nostromo-hq",
                status="running",
                pid=7001,
                started_at="2026-12-09T19:00:00+01:00",
                log_file="/tmp/t5.log",
                command="nostromo-crew /tmp/hq --ticket TKT-0005",
                current_cycle=2,
                active_roles=["boss"],
                current_stage="BOSS-SHIP",
                stage_history=[
                    CrewStageStep(
                        stage="BOSS-SHIP",
                        role="boss",
                        step="ship",
                        cycle=None,
                        status="running",
                    )
                ],
            ),
            CrewRunInfo(
                ticket_id=6,
                ticket_key="TKT-0006",
                project="nostromo-tickets",
                status="running",
                pid=7002,
                started_at="2026-12-09T19:01:00+01:00",
                log_file="/tmp/t6.log",
                command="nostromo-crew /tmp/tkt --ticket TKT-0006",
                current_cycle=2,
                active_roles=["qa", "ui-grader"],
                current_stage="QA-C2 + UI-GRADER-C2",
                stage_history=[],  # synthetic run without stage_history
            ),
        ],
    )
    workloads_with_pytest = WorkloadsPayload(
        status="ok",
        user="agent",
        pytest_count=1,
        processes=[
            ProcessWorkload(
                pid=8888,
                category="pytest",
                command="uv run pytest",
                elapsed_seconds=4,
                cpu_percent=12.0,
                mem_percent=1.2,
            )
        ],
    )
    agents_live = collect_agents(
        settings,
        workloads=workloads_with_pytest,
        crew=coexist_crew,
    )
    by_role = {a.role: a for a in agents_live.agents}
    # Boss gets BOSS-SHIP with active_cycle=None (even though run.current_cycle=2)
    assert by_role["boss"].is_running is True
    assert by_role["boss"].active_ticket_key == "TKT-0005"
    assert by_role["boss"].active_stage == "BOSS-SHIP"
    assert by_role["boss"].active_cycle is None
    # Dev gets workload-only is_running=True without crew fields leaking from other runs
    assert by_role["dev"].is_running is True
    assert by_role["dev"].active_ticket_key is None
    assert by_role["dev"].active_stage is None
    assert by_role["dev"].active_cycle is None
    # Synthetic parallel QA + UI-Grader split combined current_stage cleanly per role
    assert by_role["qa"].is_running is True
    assert by_role["qa"].active_ticket_key == "TKT-0006"
    assert by_role["qa"].active_stage == "QA-C2"
    assert by_role["qa"].active_cycle == 2
    assert by_role["ui-grader"].is_running is True
    assert by_role["ui-grader"].active_ticket_key == "TKT-0006"
    assert by_role["ui-grader"].active_stage == "UI-GRADER-C2"
    assert by_role["ui-grader"].active_cycle == 2
