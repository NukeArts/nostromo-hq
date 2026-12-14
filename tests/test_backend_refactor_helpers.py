"""Deterministic unit tests for refactored backend phase helpers (TKT-0225)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nostromo_hq.collectors.crew_parsing import (
    _apply_crew_log_line,
    _build_friction_summary,
    _close_orphaned_stages,
    _CrewLogParseState,
    _LogTimestampTracker,
    _reconstruct_log_ts,
)
from nostromo_hq.collectors.cve_researcher import _build_query_slots
from nostromo_hq.collectors.cve_watchdog import _validate_drift_request
from nostromo_hq.collectors.dependencies import DependenciesError
from nostromo_hq.collectors.telemetry import (
    _filter_telemetry_runs,
    _parse_telemetry_lines,
    _summarize_telemetry_runs,
)
from nostromo_hq.collectors.timeline import (
    TimelineQueryError,
    TimelineSources,
    _resolve_timeline_window,
    collect_timeline,
)
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.uber_agent_stream import apply_ndjson_event
from nostromo_hq.collectors.usage_quotas import _merge_codex_quotas
from nostromo_hq.collectors.usage_quotas_codex import (
    CodexRateLimitSnapshot,
    _extract_codex_rate_limits,
)
from nostromo_hq.config import (
    DashboardSettings,
    _env_float,
    _env_int,
    _env_optional_str,
    _env_path,
    _env_str,
)
from nostromo_hq.models import UberAgentState
from nostromo_hq.models.cve_researcher import DriftRemediateRequest
from nostromo_hq.models.dependencies import DependencyPackage
from nostromo_hq.models.usage_quotas import QuotaBucket, QuotaSnapshot


def test_config_env_helpers_and_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TEST_STR_VAR", "  http://example.local///  ")
    monkeypatch.setenv("TEST_EMPTY_VAR", "   ")
    monkeypatch.setenv("TEST_INT_BAD", "not-an-int")
    monkeypatch.setenv("TEST_FLOAT_OUT_OF_RANGE", "9999")
    monkeypatch.setenv("TEST_PATH_VAR", str(tmp_path / "custom"))

    assert _env_str("TEST_STR_VAR", "fallback", rstrip_chars="/") == "http://example.local"
    assert _env_str("TEST_EMPTY_VAR", "fallback") == "fallback"
    assert _env_optional_str("TEST_EMPTY_VAR") is None
    assert _env_int("TEST_INT_BAD", 8080) == 8080
    assert _env_int("TEST_INT_BAD", 8080, override=9001) == 9001
    assert _env_float("TEST_FLOAT_OUT_OF_RANGE", 30.0, min_value=0.0, max_value=3600.0) == 30.0
    assert _env_path("TEST_PATH_VAR", tmp_path / "default") == tmp_path / "custom"

    monkeypatch.setenv("NOSTROMO_HQ_PORT", "bad")
    monkeypatch.setenv("NOSTROMO_HQ_TICKETS_API_URL", "http://127.0.0.1:8081///")
    settings = DashboardSettings.from_env(host="127.0.0.1")
    assert settings.port == 8080
    assert settings.tickets_api_url == "http://127.0.0.1:8081"


def test_crew_log_phase_helpers_midnight_wrap_and_friction() -> None:
    tracker = _LogTimestampTracker.from_started_at("2026-12-14T23:55:00+00:00")
    ts1 = _reconstruct_log_ts(tracker, 23, 58, 0)
    ts2 = _reconstruct_log_ts(tracker, 0, 5, 0)
    assert ts1 == "2026-12-14T23:58:00+00:00"
    assert ts2 == "2026-12-15T00:05:00+00:00"

    state = _CrewLogParseState(
        max_cycles=3,
        ts_tracker=_LogTimestampTracker.from_started_at("2026-12-14T10:00:00+00:00"),
    )
    for line in [
        "10:00:01 [INFO] ==> Starting DEV-C1 in /tmp/wt via CODEX (Model=gpt-5.4, Effort=high)",
        "10:02:00 [INFO] <== Finished DEV-C1 (exit=0)",
        "10:02:05 [INFO] ==> Starting QA-C1",
        "10:03:00 [INFO] <== Finished QA-C1 (exit=0)",
        "10:03:01 [INFO] Cycle 1 results -> QA: False | UI Grader: True",
        "10:03:10 [INFO] ==> Starting DEV-C2",
    ]:
        _apply_crew_log_line(state, line)

    roles, stage, started_at, crashed = _close_orphaned_stages(state, "running")
    assert roles == ["dev"]
    assert stage == "DEV-C2"
    assert started_at == "2026-12-14T10:03:10+00:00"
    assert crashed is None
    assert state.active_engine == "codex"
    assert state.active_model == "gpt-5.4"

    friction = _build_friction_summary(
        state,
        run_status="running",
        run_exit_code=None,
        skip_ui=False,
        active_roles=roles,
        crashed_stage=crashed,
    )
    assert friction == "Fix loop 2/3: QA failed Cycle 1 → Dev fixing"


def test_timeline_sources_dataclass_and_window_validation(tmp_path: Path) -> None:
    with pytest.raises(TimelineQueryError) as exc_info:
        _resolve_timeline_window(hours=0, start=None, end=None, now=None)
    assert exc_info.value.status_code == 422

    now_dt = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    timeline_file = tmp_path / "crew-timeline.jsonl"
    timeline_file.write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0225",
                "project": "nostromo-hq",
                "stage": "DEV-C1",
                "role": "dev",
                "outcome": "passed",
                "started_at": "2026-12-14T10:00:00Z",
                "finished_at": "2026-12-14T10:30:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    sources = TimelineSources(
        crew_timeline_path=timeline_file,
        crew_state_dir=tmp_path / "missing-state",
        runs_jsonl_path=tmp_path / "missing-runs.jsonl",
        transcripts_dir=tmp_path / "missing-transcripts",
        proc_net_dev_path=tmp_path / "missing-proc-net",
        net_counters_path=tmp_path / "net-counters.jsonl",
    )
    payload = collect_timeline(DashboardSettings(), hours=6, now=now_dt, sources=sources)
    crew1 = next(lane for lane in payload.lanes if lane.crew_id == "Crew 1")
    assert len(crew1.spans) == 1
    assert crew1.spans[0].ticket_key == "TKT-0225"


def test_telemetry_parse_summarize_and_filter_helpers(tmp_path: Path) -> None:
    raw_lines = [
        json.dumps(
            {
                "ts": "2026-12-14T11:00:00Z",
                "project": "nostromo-hq",
                "role": "qa",
                "status": "pass",
                "notes": "TKT-0225 ok",
                "crew": "Crew 1",
            }
        ),
        "{malformed",
        json.dumps(
            {
                "ts": "2026-12-14T10:00:00Z",
                "project": "nostromo-hq",
                "role": "dev",
                "status": "ok",
                "notes": "TKT-0225 impl",
                "crew": "Crew 2",
            }
        ),
    ]
    runs, malformed = _parse_telemetry_lines(raw_lines, tmp_path / "runs.jsonl")
    assert malformed == 1
    assert len(runs) == 2

    ref_now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    summary = _summarize_telemetry_runs(
        runs,
        window_start=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
        window_end=ref_now,
    )
    assert summary.total_runs == 2
    assert summary.qa_pass_count == 1
    assert summary.avg_cycles == 1.0

    filtered = _filter_telemetry_runs(
        runs, project="nostromo-hq", role="qa", status=None, crew=None
    )
    assert len(filtered) == 1
    assert filtered[0].role == "qa"


def test_cve_drift_validation_and_osv_slot_dedup() -> None:
    raw_pkg, projects, target = _validate_drift_request(
        DriftRemediateRequest(
            package="fastapi",
            ecosystem="pypi",
            projects=["nostromo-hq"],
            target_version="0.115.0",
        )
    )
    assert raw_pkg == "fastapi"
    assert projects == {"nostromo-hq"}
    assert target == "0.115.0"

    with pytest.raises(DependenciesError):
        _validate_drift_request(DriftRemediateRequest(package="bad pkg; rm -rf", ecosystem="pypi"))

    pkg = DependencyPackage(
        name="fastapi",
        normalized_name="fastapi",
        ecosystem="pypi",
        versions=["0.115.0", "0.115.0"],
        projects=["nostromo-hq"],
        manifests=["uv.lock"],
    )
    slots = _build_query_slots([pkg])
    assert len(slots) == 1
    assert slots[0].version == "0.115.0"


def test_usage_quotas_merge_and_codex_rate_limit_extraction() -> None:
    now_dt = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    rl = _extract_codex_rate_limits(
        {
            "rate_limits": {
                "plan_type": "pro",
                "primary": {"used_percent": 25.0, "resets_at": 1765713600},
            }
        },
        "2026-12-14T11:55:00Z",
        fallback_mtime=0.0,
    )
    assert isinstance(rl, CodexRateLimitSnapshot)
    assert len(rl.buckets) == 1

    base = QuotaSnapshot(status="unavailable", error="agy offline", buckets=[])
    merged = _merge_codex_quotas(base, rl, now_dt)
    assert merged.status == "ok"
    assert len(merged.buckets) == 1
    assert isinstance(merged.buckets[0], QuotaBucket)


def test_uber_agent_ndjson_dispatch_helpers(tmp_path: Path) -> None:
    settings = DashboardSettings(
        uber_agent_chat_file=tmp_path / "chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "transcripts",
    )
    mgr = UberAgentManager(settings)
    with mgr._lock:
        assert mgr._apply_ndjson_event_unlocked({"type": "init", "conversation_id": "conv-1"}) == (
            None,
            None,
        )
        assert mgr._state.conversation_id == "conv-1"
        assert mgr._apply_ndjson_event_unlocked({"type": "text_delta", "text_delta": "Hello "}) == (
            None,
            None,
        )
        assert mgr._apply_ndjson_event_unlocked(
            {"type": "step_update", "step_update": {"step_type": "agent_response", "text": "world"}}
        ) == (None, None)
        assert mgr._state.partial_reply == "Hello world"
        assert mgr._apply_ndjson_event_unlocked(
            {"type": "result", "status": "ok", "result": "Done"}
        ) == ("Done", None)
        assert mgr._apply_ndjson_event_unlocked({"type": "error", "message": "boom"}) == (
            None,
            "boom",
        )


def test_uber_agent_stream_reduces_nested_events_into_supplied_state() -> None:
    state = UberAgentState()
    other_state = UberAgentState()

    assert apply_ndjson_event(
        state,
        {
            "event": "step_update",
            "step_update": {"conversationId": " conv-1 ", "step_type": "thinking"},
        },
    ) == (None, None)
    assert state.conversation_id == "conv-1"
    assert state.activity_ticker == "Thinking…"

    assert apply_ndjson_event(
        state, {"type": "content_block_delta", "delta": {"text": "Hello"}}
    ) == (None, None)
    assert state.partial_reply == "Hello"
    assert state.activity_ticker == "Writing response…"

    assert apply_ndjson_event(
        state,
        {"type": "result", "result": {"status": "error", "error": {"message": "Turn failed"}}},
    ) == (None, "Turn failed")
    assert other_state.conversation_id is None
    assert other_state.partial_reply == ""
    assert other_state.activity_ticker is None
