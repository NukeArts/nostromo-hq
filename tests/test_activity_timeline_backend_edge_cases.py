"""Backend edge-case and regression tests for Activity Timeline (TKT-0072)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.timeline import (
    TimelineQueryError,
    clear_timeline_caches,
    collect_timeline,
)
from tests._test_helpers import make_settings


def test_godel_timezone_inverted_query_and_straddling_span_contiguity(tmp_path: Path) -> None:
    """Reject cross-TZ inverted queries & boolean hours; verify clamped straddling contiguity."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings))

    # 10:00+01:00 == 09:00Z > 10:00+02:00 == 08:00Z -> inverted across offsets!
    resp_tz_inv = client.get(
        "/api/timeline",
        params={"start": "2026-12-12T10:00:00+01:00", "end": "2026-12-12T10:00:00+02:00"},
    )
    assert resp_tz_inv.status_code in {400, 422}

    # Empty start string must be rejected, not silently ignored
    resp_empty_start = client.get("/api/timeline", params={"start": ""})
    assert resp_empty_start.status_code in {400, 422}

    # Direct collector rejects bool hours (isinstance(True, int) is True in Python)
    with pytest.raises(TimelineQueryError):
        collect_timeline(settings, hours=True)  # type: ignore[arg-type]

    # Spans straddling window_start and window_end must clamp cleanly with contiguous system_spans
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    records = [
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0201",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": "2026-12-12T09:00:00Z",  # 1h before window_start (10:00Z)
            "finished_at": "2026-12-12T10:30:00Z",
            "outcome": "ok",
        },
        {
            "crew_id": "Crew 2",
            "ticket_key": "TKT-0202",
            "stage": "QA-C1",
            "roles": ["qa"],
            "started_at": "2026-12-12T11:30:00Z",
            "finished_at": "2026-12-12T12:45:00Z",  # 45m past window_end (12:00Z)
            "outcome": "ok",
        },
    ]
    settings.crew_timeline_path.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    assert payload.system_spans[0].start == payload.window_start
    assert payload.system_spans[-1].end == payload.window_end
    for prev, curr in zip(payload.system_spans, payload.system_spans[1:], strict=False):
        assert prev.end == curr.start
    assert payload.summary.active_seconds + payload.summary.idle_seconds == pytest.approx(7200.0)
    assert payload.lanes[0].spans[0].duration_sec == pytest.approx(1800.0)
    assert payload.lanes[1].spans[0].duration_sec == pytest.approx(1800.0)


def test_godel_single_crew_overlapping_spans_never_trigger_busy_full(tmp_path: Path) -> None:
    """Two overlapping spans on Crew 1 alone must still count as active_crews=1 (busy_partial)."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    records = [
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0301",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": "2026-12-12T10:00:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
            "outcome": "ok",
        },
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0302",
            "stage": "QA-C1",
            "roles": ["qa"],
            "started_at": "2026-12-12T10:30:00Z",
            "finished_at": "2026-12-12T11:30:00Z",
            "outcome": "ok",
        },
    ]
    settings.crew_timeline_path.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    assert all(seg.state != "busy_full" for seg in payload.system_spans)
    assert all(seg.active_crews <= 1 for seg in payload.system_spans)
    assert payload.summary.active_seconds == pytest.approx(5400.0)
    assert payload.summary.idle_seconds == pytest.approx(1800.0)


def test_godel_proc_net_dev_no_space_after_colon_partial_rollover_and_unwritable_path(
    tmp_path: Path,
) -> None:
    """Handle colon-adjacent 10GB+ counters, RX-only rollover, and unwritable net_counters_path."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    # Seed with 11:30 snapshot where RX will reset (rollover) while TX monotonically grows
    settings.net_counters_path.write_text(
        json.dumps({"ts": "2026-12-12T11:30:00Z", "rx_bytes": 200000000000, "tx_bytes": 5000})
        + "\n",
        encoding="utf-8",
    )
    # Colon-adjacent large counter (no space between 'eno1:' and RX bytes, real Linux behavior)
    settings.proc_net_dev_path.write_text(
        "Inter-|   Receive | Transmit\n"
        " face |bytes packets errs drop fifo frame compressed multicast"
        "|bytes packets errs drop fifo colls carrier compressed\n"
        "    lo:999999999999 1 0 0 0 0 0 0 999999999999 1 0 0 0 0 0 0\n"
        "  eno1:123456789012 10 0 0 0 0 0 0 8000 10 0 0 0 0 0 0\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    assert payload.summary.net_rx_bytes == 123456789012  # rollover counted cleanly
    assert payload.summary.net_tx_bytes == 3000  # monotonic delta unaffected by RX reset

    # Unwritable net_counters_path (directory instead of file) must not crash collector
    dir_as_file = tmp_path / "net_counters_dir"
    dir_as_file.mkdir()
    payload_unwritable = collect_timeline(
        settings,
        hours=2,
        now=now,
        net_counters_path=dir_as_file,
    )
    assert payload_unwritable.status == "ok"
    assert payload_unwritable.summary.net_rx_bytes == 0
    assert payload_unwritable.summary.net_tx_bytes == 0


def test_godel_transcript_broken_symlink_directory_and_boolean_tokens(tmp_path: Path) -> None:
    """Broken symlink, directory-as-transcript, and bool/negative tokens must never crash."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    # 1. Broken symlink transcript.jsonl
    broken_dir = settings.transcripts_dir / "conv-broken" / ".system_generated" / "logs"
    broken_dir.mkdir(parents=True)
    (broken_dir / "transcript.jsonl").symlink_to(tmp_path / "does-not-exist.jsonl")

    # 2. Directory masquerading as transcript.jsonl
    dir_tr = (
        settings.transcripts_dir / "conv-dir" / ".system_generated" / "logs" / "transcript.jsonl"
    )
    dir_tr.mkdir(parents=True)

    # 3. Valid transcript with boolean & negative token fields
    valid_dir = settings.transcripts_dir / "conv-bool" / ".system_generated" / "logs"
    valid_dir.mkdir(parents=True)
    (valid_dir / "transcript.jsonl").write_text(
        json.dumps(
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-12T11:00:00Z",
                "input_tokens": True,
                "output_tokens": -42,
                "cache_read_tokens": "999",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    assert payload.status == "ok"
    assert payload.summary.total_input_tokens == 0
    assert payload.summary.total_output_tokens == 0
    assert payload.summary.total_cache_read_tokens == 0


def test_godel_planner_response_followed_by_system_message_not_billed_as_cloud(
    tmp_path: Path,
) -> None:
    """Waiting on a background local task (PLANNER_RESPONSE -> SYSTEM_MESSAGE) is NOT Cloud AI."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    tr_dir = settings.transcripts_dir / "conv-bg-task" / ".system_generated" / "logs"
    tr_dir.mkdir(parents=True)
    tr_path = tr_dir / "transcript.jsonl"
    lines = [
        json.dumps(
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-12T11:00:00Z",
                "content": "Tracked Ticket: `TKT-0072` | Crew: `Crew 1`",
            }
        ),
        json.dumps(
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-12T11:00:00Z",
                "input_tokens": 500,
                "output_tokens": 100,
                "tool_calls": [{"name": "run_command"}],
            }
        ),
        json.dumps(
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-12T11:00:05Z",
                "content": (
                    "Created At: 2026-12-12T11:00:05Z\n"
                    "Completed At: 2026-12-12T11:00:15Z\n"
                    "Tool is running as a background task with task id: conv-bg-task/task-2"
                ),
            }
        ),
        # Model emits status text and yields turn while waiting for local background pytest task
        json.dumps(
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-12T11:00:15Z",
                "input_tokens": 600,
                "output_tokens": 50,
            }
        ),
        # 45s later, local pytest finishes and wakes agent via SYSTEM_MESSAGE
        json.dumps(
            {
                "step_index": 4,
                "type": "SYSTEM_MESSAGE",
                "created_at": "2026-12-12T11:01:00Z",
                "content": "Task id 'conv-bg-task/task-2' finished with result: 604 passed",
            }
        ),
    ]
    tr_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    payload = collect_timeline(settings, hours=2, now=now)
    # Only step 1->2 (5s) is Cloud AI; the 45s wait until SYSTEM_MESSAGE must NOT bill as Cloud!
    assert payload.summary.cloud_seconds == pytest.approx(5.0)
    assert payload.summary.local_seconds >= 10.0


def test_godel_c2_multi_crew_natural_order_full_threshold_and_historical_live_clamp(
    tmp_path: Path,
) -> None:
    """GÖDEL C2 Probe 1: 3+ crews natural ordering, busy_full scaling, historical is_live=False."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    # 5 crews (Crew 1, Crew 2, Crew 3, Crew 10, Alpha Crew) to test natural sort & 5/5 threshold
    timeline_records = [
        {
            "crew_id": "Crew 10",
            "ticket_key": "TKT-0110",
            "project": "nostromo-hq",
            "stage": "DEV-C1",
            "role": "dev",
            "outcome": "ok",
            "started_at": "2026-12-12T10:30:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
        },
        {
            "crew_id": "Crew 3",
            "ticket_key": "TKT-0103",
            "project": "nostromo-hq",
            "stage": "QA-C1",
            "role": "qa",
            "outcome": "ok",
            "started_at": "2026-12-12T10:30:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
        },
        {
            "crew_id": "Alpha Crew",
            "ticket_key": "TKT-0199",
            "project": "nostromo-hq",
            "stage": "BOSS-PLAN",
            "role": "boss",
            "outcome": "ok",
            "started_at": "2026-12-12T10:30:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
        },
        {
            "crew_id": "Crew 2",
            "ticket_key": "TKT-0102",
            "project": "nostromo-hq",
            "stage": "DEV-C1",
            "role": "dev",
            "outcome": "ok",
            "started_at": "2026-12-12T10:00:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
        },
    ]
    settings.crew_timeline_path.write_text(
        "\n".join(json.dumps(r) for r in timeline_records) + "\n",
        encoding="utf-8",
    )

    # Crew 1 has a live running stage from 10:00 -> now (12:00)
    settings.crew_state_dir.mkdir(parents=True, exist_ok=True)
    (settings.crew_state_dir / "TKT-0101.json").write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0101",
                "project": "nostromo-hq",
                "status": "running",
                "current_stage": "DEV-C1",
                "stage_timings": [
                    {
                        "stage": "DEV-C1",
                        "started_at": "2026-12-12T10:00:00Z",
                        "finished_at": None,
                        "roles": ["dev"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # 1) Live 2h window [10:00, 12:00]
    live_payload = collect_timeline(settings, hours=2, now=now)
    assert [lane.crew_id for lane in live_payload.lanes] == [
        "Crew 1",
        "Crew 2",
        "Crew 3",
        "Crew 10",
        "Alpha Crew",
    ]
    # [10:00, 10:30]: 2/5 active -> MUST be busy_partial (not busy_full!)
    # [10:30, 11:00]: 5/5 active -> busy_full
    # [11:00, 12:00]: 1/5 active -> busy_partial
    assert [(s.state, s.active_crews, s.duration_sec) for s in live_payload.system_spans] == [
        ("busy_partial", 2, 1800.0),
        ("busy_full", 5, 1800.0),
        ("busy_partial", 1, 3600.0),
    ]
    # Contiguity & conservation invariant
    for prev, curr in zip(live_payload.system_spans, live_payload.system_spans[1:], strict=False):
        assert prev.end == curr.start
    assert live_payload.summary.active_seconds + live_payload.summary.idle_seconds == 7200.0
    crew1_live = live_payload.lanes[0].spans[0]
    assert crew1_live.is_live is True

    # 2) Historical sub-window [10:00, 11:15] slicing through the live Crew 1 stage
    hist_payload = collect_timeline(
        settings,
        start="2026-12-12T10:00:00Z",
        end="2026-12-12T11:15:00Z",
        now=now,
    )
    crew1_hist = hist_payload.lanes[0].spans[0]
    assert crew1_hist.duration_sec == 4500.0
    assert crew1_hist.is_live is False, "Historical clamped span must not report is_live=True"
    assert hist_payload.summary.active_seconds + hist_payload.summary.idle_seconds == 4500.0


def test_godel_c2_simultaneous_runs_backfill_and_out_of_order_future_net_snapshots(
    tmp_path: Path,
) -> None:
    """GÖDEL C2 Probe 2: Simultaneous runs.jsonl backfill + out-of-order/future net snapshots."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    # Two simultaneous finishes for Crew 1 at the exact same second + one later finish
    runs_lines = [
        json.dumps(
            {
                "ts": "2026-12-12T11:00:00Z",
                "project": "nostromo-hq",
                "ticket": "TKT-0072",
                "crew": "Crew 1",
                "role": "qa",
                "status": "pass",
                "notes": "QA pass",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T11:00:00Z",
                "project": "nostromo-hq",
                "ticket": "TKT-0072",
                "crew": "Crew 1",
                "role": "ui-grader",
                "status": "pass",
                "notes": "UI pass",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T11:00:30Z",
                "project": "nostromo-hq",
                "ticket": "TKT-0072",
                "crew": "Crew 1",
                "role": "boss",
                "status": "ok",
                "notes": "Shipped",
            }
        ),
    ]
    settings.runs_jsonl_path = tmp_path / "runs.jsonl"
    settings.runs_jsonl_path.write_text("\n".join(runs_lines) + "\n", encoding="utf-8")

    # Out-of-order, malformed/boolean, and future-dated (NTP clock jump) net counter snapshots
    net_lines = [
        json.dumps({"ts": "2026-12-12T11:30:00Z", "rx_bytes": 5000, "tx_bytes": 2500}),
        "not-valid-json",
        json.dumps({"ts": "2026-12-12T11:15:00Z", "rx_bytes": True, "tx_bytes": 100}),
        json.dumps({"ts": "2026-12-12T11:15:00Z", "rx_bytes": -50, "tx_bytes": 100}),
        json.dumps({"ts": "2026-12-12T11:00:00Z", "rx_bytes": 2000, "tx_bytes": 1000}),
        # Future snapshot (NTP clock stepped backwards relative to `now`)
        json.dumps({"ts": "2026-12-12T12:10:00Z", "rx_bytes": 9000, "tx_bytes": 4000}),
    ]
    settings.net_counters_path.write_text("\n".join(net_lines) + "\n", encoding="utf-8")
    settings.proc_net_dev_path.write_text(
        "Inter-|   Receive                                                |  Transmit\n"
        " face |bytes    packets errs drop fifo frame compressed multicast|"
        "bytes    packets errs drop fifo colls carrier compressed\n"
        "    lo: 999999 10 0 0 0 0 0 0 999999 10 0 0 0 0 0 0\n"
        "  eth0: 6000 10 0 0 0 0 0 0 3000 10 0 0 0 0 0 0\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    crew1_spans = payload.lanes[0].spans
    assert len(crew1_spans) == 3
    assert all(sp.duration_sec > 0 for sp in crew1_spans)
    # Sweep-line MUST merge overlapping Crew 1 backfill spans -> active_crews never > 1
    assert all(s.active_crews <= 1 for s in payload.system_spans)
    assert all(s.state != "busy_full" for s in payload.system_spans)
    # Net counters: sorted in-window [11:00 (2000/1000), 11:30 (5000/2500)] -> 3000 RX, 1500 TX
    # Future 12:10 snapshot excluded from [10:00, 12:00], malformed/bool/negative skipped
    assert payload.summary.net_rx_bytes == 3000
    assert payload.summary.net_tx_bytes == 1500


def test_godel_generic_tool_step_followed_by_system_message_not_billed_as_local(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Unclosed GENERIC tool step before SYSTEM_MESSAGE must not bill idle wait."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    transcript_dir = settings.transcripts_dir / "conv-generic-sysmsg" / ".system_generated" / "logs"
    transcript_dir.mkdir(parents=True, exist_ok=True)
    steps = [
        {
            "step_index": 0,
            "type": "USER_INPUT",
            "created_at": "2026-12-12T10:00:00Z",
            "content": "Work on TKT-0072 on Crew 1",
        },
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-12T10:00:00Z",
            "completed_at": "2026-12-12T10:00:20Z",
            "input_tokens": 500,
            "output_tokens": 100,
        },
        {
            "step_index": 2,
            "type": "GENERIC",
            "created_at": "2026-12-12T10:00:20Z",
            "content": "Tool call without Completed At header",
        },
        {
            "step_index": 3,
            "type": "SYSTEM_MESSAGE",
            "created_at": "2026-12-12T10:30:20Z",
            "content": "External notification after 30m idle gap",
        },
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-12T10:30:25Z",
            "completed_at": "2026-12-12T10:30:45Z",
            "input_tokens": 600,
            "output_tokens": 120,
        },
    ]
    (transcript_dir / "transcript.jsonl").write_text(
        "\n".join(json.dumps(s) for s in steps) + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=3, now=now)
    assert payload.summary.cloud_seconds == 40.0
    assert payload.summary.local_seconds == 0.0
    assert payload.summary.cloud_pct == 100.0
    assert payload.summary.local_pct == 0.0


def test_godel_transcript_step_zero_system_bootstrap_still_correlates_user_input_ticket(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: step_index=0 SYSTEM_MESSAGE must not prevent USER_INPUT ticket correlation."""
    clear_timeline_caches()
    settings = make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    settings.crew_timeline_path.write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "stage": "DEV",
                "role": "dev",
                "outcome": "ok",
                "started_at": "2026-12-12T11:00:00Z",
                "finished_at": "2026-12-12T11:10:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    transcript_dir = settings.transcripts_dir / "conv-sys-boot" / ".system_generated" / "logs"
    transcript_dir.mkdir(parents=True, exist_ok=True)
    steps = [
        {
            "step_index": 0,
            "type": "SYSTEM_MESSAGE",
            "created_at": "2026-12-12T11:00:00Z",
            "content": "Session initialized",
        },
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "created_at": "2026-12-12T11:00:01Z",
            "content": "Tracked Ticket: TKT-0072 | Crew: Crew 1",
        },
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-12T11:00:05Z",
            "completed_at": "2026-12-12T11:00:35Z",
            "input_tokens": 1000,
            "output_tokens": 200,
        },
        {
            "step_index": 3,
            "type": "GENERIC",
            "created_at": "2026-12-12T11:00:35Z",
            "completed_at": "2026-12-12T11:00:50Z",
            "content": "uv run pytest",
        },
    ]
    (transcript_dir / "transcript.jsonl").write_text(
        "\n".join(json.dumps(s) for s in steps) + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    crew1_spans = [sp for lane in payload.lanes if lane.crew_id == "Crew 1" for sp in lane.spans]
    assert len(crew1_spans) == 1
    assert crew1_spans[0].cloud_seconds == 30.0
    assert crew1_spans[0].local_seconds == 15.0
