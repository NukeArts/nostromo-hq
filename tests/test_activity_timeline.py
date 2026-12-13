"""Deterministic tests for TKT-0072: Compact ManicTime-Style Crew & System Idle Timeline."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.timeline import (
    TimelineQueryError,
    clear_timeline_caches,
    collect_timeline,
)
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
INDEX_HTML_PATH = materialized_index_html_path()
STYLES_CSS_PATH = materialized_styles_css_path()
APP_JS_PATH = materialized_app_js_path()


def _make_settings(tmp_path: Path) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        telemetry_file=tmp_path / "runs.jsonl",
        runs_jsonl_path=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        crew_timeline_path=tmp_path / "crew-timeline.jsonl",
        transcripts_dir=tmp_path / "brain",
        proc_net_dev_path=tmp_path / "proc_net_dev",
        net_counters_path=tmp_path / "net-counters.jsonl",
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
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
    assert len(cleaned) == 6
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(hex_fg: str, hex_bg: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(hex_fg))
    l2 = _relative_luminance(_hex_to_rgb(hex_bg))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_timeline_empty_and_missing_files_defaults(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    payload = collect_timeline(settings, hours=24, now=now)
    assert payload.status == "ok"
    assert [lane.crew_id for lane in payload.lanes] == ["Crew 1", "Crew 2"]
    assert all(len(lane.spans) == 0 for lane in payload.lanes)
    assert len(payload.system_spans) == 1
    assert payload.system_spans[0].state == "idle"
    assert payload.system_spans[0].active_crews == 0
    assert payload.system_spans[0].duration_sec == pytest.approx(86400.0)
    assert payload.summary.active_seconds == 0.0
    assert payload.summary.idle_seconds == pytest.approx(86400.0)
    assert payload.summary.utilization_pct == 0.0
    assert payload.summary.idle_gaps_count == 1
    assert payload.summary.cloud_seconds == 0.0
    assert payload.summary.local_seconds == 0.0
    assert payload.summary.net_rx_bytes == 0
    assert payload.summary.net_tx_bytes == 0


def test_timeline_api_query_validation_rejects_invalid_and_inverted_ranges(tmp_path: Path) -> None:
    clear_timeline_caches()
    client = TestClient(create_app(_make_settings(tmp_path)))

    assert client.get("/api/timeline").status_code == 200
    assert client.get("/api/timeline?hours=0").status_code == 422
    assert client.get("/api/timeline?hours=-2").status_code == 422
    assert client.get("/api/timeline?hours=169").status_code == 422
    assert client.get("/api/timeline?hours=999").status_code == 422

    # Inverted and equal start/end timestamps
    resp_inv = client.get(
        "/api/timeline",
        params={"start": "2026-12-12T14:00:00Z", "end": "2026-12-12T12:00:00Z"},
    )
    assert resp_inv.status_code in {400, 422}

    resp_eq = client.get(
        "/api/timeline",
        params={"start": "2026-12-12T12:00:00Z", "end": "2026-12-12T12:00:00Z"},
    )
    assert resp_eq.status_code in {400, 422}

    resp_bad_iso = client.get("/api/timeline", params={"start": "not-a-date"})
    assert resp_bad_iso.status_code in {400, 422}

    # Mixed timezone offsets (+01:00 vs Z) valid range
    resp_ok = client.get(
        "/api/timeline",
        params={"start": "2026-12-12T11:00:00+01:00", "end": "2026-12-12T12:00:00Z"},
    )
    assert resp_ok.status_code == 200
    body = resp_ok.json()
    assert body["summary"]["idle_seconds"] == pytest.approx(7200.0)


def test_timeline_direct_collector_rejects_invalid_hours(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    with pytest.raises(TimelineQueryError):
        collect_timeline(settings, hours=0)
    with pytest.raises(TimelineQueryError):
        collect_timeline(settings, hours=200)


def test_timeline_multi_source_merge_dedup_race_legacy_and_runs_backfill(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
    tz_plus1 = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 12, 13, 0, 0, tzinfo=tz_plus1)  # 12:00:00Z

    # 1. crew-timeline.jsonl with mixed timezone offsets, malformed lines, and a closed DEV-C1
    #    that races with a still-open crew-state entry at the same started_at, PLUS a later rerun.
    timeline_lines = [
        "{bad json line",
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": "2026-12-12T11:00:00+01:00",  # 10:00Z
                "finished_at": "2026-12-12T11:20:00+01:00",  # 10:20Z
                "outcome": "ok",
            }
        ),
        # Exact duplicate append in crew-timeline.jsonl (must dedup to 1)
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": "2026-12-12T10:00:01Z",  # within 1s across TZ
                "finished_at": "2026-12-12T10:20:00Z",
                "outcome": "ok",
            }
        ),
        # Legitimate second rerun of DEV-C1 later -> must be preserved!
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": "2026-12-12T10:40:00Z",
                "finished_at": "2026-12-12T10:50:00Z",
                "outcome": "failed",
            }
        ),
    ]
    settings.crew_timeline_path.write_text("\n".join(timeline_lines) + "\n", encoding="utf-8")

    # 2. crew-state/*.json:
    #    - TKT-0072: stale race entry for DEV-C1 at 10:00Z + live QA-C1 at 11:45Z
    #    - TKT-0014: legacy file without stage_timings on Crew 2
    #    - broken.json: malformed JSON
    settings.crew_state_dir.mkdir(parents=True)
    (settings.crew_state_dir / "broken.json").write_text("{broken", encoding="utf-8")
    (settings.crew_state_dir / "TKT-0072.json").write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "status": "running",
                "current_stage": "QA-C1",
                "active_roles": ["qa"],
                "started_at": "2026-12-12T10:00:00Z",
                "stage_started_at": "2026-12-12T11:45:00Z",
                "stage_timings": [
                    {
                        "stage": "DEV-C1",
                        "started_at": "2026-12-12T10:00:00Z",
                        "finished_at": None,  # stale race! superseded by crew-timeline.jsonl
                    },
                    {
                        "stage": "QA-C1",
                        "started_at": "2026-12-12T11:45:00Z",
                        "finished_at": None,  # live open stage -> extends to now (12:00Z)
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "TKT-0014.json").write_text(
        json.dumps(
            {
                "crew_id": "Crew 2",
                "ticket_key": "TKT-0014",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "started_at": "2026-12-12T10:10:00Z",
                "finished_at": "2026-12-12T10:30:00Z",
            }
        ),
        encoding="utf-8",
    )

    # 3. runs.jsonl fallback: one older uncovered run on Crew 3, plus one already-covered run
    runs_lines = [
        "corrupt line",
        json.dumps(
            {
                "ts": "2026-12-12T09:30:00Z",
                "project": "legacy-app",
                "role": "boss",
                "crew": "Crew 3",
                "status": "ok",
                "notes": "TKT-0009 planned legacy ticket",
            }
        ),
        json.dumps(
            {
                "ts": "2026-12-12T10:20:00Z",
                "project": "nostromo-hq",
                "role": "dev",
                "crew": "Crew 1",
                "status": "ok",
                "notes": "TKT-0072 already covered by crew-timeline",
            }
        ),
    ]
    settings.telemetry_file.write_text("\n".join(runs_lines) + "\n", encoding="utf-8")

    payload = collect_timeline(settings, hours=4, now=now)
    lane_map = {lane.crew_id: lane.spans for lane in payload.lanes}

    assert [lane.crew_id for lane in payload.lanes] == ["Crew 1", "Crew 2", "Crew 3"]

    # Crew 1: 3 spans (DEV-C1 #1 closed, DEV-C1 #2 failed rerun, QA-C1 live) — NO race duplicate!
    crew1 = lane_map["Crew 1"]
    assert len(crew1) == 3
    assert [s.stage for s in crew1] == ["DEV-C1", "DEV-C1", "QA-C1"]
    assert crew1[0].is_live is False
    assert crew1[0].duration_sec == pytest.approx(1200.0)
    assert crew1[1].outcome == "failed"
    assert crew1[1].duration_sec == pytest.approx(600.0)
    assert crew1[2].is_live is True
    assert crew1[2].role == "qa"
    assert crew1[2].duration_sec == pytest.approx(900.0)

    # Crew 2: legacy run preserved
    crew2 = lane_map["Crew 2"]
    assert len(crew2) == 1
    assert crew2[0].ticket_key == "TKT-0014"
    assert crew2[0].duration_sec == pytest.approx(1200.0)

    # Crew 3: runs.jsonl backfill created
    crew3 = lane_map["Crew 3"]
    assert len(crew3) == 1
    assert crew3[0].ticket_key == "TKT-0009"
    assert crew3[0].role == "boss"


def test_timeline_sweep_line_busy_full_partial_idle_and_gaps(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    # 2-hour window: 10:00 -> 12:00 (7200s)
    # Crew 1: 10:15 -> 10:45 (1800s), 11:30 -> 11:45 (900s)
    # Crew 2: 10:30 -> 11:00 (1800s)
    # Expected system_spans:
    #   10:00-10:15 idle (900s)
    #   10:15-10:30 busy_partial 1 (900s)
    #   10:30-10:45 busy_full 2 (900s)
    #   10:45-11:00 busy_partial 1 (900s)
    #   11:00-11:30 idle (1800s)
    #   11:30-11:45 busy_partial 1 (900s)
    #   11:45-12:00 idle (900s)
    # Active = 3600s, Idle = 3600s, Utilization = 50.0%, idle_gaps_count = 3
    records = [
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0100",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": "2026-12-12T10:15:00Z",
            "finished_at": "2026-12-12T10:45:00Z",
            "outcome": "ok",
        },
        {
            "crew_id": "Crew 2",
            "ticket_key": "TKT-0101",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": "2026-12-12T10:30:00Z",
            "finished_at": "2026-12-12T11:00:00Z",
            "outcome": "ok",
        },
        {
            "crew_id": "Crew 1",
            "ticket_key": "TKT-0100",
            "stage": "QA-C1",
            "roles": ["qa"],
            "started_at": "2026-12-12T11:30:00Z",
            "finished_at": "2026-12-12T11:45:00Z",
            "outcome": "ok",
        },
    ]
    settings.crew_timeline_path.write_text(
        "\n".join(json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )

    payload = collect_timeline(settings, hours=2, now=now)
    states = [(s.state, s.active_crews, s.duration_sec) for s in payload.system_spans]
    assert states == [
        ("idle", 0, 900.0),
        ("busy_partial", 1, 900.0),
        ("busy_full", 2, 900.0),
        ("busy_partial", 1, 900.0),
        ("idle", 0, 1800.0),
        ("busy_partial", 1, 900.0),
        ("idle", 0, 900.0),
    ]
    assert payload.summary.active_seconds == pytest.approx(3600.0)
    assert payload.summary.idle_seconds == pytest.approx(3600.0)
    assert payload.summary.utilization_pct == pytest.approx(50.0)
    assert payload.summary.idle_gaps_count == 3


def test_timeline_cloud_local_split_parallel_tools_and_mtime_cache_invalidation(
    tmp_path: Path,
) -> None:
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    settings.crew_timeline_path.write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0072",
                "project": "nostromo-hq",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": "2026-12-12T11:00:00Z",
                "finished_at": "2026-12-12T11:10:00Z",
                "outcome": "ok",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    tr_dir = settings.transcripts_dir / "conv-1" / ".system_generated" / "logs"
    tr_dir.mkdir(parents=True)
    tr_path = tr_dir / "transcript.jsonl"

    # Cloud: 11:00:00 -> 11:00:30 (30s)
    # Parallel tools (steps 2 & 3 overlap): 11:00:30 -> 11:00:40 (must count 10s, NOT 20s)
    # Step 4 ends at USER_INPUT pause (49 min pause must NOT be billed as Cloud)
    lines_v1 = [
        "{malformed transcript line",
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
                "input_tokens": 1000,
                "cache_read_tokens": 5000,
                "output_tokens": 200,
            }
        ),
        json.dumps(
            {
                "step_index": 2,
                "type": "GENERIC",
                "created_at": "2026-12-12T11:00:30Z",
                "content": (
                    "Created At: 2026-12-12T11:00:30Z\nCompleted At: 2026-12-12T11:00:40Z\nres1"
                ),
            }
        ),
        json.dumps(
            {
                "step_index": 3,
                "type": "GENERIC",
                "created_at": "2026-12-12T11:00:30Z",
                "content": (
                    "Created At: 2026-12-12T11:00:30Z\nCompleted At: 2026-12-12T11:00:40Z\nres2"
                ),
            }
        ),
        json.dumps(
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-12T11:00:40Z",
                "input_tokens": 500,
                "cache_read_tokens": 2000,
                "output_tokens": 100,
            }
        ),
        json.dumps(
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "created_at": "2026-12-12T11:50:00Z",  # 49 min human pause must NOT bill as Cloud!
                "content": "Followup",
            }
        ),
    ]
    tr_path.write_text("\n".join(lines_v1) + "\n", encoding="utf-8")

    payload1 = collect_timeline(settings, hours=2, now=now)
    # Cloud = 30s (step 1 -> step 2), Local = 10s (parallel steps 2 & 3 unioned!)
    assert payload1.summary.cloud_seconds == pytest.approx(30.0)
    assert payload1.summary.local_seconds == pytest.approx(10.0)
    assert payload1.summary.cloud_pct == pytest.approx(75.0)
    assert payload1.summary.local_pct == pytest.approx(25.0)
    assert payload1.summary.total_input_tokens == 1500
    assert payload1.summary.total_output_tokens == 300
    assert payload1.summary.total_cache_read_tokens == 7000

    crew1_span = payload1.lanes[0].spans[0]
    assert crew1_span.cloud_seconds == pytest.approx(30.0)
    assert crew1_span.local_seconds == pytest.approx(10.0)

    # Now mutate transcript.jsonl with a new tool step (changing size & mtime_ns)
    lines_v2 = list(lines_v1[:-1]) + [
        json.dumps(
            {
                "step_index": 5,
                "type": "GENERIC",
                "created_at": "2026-12-12T11:01:00Z",
                "content": (
                    "Created At: 2026-12-12T11:01:00Z\nCompleted At: 2026-12-12T11:01:20Z\nok"
                ),
            }
        )
    ]
    tr_path.write_text("\n".join(lines_v2) + "\n", encoding="utf-8")
    st = tr_path.stat()
    os.utime(tr_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

    payload2 = collect_timeline(settings, hours=2, now=now)
    # Cloud is now 30 + 20 = 50s; Local is now 10 + 20 = 30s
    assert payload2.summary.cloud_seconds == pytest.approx(50.0)
    assert payload2.summary.local_seconds == pytest.approx(30.0)
    assert payload2.lanes[0].spans[0].cloud_seconds == pytest.approx(50.0)
    assert payload2.lanes[0].spans[0].local_seconds == pytest.approx(30.0)


def test_timeline_proc_net_dev_reboot_rollover_rate_limit_and_prune(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)

    # Seed net-counters.jsonl with:
    # - 10-day-old record (must be pruned beyond 8 days)
    # - malformed JSONL line (must be ignored)
    # - 11:00 rx=1000 tx=500
    # - 11:20 rx=1600 tx=800  (+600 rx, +300 tx)
    # - 11:40 rx=250  tx=100  (REBOOT reset! +250 rx, +100 tx)
    seed_lines = [
        "{not json",
        json.dumps({"ts": "2026-12-01T10:00:00Z", "rx_bytes": 99999, "tx_bytes": 99999}),
        json.dumps({"ts": "2026-12-12T11:00:00Z", "rx_bytes": 1000, "tx_bytes": 500}),
        json.dumps({"ts": "2026-12-12T11:20:00Z", "rx_bytes": 1600, "tx_bytes": 800}),
        json.dumps({"ts": "2026-12-12T11:40:00Z", "rx_bytes": 250, "tx_bytes": 100}),
    ]
    settings.net_counters_path.write_text("\n".join(seed_lines) + "\n", encoding="utf-8")

    # /proc/net/dev at 12:00: exclude lo; sum eno1 + wlan0 -> rx=400, tx=200 (+150, +100)
    proc_net_dev_text = (
        "Inter-|   Receive | Transmit\n"
        " face |bytes packets errs drop fifo frame compressed multicast"
        "|bytes packets errs drop fifo colls carrier compressed\n"
        "    lo: 99999999 100 0 0 0 0 0 0 99999999 100 0 0 0 0 0 0\n"
        "  eno1: 300 10 0 0 0 0 0 0 150 10 0 0 0 0 0 0\n"
        " wlan0: 100 5 0 0 0 0 0 0 50 5 0 0 0 0 0 0\n"
    )
    settings.proc_net_dev_path.write_text(proc_net_dev_text, encoding="utf-8")

    payload = collect_timeline(settings, hours=2, now=now)
    # Expected RX = 600 + 250 + 150 = 1000, TX = 300 + 100 + 100 = 500
    assert payload.summary.net_rx_bytes == 1000
    assert payload.summary.net_tx_bytes == 500

    # Verify old 10-day record was pruned and new snapshot persisted
    persisted = [
        json.loads(line)
        for line in settings.net_counters_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(persisted) == 4
    assert all(rec["ts"] >= "2026-12-12" for rec in persisted)

    # Rate limit: 10s later (< 30s) must NOT append another disk line, but still computes live delta
    settings.proc_net_dev_path.write_text(
        proc_net_dev_text.replace("  eno1: 300 ", "  eno1: 350 "),
        encoding="utf-8",
    )
    payload_10s = collect_timeline(settings, hours=2, now=now + timedelta(seconds=10))
    assert payload_10s.summary.net_rx_bytes == 1050
    persisted_after_10s = [
        line
        for line in settings.net_counters_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(persisted_after_10s) == 4


def test_timeline_html_structure_zero_native_titles_and_wcag_aa_tokens() -> None:
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")

    # Activity Timeline sits directly beneath Active Crews and above Host & Cgroup Metrics
    idx_crews = html.index('id="overview-active-crews"')
    idx_timeline = html.index('id="overview-activity-timeline"')
    idx_metrics = html.index('id="panel-metrics-title"')
    assert idx_crews < idx_timeline < idx_metrics

    # Parse HTML to confirm zero native title="..." attributes inside the timeline panel
    timeline_slice = html[idx_timeline:idx_metrics]

    class _TitleChecker(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.native_titles: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            for k, _ in attrs:
                if k.lower() == "title":
                    self.native_titles.append(tag)

    checker = _TitleChecker()
    checker.feed(timeline_slice)
    assert checker.native_titles == []

    # Verify dual-theme CSS variables in :root and [data-theme="light"]
    assert '[data-theme="light"]' in css
    assert "overscroll-behavior-x: contain;" in css
    for token in (
        "--tl-track-bg",
        "--tl-grid-line",
        "--tl-idle-bg",
        "--tl-now-line",
        "--tl-bar-ink",
        "--tl-role-boss",
        "--tl-role-design",
        "--tl-role-dev",
        "--tl-role-qa",
        "--tl-role-grader",
        "--tl-role-failed",
        "--tl-sys-full",
        "--tl-sys-partial",
    ):
        assert token in css

    # Verify WCAG AA >= 4.5:1 contrast for every role & system bar fill against #ffffff bar ink
    role_colors = {
        "boss": "#7c3aed",
        "design": "#0e7490",
        "dev": "#2563eb",
        "qa": "#b45309",
        "grader": "#15803d",
        "failed": "#dc2626",
        "sys_full": "#15803d",
        "sys_partial": "#2563eb",
    }
    for name, fill in role_colors.items():
        ratio = _contrast_ratio("#ffffff", fill)
        assert ratio >= 4.5, f"Role {name} ({fill}) failed WCAG AA vs #ffffff: {ratio:.2f}"


def test_timeline_frontend_zoom_pan_poll_scroll_preservation_tooltips_xss_and_boss_jump() -> None:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    # Static check: zero innerHTML in the Activity Timeline section
    tl_section = app_js[app_js.index("Compact ManicTime-Style Overview Activity Timeline") :]
    assert "innerHTML" not in tl_section
    assert re.search(r'setAttribute\(\s*["\']title["\']', tl_section) is None

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let innerHtmlWrites = 0;

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    clientWidth: 1200,
    clientHeight: 100,
    get scrollWidth() {
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() { return this._scrollLeft; },
    set scrollLeft(v) { this._scrollLeft = Math.max(0, Number(v) || 0); },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) { this._scrollTop = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      this._textContent = String(v == null ? "" : v);
      this.childNodes = [];
    },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlWrites += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) {
      this.childNodes = [];
      items.forEach((item) => this.appendChild(item));
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) {
      const fns = listeners.get(type) || [];
      fns.forEach((fn) => fn(event));
    },
    getBoundingClientRect() {
      return {
        left: 0,
        top: 0,
        right: this.clientWidth,
        bottom: this.clientHeight,
        width: this.clientWidth,
        height: this.clientHeight,
      };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.childNodes || []) {
          if (sel === ".tl-bar" && ch.classList && ch.classList.contains("tl-bar")) {
            out.push(ch);
          }
          if (sel === ".tl-sys-seg" && ch.classList && ch.classList.contains("tl-sys-seg")) {
            out.push(ch);
          }
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    focus() {},
    scrollIntoView() {},
    closest() { return null; },
  };
  return node;
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

// Core minimal elements app.js touches on boot
[
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "tab-status-overview",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev", "tab-status-qa",
  "tab-status-ui-grader", "metrics-source", "metrics-status-badge", "metrics-notice",
  "metrics-body", "workspaces-summary", "workspaces-status-badge", "workspaces-notice",
  "workspaces-body", "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "telemetry-body", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman", "filter-project",
  "filter-role", "filter-crew", "filter-status", "filter-reset-btn", "footer-git-commit",
  "footer-host-uptime",
].forEach((id) => reg("div", id));

// Timeline elements
const overviewTimeline = reg("section", "overview-activity-timeline");
const timelineMetricUtil = reg("span", "timeline-metric-util");
const timelineMetricCompute = reg("span", "timeline-metric-compute");
const timelineMetricNet = reg("span", "timeline-metric-net");
const timelineNotice = reg("div", "timeline-notice");
const timelineViewport = reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
const timelineAxisTrack = reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
const timelineEmptyOverlay = reg("div", "timeline-empty-overlay");
const timelineZoomOut = reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
const timelineSnapNow = reg("button", "timeline-snap-now");
timelineScroller.appendChild(timelineCanvas);

const rangeButtons = [2, 6, 24, 168].map((h) => {
  const b = makeNode("button", `range-${h}`);
  b.setAttribute("data-timeline-hours", String(h));
  if (h === 24) b.classList.add("is-active");
  return b;
});

const tabOverview = reg("button", "tab-overview", { "data-tab": "overview" });
const tabBoss = reg("button", "tab-boss", { "data-tab": "boss" });
const tabButtons = [tabOverview, tabBoss];

const fetchCalls = [];
let timelineFetchCount = 0;

function makeTimelinePayload(shiftSec = 0) {
  const base = Date.parse("2026-12-12T10:00:00Z") + shiftSec * 1000;
  const iso = (offsetSec) => new Date(base + offsetSec * 1000).toISOString();
  return {
    status: "ok",
    window_start: iso(0),
    window_end: iso(7200),
    now: iso(7200),
    summary: {
      active_seconds: 3600,
      idle_seconds: 3600,
      utilization_pct: 50.0,
      idle_gaps_count: 2,
      cloud_seconds: 1800,
      local_seconds: 600,
      cloud_pct: 75.0,
      local_pct: 25.0,
      total_input_tokens: 120000,
      total_output_tokens: 25000,
      net_rx_bytes: 12 * 1024 * 1024,
      net_tx_bytes: 3 * 1024 * 1024,
    },
    system_spans: [
      { state: "idle", active_crews: 0, start: iso(0), end: iso(1800), duration_sec: 1800 },
      {
        state: "busy_partial",
        active_crews: 1,
        start: iso(1800),
        end: iso(3600),
        duration_sec: 1800,
      },
      { state: "busy_full", active_crews: 2, start: iso(3600), end: iso(5400), duration_sec: 1800 },
      { state: "idle", active_crews: 0, start: iso(5400), end: iso(7200), duration_sec: 1800 },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1",
            ticket_key: "TKT-0072",
            project: "<img src=x onerror=alert(1)>",
            stage: "DEV-C1<script>",
            role: "dev",
            outcome: "ok",
            start: iso(1800),
            end: iso(5400),
            duration_sec: 3600,
            is_live: false,
            cloud_seconds: 2400,
            local_seconds: 1200,
          },
        ],
      },
      {
        crew_id: "Crew 2",
        spans: [
          {
            crew_id: "Crew 2",
            ticket_key: "TKT-0054",
            project: "nostromo-hq",
            stage: "QA-C1",
            role: "qa",
            outcome: "failed",
            start: iso(3600),
            end: iso(5400),
            duration_sec: 1800,
            is_live: false,
            cloud_seconds: null,
            local_seconds: null,
          },
        ],
      },
    ],
  };
}

const windowListeners = new Map();
const sandbox = {
  console,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Map,
  Set,
  RegExp,
  Error,
  Promise,
  JSON,
  URLSearchParams,
  encodeURIComponent,
  decodeURIComponent,
  parseInt,
  parseFloat,
  isNaN,
  isFinite,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    fetchCalls.push(url);
    if (String(url).startsWith("/api/timeline")) {
      timelineFetchCount += 1;
      const shift = (timelineFetchCount - 1) * 15;
      return { ok: true, status: 200, json: async () => makeTimelinePayload(shift) };
    }
    if (String(url).startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          generated_at: "2026-12-12T12:00:00Z",
          git_commit: "abc1234",
          metrics: { status: "ok" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: {
            status: "ok",
            source: "http://127.0.0.1:8081",
            total: 1,
            tickets: [
              {
                id: 72,
                ticket_key: "TKT-0072",
                project: "nostromo-hq",
                type: "feature",
                title: "Timeline",
                status: "in_progress",
                created_at: "2026-12-12T10:00:00Z",
                updated_at: "2026-12-12T12:00:00Z",
              },
            ],
          },
          crew: { status: "ok", runs: [] },
          autopilot: {
            enabled: true,
            paused: false,
            timer_active: true,
            sweep_running: false,
            pause_file: "/tmp/p",
          },
          containers: { available: true, containers: [] },
        }),
      };
    }
    if (String(url).startsWith("/api/tickets/")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: 72, ticket_key: "TKT-0072", project: "nostromo-hq", type: "feature",
          title: "Timeline", description: "", status: "in_progress",
          created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T12:00:00Z", context: [],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  document: {
    body: makeNode("body", "body"),
    documentElement: makeNode("html", "html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => {
      if (sel.includes(".timeline-range-btn")) return rangeButtons;
      if (sel.includes(".tab-btn")) return tabButtons;
      return [];
    },
    querySelector: () => null,
    createElement: (tag) => makeNode(tag),
    createDocumentFragment: () => ({
      nodeType: 11,
      childNodes: [],
      appendChild(c) {
        this.childNodes.push(c);
        return c;
      },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollX: 0,
    scrollY: 0,
    location: { hash: "" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {},
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: (fn) => { fn(); return 1; },
    clearTimeout: () => {},
    addEventListener: (t, fn) => {
      if (!windowListeners.has(t)) windowListeners.set(t, []);
      windowListeners.get(t).push(fn);
    },
    getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(appJs, sandbox);

(async () => {
  // Let initial boot promises resolve
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // 1. Verify initial metrics strip and rendered bars
  assert(timelineMetricUtil.textContent.includes("Active 1h"), timelineMetricUtil.textContent);
  assert(timelineMetricUtil.textContent.includes("Idle 1h"), timelineMetricUtil.textContent);
  assert(
    timelineMetricCompute.textContent.includes("Cloud 75% · Local 25%"),
    timelineMetricCompute.textContent
  );
  assert(
    timelineMetricNet.textContent.includes("Net ↓ 12.0 MiB · ↑ 3.0 MiB"),
    timelineMetricNet.textContent
  );

  const bars = timelineLanesBody.querySelectorAll(".tl-bar");
  const sysSegs = timelineLanesBody.querySelectorAll(".tl-sys-seg");
  assert.strictEqual(bars.length, 2);
  assert.strictEqual(sysSegs.length, 4);

  // 2. Verify inline TKT-0072 label, micro-tooltip <= 3 lines, zero native title, zero innerHTML
  const bar1 = bars[0];
  assert.strictEqual(bar1.textContent, "TKT-0072");
  assert.strictEqual(bar1.getAttribute("title"), null);
  assert.strictEqual(bar1.getAttribute("data-tooltip-compact"), "true");
  const tip1 = bar1.getAttribute("data-tooltip") || "";
  assert(tip1.split("\n").length <= 3, `Tooltip > 3 lines: ${tip1}`);
  assert(tip1.includes("Cloud 40m (67%) · Local 20m (33%)"), tip1);

  const idleSeg = sysSegs[0];
  assert.strictEqual(idleSeg.getAttribute("title"), null);
  const idleTip = idleSeg.getAttribute("data-tooltip") || "";
  assert(idleTip.startsWith("System Idle · 30m"), idleTip);

  // 3. Zoom in via + button and Ctrl+Wheel, then pan via drag and scroll into history
  timelineZoomIn.dispatch("click");
  let ctrlWheelPrevented = false;
  timelineScroller.dispatch("wheel", {
    ctrlKey: true,
    deltaY: -100,
    clientX: 400,
    preventDefault: () => { ctrlWheelPrevented = true; },
  });
  assert(ctrlWheelPrevented, "Ctrl+Wheel must preventDefault and zoom");
  timelineZoomIn.dispatch("click");
  const zoomedWidth = parseInt(timelineCanvas.style.width, 10);
  assert(zoomedWidth > 1800, `Expected zoomed width > 1800, got ${zoomedWidth}`);

  // Mouse click-drag pan to the right (moves viewport left into history)
  timelineScroller.scrollLeft = 500;
  timelineScroller.dispatch("mousedown", { button: 0, clientX: 300 });
  (windowListeners.get("mousemove") || []).forEach((fn) => fn({ clientX: 560 }));
  (windowListeners.get("mouseup") || []).forEach((fn) => fn({}));
  assert.strictEqual(timelineScroller.scrollLeft, 240, "Mouse drag should pan scrollLeft");
  assert(
    timelineSnapNow.classList.contains("is-history-mode"),
    "Now button should highlight in history mode"
  );

  // 4. Trigger 15s poll via refreshBtn -> scrollLeft MUST stay 240 and zoom preserved
  byId.get("refresh-btn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(timelineScroller.scrollLeft, 240, "Polling jumped scrollLeft!");
  assert.strictEqual(parseInt(timelineCanvas.style.width, 10), zoomedWidth, "Polling reset zoom!");
  assert(timelineSnapNow.classList.contains("is-history-mode"), "Polling snapped back to live!");

  // 5. Click Now button -> snaps to live edge and clears history mode
  timelineSnapNow.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(
    !timelineSnapNow.classList.contains("is-history-mode"),
    "Now snap should clear history highlight"
  );
  assert(timelineScroller.scrollLeft > 240, "Now snap should jump to right live edge");

  // 6. Range preset switch (6h)
  rangeButtons[1].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(fetchCalls.some((u) => u === "/api/timeline?hours=6"), JSON.stringify(fetchCalls));
  assert(rangeButtons[1].classList.contains("is-active"));
  assert(!rangeButtons[2].classList.contains("is-active"));

  // 7. Click crew bar -> jumps to Boss tab for TKT-0072
  const freshBars = timelineLanesBody.querySelectorAll(".tl-bar");
  freshBars[0].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(tabBoss.classList.contains("is-active"), "Clicking ticket bar should switch to Boss tab");

  // 8. Zero innerHTML writes across entire timeline flow
  assert.strictEqual(innerHtmlWrites, 0, "Zero innerHTML writes allowed");

  console.log(
    JSON.stringify({ ok: true, bars: freshBars.length, timelineFetches: timelineFetchCount })
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node test failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["ok"] is True
    assert result["bars"] == 2
    assert result["timelineFetches"] >= 3


# =============================================================================
# QA GÖDEL Check — Adversarial Boundary & Soundness Regression Tests (Cycle 1)
# =============================================================================


def test_godel_timezone_inverted_query_and_straddling_span_contiguity(tmp_path: Path) -> None:
    """Reject cross-TZ inverted queries & boolean hours; verify clamped straddling contiguity."""
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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


def test_godel_frontend_hidden_tab_poll_preserves_scroll_width_and_pct_sum() -> None:
    """Hidden Overview tab poll must not wipe history scrollLeft; Cloud+Local header sums to 100."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    hidden: false,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    _clientWidth: 1200,
    clientHeight: 100,
    get clientWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      return this._clientWidth;
    },
    get scrollWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() {
      // Real browsers report scrollLeft === 0 when an ancestor is display: none
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      return this._scrollLeft;
    },
    set scrollLeft(v) {
      if (this.id === "timeline-scroller" && overviewHidden) {
        this._scrollLeft = 0;
        return;
      }
      this._scrollLeft = Math.max(0, Number(v) || 0);
    },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) { this._scrollTop = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.childNodes = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => {
        cs.forEach((c) => classes.add(c));
        if (id === "panel-tab-overview" && classes.has("hidden")) overviewHidden = true;
      },
      remove: (...cs) => {
        cs.forEach((c) => classes.delete(c));
        if (id === "panel-tab-overview" && !classes.has("hidden")) overviewHidden = false;
      },
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c); else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
        if (id === "panel-tab-overview") overviewHidden = classes.has("hidden");
        return classes.has(c);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) { this.childNodes = []; items.forEach((i) => this.appendChild(i)); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) { (listeners.get(type) || []).forEach((fn) => fn(event)); },
    getBoundingClientRect() {
      return {
        left: 0, top: 0, right: this.clientWidth, bottom: this.clientHeight,
        width: this.clientWidth, height: this.clientHeight,
      };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.childNodes || []) {
          if (sel === ".tl-bar" && ch.classList && ch.classList.contains("tl-bar")) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    focus() {},
    scrollIntoView() {},
    closest() { return null; },
  };
  return node;
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

[
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "tab-status-overview",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev", "tab-status-qa",
  "tab-status-ui-grader", "metrics-source", "metrics-status-badge", "metrics-notice",
  "metrics-body", "workspaces-summary", "workspaces-status-badge", "workspaces-notice",
  "workspaces-body", "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "telemetry-body", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman", "filter-project",
  "filter-role", "filter-crew", "filter-status", "filter-reset-btn", "footer-git-commit",
  "footer-host-uptime",
].forEach((id) => reg("div", id));

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
const timelineMetricCompute = reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
const timelineSnapNow = reg("button", "timeline-snap-now");
timelineScroller.appendChild(timelineCanvas);

const rangeButtons = [2, 6, 24, 168].map((h) => {
  const b = makeNode("button", `range-${h}`);
  b.setAttribute("data-timeline-hours", String(h));
  if (h === 24) b.classList.add("is-active");
  return b;
});
const tabOverview = reg("button", "tab-overview", { "data-tab": "overview" });
const tabBoss = reg("button", "tab-boss", { "data-tab": "boss" });
const tabButtons = [tabOverview, tabBoss];

function makePayload() {
  return {
    status: "ok",
    window_start: "2026-12-12T10:00:00Z",
    window_end: "2026-12-12T12:00:00Z",
    now: "2026-12-12T12:00:00Z",
    summary: {
      active_seconds: 3600,
      idle_seconds: 3600,
      utilization_pct: 50.0,
      idle_gaps_count: 1,
      cloud_seconds: 505,
      local_seconds: 495,
      cloud_pct: 50.5,
      local_pct: 49.5,
      total_input_tokens: 1000,
      total_output_tokens: 200,
      net_rx_bytes: 1024,
      net_tx_bytes: 512,
    },
    system_spans: [
      {
        state: "busy_partial", active_crews: 1,
        start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
      },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
            stage: "DEV-C1", role: "dev", outcome: "ok",
            start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z",
            duration_sec: 3600, is_live: false, cloud_seconds: 505, local_seconds: 495,
          },
        ],
      },
      { crew_id: "Crew 2", spans: [] },
    ],
  };
}

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    if (String(url).startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => makePayload() };
    }
    if (String(url).startsWith("/api/dashboard")) {
      return {
        ok: true, status: 200,
        json: async () => ({
          generated_at: "2026-12-12T12:00:00Z", git_commit: "abc1234",
          metrics: { status: "ok" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: { status: "ok", source: "http://127.0.0.1:8081", total: 0, tickets: [] },
          crew: { status: "ok", runs: [] },
          autopilot: {
            enabled: true, paused: false, timer_active: true,
            sweep_running: false, pause_file: "/tmp/p",
          },
          containers: { available: true, containers: [] },
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  document: {
    body: makeNode("body", "body"),
    documentElement: makeNode("html", "html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => {
      if (sel.includes(".timeline-range-btn")) return rangeButtons;
      if (sel.includes(".tab-btn")) return tabButtons;
      return [];
    },
    querySelector: () => null,
    createElement: (tag) => makeNode(tag),
    createDocumentFragment: () => ({
      nodeType: 11, childNodes: [],
      appendChild(c) { this.childNodes.push(c); return c; },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 1440, innerHeight: 900, scrollX: 0, scrollY: 0,
    location: { hash: "" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
    addEventListener: () => {}, getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const defects = [];

  // Defect 3 check: Cloud 50.5% / Local 49.5% must sum to 100%, never 51% + 50% = 101%
  const match = timelineMetricCompute.textContent.match(/Cloud\s+(\d+)%\s+·\s+Local\s+(\d+)%/);
  if (!match) {
    defects.push(`Unexpected compute strip: ${timelineMetricCompute.textContent}`);
  } else if (Number(match[1]) + Number(match[2]) !== 100) {
    defects.push(
      `Cloud + Local must sum to 100%, got ${timelineMetricCompute.textContent}`
    );
  }

  // Defect 1 check: Zoom in, scroll into history, jump to Boss tab (Overview hidden),
  // run 15s poll while hidden, then switch back to Overview -> scrollLeft MUST stay 240!
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 240;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 240);
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  // Click bar -> switches to Boss tab -> hides Overview (clientWidth & scrollLeft become 0)
  const bars = timelineLanesBody.querySelectorAll(".tl-bar");
  bars[0].dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden, "Overview panel should be hidden after jumping to Boss");

  // 15s background poll fires while user is reading Boss tab
  byId.get("refresh-btn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Switch back to Overview tab -> history scrollLeft MUST be restored to 240!
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden, "Overview panel should be visible again");
  if (timelineScroller.scrollLeft !== 240) {
    defects.push(
      `Hidden-tab poll wiped timeline scrollLeft (expected 240, got ${timelineScroller.scrollLeft})`
    );
  }
  if (!timelineSnapNow.classList.contains("is-history-mode")) {
    defects.push("History mode highlight lost after hidden-tab poll round-trip");
  }
  if (defects.length > 0) {
    throw new Error(defects.join(" | "));
  }
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"GÖDEL frontend regression failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )


def test_timeline_frontend_initial_load_on_boss_mobile_and_tab_switch_without_poll() -> None:
    """Initial #boss load defers layout; tab round-trip without poll restores scroll."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    hidden: false,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    _clientWidth: 368,
    clientHeight: 100,
    get clientWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      return this._clientWidth;
    },
    get scrollWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      return this._scrollLeft;
    },
    set scrollLeft(v) {
      if (this.id === "timeline-scroller" && overviewHidden) {
        this._scrollLeft = 0;
        return;
      }
      this._scrollLeft = Math.max(0, Number(v) || 0);
    },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) { this._scrollTop = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.childNodes = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => {
        cs.forEach((c) => classes.add(c));
        if (id === "panel-tab-overview" && classes.has("hidden")) {
          overviewHidden = true;
          const sc = byId.get("timeline-scroller");
          if (sc) sc._scrollLeft = 0;
        }
      },
      remove: (...cs) => {
        cs.forEach((c) => classes.delete(c));
        if (id === "panel-tab-overview" && !classes.has("hidden")) overviewHidden = false;
      },
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c); else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
        if (id === "panel-tab-overview") {
          overviewHidden = classes.has("hidden");
          if (overviewHidden) {
            const sc = byId.get("timeline-scroller");
            if (sc) sc._scrollLeft = 0;
          }
        }
        return classes.has(c);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) { this.childNodes = []; items.forEach((i) => this.appendChild(i)); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) { (listeners.get(type) || []).forEach((fn) => fn(event)); },
    getBoundingClientRect() {
      return {
        left: 0, top: 0, right: this.clientWidth, bottom: this.clientHeight,
        width: this.clientWidth, height: this.clientHeight,
      };
    },
    querySelectorAll: () => [],
    focus() {},
    scrollIntoView() {},
    closest() { return null; },
  };
  return node;
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

[
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "tab-status-overview",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev", "tab-status-qa",
  "tab-status-ui-grader", "metrics-source", "metrics-status-badge", "metrics-notice",
  "metrics-body", "workspaces-summary", "workspaces-status-badge", "workspaces-notice",
  "workspaces-body", "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "telemetry-body", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman", "filter-project",
  "filter-role", "filter-crew", "filter-status", "filter-reset-btn", "footer-git-commit",
  "footer-host-uptime",
].forEach((id) => reg("div", id));

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
const timelineSnapNow = reg("button", "timeline-snap-now");
timelineScroller.appendChild(timelineCanvas);

const rangeButtons = [2, 6, 24, 168].map((h) => {
  const b = makeNode("button", `range-${h}`);
  b.setAttribute("data-timeline-hours", String(h));
  if (h === 24) b.classList.add("is-active");
  return b;
});
const tabOverview = reg("button", "tab-overview", { "data-tab": "overview" });
const tabBoss = reg("button", "tab-boss", { "data-tab": "boss" });
const tabButtons = [tabOverview, tabBoss];

const payload = {
  status: "ok",
  window_start: "2026-12-12T10:00:00Z",
  window_end: "2026-12-12T12:00:00Z",
  now: "2026-12-12T12:00:00Z",
  summary: {
    active_seconds: 3600, idle_seconds: 3600, utilization_pct: 50.0, idle_gaps_count: 1,
    cloud_seconds: 500, local_seconds: 500, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 200, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [
    {
      state: "busy_partial", active_crews: 1,
      start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
    },
  ],
  lanes: [{ crew_id: "Crew 1", spans: [] }, { crew_id: "Crew 2", spans: [] }],
};

const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {}, requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    if (String(url).startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => payload };
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        generated_at: "2026-12-12T12:00:00Z", git_commit: "abc1234",
        metrics: { status: "ok" },
        workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
        telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
        workloads: { status: "ok", user: "agent", processes: [], containers: [] },
        agents: { status: "ok", agents: [] },
        tickets: { status: "ok", source: "http://127.0.0.1:8081", total: 0, tickets: [] },
        crew: { status: "ok", runs: [] },
        autopilot: {
          enabled: true, paused: false, timer_active: true,
          sweep_running: false, pause_file: "/tmp/p",
        },
        containers: { available: true, containers: [] },
      }),
    };
  },
  document: {
    body: makeNode("body", "body"),
    documentElement: makeNode("html", "html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => {
      if (sel.includes(".timeline-range-btn")) return rangeButtons;
      if (sel.includes(".tab-btn")) return tabButtons;
      return [];
    },
    querySelector: () => null,
    createElement: (tag) => makeNode(tag),
    createDocumentFragment: () => ({
      nodeType: 11, childNodes: [],
      appendChild(c) { this.childNodes.push(c); return c; },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 390, innerHeight: 844, scrollX: 0, scrollY: 0,
    location: { hash: "#boss" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
    addEventListener: () => {}, getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Initial load on #boss: Overview hidden, canvas must NOT receive hardcoded 1200px fallback
  assert(overviewHidden, "Overview must start hidden on #boss");
  assert.strictEqual(
    timelineCanvas.style.width,
    undefined,
    "Hidden initial load must defer layout"
  );

  // Switch to Overview: layout renders using actual mobile scroller width (368px)
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden, "Overview should now be visible");
  assert.strictEqual(parseInt(timelineCanvas.style.width, 10), 368);

  // Zoom in, scroll to history offset 120, switch to Boss and straight back with NO poll
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 120;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 120);
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  tabBoss.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden);
  assert.strictEqual(
    timelineScroller.scrollLeft,
    120,
    `Tab round-trip without poll must restore scrollLeft=120, got ${timelineScroller.scrollLeft}`
  );
  assert(timelineSnapNow.classList.contains("is-history-mode"));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Mobile/hidden-boot frontend test failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )


def test_godel_c2_multi_crew_natural_order_full_threshold_and_historical_live_clamp(
    tmp_path: Path,
) -> None:
    """GÖDEL C2 Probe 1: 3+ crews natural ordering, busy_full scaling, historical is_live=False."""
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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


def test_godel_c2_frontend_stale_fetch_race_drag_click_suppression_and_hidden_resize_scroll() -> (
    None
):
    """GÖDEL C2 Probe 3: Out-of-order fetchSeq, drag-pan click block, hidden scroll+resize."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");
let overviewHidden = false;
let currentClientWidth = 1360;
const windowListeners = new Map();
const pendingTimeouts = [];

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    nodeType: 1,
    id,
    hidden: false,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    _textContent: "",
    _scrollLeft: 0,
    _scrollTop: 0,
    clientHeight: 100,
    get clientWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      if (this.id === "timeline-scroller") return currentClientWidth;
      return currentClientWidth;
    },
    get scrollWidth() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() {
      if (this.id === "timeline-scroller" && overviewHidden) return 0;
      return this._scrollLeft;
    },
    set scrollLeft(v) {
      if (this.id === "timeline-scroller" && overviewHidden) {
        this._scrollLeft = 0;
        return;
      }
      this._scrollLeft = Math.max(0, Number(v) || 0);
    },
    get scrollTop() { return this._scrollTop; },
    set scrollTop(v) { this._scrollTop = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.childNodes = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => {
        cs.forEach((c) => classes.add(c));
        if (id === "panel-tab-overview" && classes.has("hidden")) {
          overviewHidden = true;
          const sc = byId.get("timeline-scroller");
          if (sc) sc._scrollLeft = 0;
        }
      },
      remove: (...cs) => {
        cs.forEach((c) => classes.delete(c));
        if (id === "panel-tab-overview" && !classes.has("hidden")) overviewHidden = false;
      },
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c); else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
        if (id === "panel-tab-overview") {
          overviewHidden = classes.has("hidden");
          if (overviewHidden) {
            const sc = byId.get("timeline-scroller");
            if (sc) sc._scrollLeft = 0;
          }
        }
        return classes.has(c);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) { this.childNodes = []; items.forEach((i) => this.appendChild(i)); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, event = {}) { (listeners.get(type) || []).forEach((fn) => fn(event)); },
    getBoundingClientRect() {
      return {
        left: 0, top: 0, right: this.clientWidth, bottom: this.clientHeight,
        width: this.clientWidth, height: this.clientHeight,
      };
    },
    querySelectorAll: () => [],
    focus() {},
    scrollIntoView() {},
    closest() { return null; },
  };
  return node;
}

const byId = new Map();
function reg(tag, id, extraAttrs = {}) {
  const n = makeNode(tag, id);
  Object.entries(extraAttrs).forEach(([k, v]) => n.setAttribute(k, v));
  byId.set(id, n);
  return n;
}

[
  "overall-health-badge", "last-updated", "live-refresh-pill", "live-refresh-toggle",
  "live-refresh-label", "refresh-interval", "refresh-btn", "global-error-banner",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader", "boss-agent-core", "tab-status-overview",
  "tab-status-boss", "tab-status-ui-designer", "tab-status-dev", "tab-status-qa",
  "tab-status-ui-grader", "metrics-source", "metrics-status-badge", "metrics-notice",
  "metrics-body", "workspaces-summary", "workspaces-status-badge", "workspaces-notice",
  "workspaces-body", "telemetry-summary", "telemetry-status-badge", "telemetry-notice",
  "telemetry-body", "workloads-user", "workloads-status-badge", "workloads-notice",
  "workloads-list", "count-pytest", "count-chromium", "count-podman", "filter-project",
  "filter-role", "filter-crew", "filter-status", "filter-reset-btn", "footer-git-commit",
  "footer-host-uptime",
].forEach((id) => reg("div", id));

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
const metricCompute = reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
const timelineSnapNow = reg("button", "timeline-snap-now");
timelineScroller.appendChild(timelineCanvas);

const rangeButtons = [2, 6, 24, 168].map((h) => {
  const b = makeNode("button", `range-${h}`);
  b.setAttribute("data-timeline-hours", String(h));
  if (h === 24) b.classList.add("is-active");
  return b;
});
const tabOverview = reg("button", "tab-overview", { "data-tab": "overview" });
const tabBoss = reg("button", "tab-boss", { "data-tab": "boss" });
const tabDev = reg("button", "tab-dev", { "data-tab": "dev" });
const tabButtons = [tabOverview, tabBoss, tabDev];

function makePayload(cloudSec, localSec, cloudPct, localPct) {
  return {
    status: "ok",
    window_start: "2026-12-12T10:00:00Z",
    window_end: "2026-12-12T12:00:00Z",
    now: "2026-12-12T12:00:00Z",
    summary: {
      active_seconds: 3600, idle_seconds: 3600, utilization_pct: 50.0, idle_gaps_count: 1,
      cloud_seconds: cloudSec, local_seconds: localSec,
      cloud_pct: cloudPct, local_pct: localPct,
      total_input_tokens: 1000, total_output_tokens: 200, net_rx_bytes: 1024, net_tx_bytes: 512,
    },
    system_spans: [
      {
        state: "busy_partial", active_crews: 1,
        start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z", duration_sec: 3600,
      },
    ],
    lanes: [
      {
        crew_id: "Crew 1",
        spans: [
          {
            crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
            stage: "DEV-C2", role: "dev", outcome: "ok",
            start: "2026-12-12T10:30:00Z", end: "2026-12-12T11:30:00Z",
            duration_sec: 3600, is_live: false, cloud_seconds: cloudSec, local_seconds: localSec,
          },
        ],
      },
      { crew_id: "Crew 2", spans: [] },
    ],
  };
}

let resolveSlow168 = null;
const sandbox = {
  console, Date, Math, Number, String, Boolean, Array, Object, Map, Set, RegExp, Error,
  Promise, JSON, URLSearchParams, encodeURIComponent, decodeURIComponent, parseInt,
  parseFloat, isNaN, isFinite,
  setTimeout: (fn) => { pendingTimeouts.push(fn); return pendingTimeouts.length; },
  clearTimeout: () => {},
  setInterval: () => 1, clearInterval: () => {}, requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    if (/[?&]hours=168(?:&|$)/.test(u)) {
      return await new Promise((resolve) => {
        resolveSlow168 = () => resolve({
          ok: true, status: 200,
          json: async () => makePayload(0, 120, 0.0, 100.0),
        });
      });
    }
    if (/[?&]hours=2(?:&|$)/.test(u)) {
      return { ok: true, status: 200, json: async () => makePayload(120, 0, 100.0, 0.0) };
    }
    if (u.startsWith("/api/timeline")) {
      return { ok: true, status: 200, json: async () => makePayload(0, 120, 0.0, 100.0) };
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        generated_at: "2026-12-12T12:00:00Z", git_commit: "abc1234",
        metrics: { status: "ok" },
        workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
        telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
        workloads: { status: "ok", user: "agent", processes: [], containers: [] },
        agents: { status: "ok", agents: [] },
        tickets: {
          status: "ok", source: "http://127.0.0.1:8081", total: 1,
          tickets: [
            {
              id: 72, ticket_key: "TKT-0072", project: "nostromo-hq", type: "feature",
              title: "Timeline", status: "in_review",
              created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T12:00:00Z",
            },
          ],
        },
        crew: { status: "ok", runs: [] },
        autopilot: {
          enabled: true, paused: false, timer_active: true,
          sweep_running: false, pause_file: "/tmp/p",
        },
        containers: { available: true, containers: [] },
      }),
    };
  },
  document: {
    body: makeNode("body", "body"),
    documentElement: makeNode("html", "html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => {
      if (sel.includes(".timeline-range-btn")) return rangeButtons;
      if (sel.includes(".tab-btn")) return tabButtons;
      return [];
    },
    querySelector: () => null,
    createElement: (tag) => makeNode(tag),
    createDocumentFragment: () => ({
      nodeType: 11, childNodes: [],
      appendChild(c) { this.childNodes.push(c); return c; },
    }),
    addEventListener: () => {},
  },
  window: {
    innerWidth: 1440, innerHeight: 900, scrollX: 0, scrollY: 0,
    location: { hash: "#overview" },
    history: { pushState() {}, replaceState() {} },
    scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
    setTimeout: (fn) => { pendingTimeouts.push(fn); return pendingTimeouts.length; },
    clearTimeout: () => {},
    addEventListener(type, fn) {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
    getSelection: () => null,
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

function findFirstCrewBar(root) {
  const stack = [root];
  while (stack.length > 0) {
    const cur = stack.shift();
    if (cur.classList && cur.classList.contains("tl-bar")) return cur;
    if (cur.childNodes) stack.push(...cur.childNodes);
  }
  return null;
}

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Boundary check: 0% Cloud / 100% Local
  assert.strictEqual(metricCompute.textContent, "Cloud 0% · Local 100%");

  // 1) Out-of-order fetchSeq race: click 7d (slow), then 2h (fast), then resolve stale 7d
  rangeButtons[3].dispatch("click"); // 168h (pending)
  rangeButtons[0].dispatch("click"); // 2h (resolves immediately -> Cloud 100% · Local 0%)
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(metricCompute.textContent, "Cloud 100% · Local 0%");

  assert(resolveSlow168, "Expected pending 168h request");
  resolveSlow168();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(
    metricCompute.textContent,
    "Cloud 100% · Local 0%",
    "Stale out-of-order 168h response must NOT overwrite newer 2h response"
  );

  // 2) Drag-pan suppresses accidental click-to-jump on crew bar
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 400;
  timelineScroller.dispatch("scroll");
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");

  timelineScroller.dispatch("mousedown", { button: 0, clientX: 200 });
  sandbox.window.dispatch("mousemove", { clientX: 160 }); // dx = -40 -> dragMoved = true
  sandbox.window.dispatch("mouseup", {});
  let prevented = false;
  crewBar.dispatch("click", { preventDefault() { prevented = true; } });
  assert(prevented, "Click immediately after drag-pan must be prevented");
  assert(!overviewHidden, "Drag-pan release over crew bar must NOT jump away from Overview");

  // Flush deferred dragMoved reset macrotask
  while (pendingTimeouts.length > 0) pendingTimeouts.shift()();

  // 3) Spurious hidden-tab scroll + multi-tab switch (Overview -> Boss -> Dev -> Overview) + resize
  timelineScroller.scrollLeft = 400;
  timelineScroller.dispatch("scroll");
  assert(timelineSnapNow.classList.contains("is-history-mode"));

  tabBoss.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  // Browser fires spurious scroll event with scrollLeft=0 & clientWidth=0 while hidden
  timelineScroller.dispatch("scroll");

  // Switch Boss -> Dev (second non-overview tab)
  tabDev.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(overviewHidden);

  // Resize window down to mobile width (368px) while Overview is hidden
  currentClientWidth = 368;
  sandbox.window.innerWidth = 390;
  sandbox.window.dispatch("resize", {});
  await new Promise((r) => setImmediate(r));

  // Return to Overview: MUST relayout to mobile width (not stale 1360px), keep history scroll > 0
  tabOverview.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert(!overviewHidden);
  const canvasW = parseInt(timelineCanvas.style.width, 10);
  // zoom = 1.6^2 = 2.56; railW = 64 or 76; at 368px width, canvasW << 1360
  assert(canvasW < 1100, `Expected mobile relayout width < 1100px, got ${canvasW}px`);
  assert(
    timelineScroller.scrollLeft > 0,
    `History scrollLeft must survive hidden scroll/resize, got ${timelineScroller.scrollLeft}`
  );
  assert(
    timelineSnapNow.classList.contains("is-history-mode"),
    "History mode highlight must survive hidden scroll + multi-tab + resize"
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"GÖDEL C2 frontend probe failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )


def test_timeline_dual_theme_html_selector_specificity_and_main_coexistence(
    tmp_path: Path,
) -> None:
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")

    # Light timeline overrides must live inside main's html[data-theme="light"] (0,1,1) block
    light_match = re.search(r'html\[data-theme="light"\]\s*\{([^}]*)\}', css, re.DOTALL)
    assert light_match is not None, 'Expected html[data-theme="light"] block in styles.css'
    light_body = light_match.group(1)
    for token in (
        "--tl-track-bg: #f0f4f9;",
        "--tl-rail-bg: #ffffff;",
        "--tl-grid-line:",
        "--tl-idle-bg:",
        "--tl-now-line: #ea580c;",
        "--tl-live-edge: #ea580c;",
    ):
        assert token in light_body, f'Missing {token!r} inside html[data-theme="light"]'

    # Zero standalone duplicate [data-theme="light"] { block at top level
    assert re.search(r'(?m)^\[data-theme="light"\]\s*\{', css) is None

    # Timeline component CSS uses CSS custom properties only (zero hard-coded dark hex colors)
    tl_css = css[css.index("Compact ManicTime-Style Overview Activity Timeline (TKT-0072)") :]
    assert re.search(r"#[0-9a-fA-F]{3,8}", tl_css) is None

    # Full coexistence of main features + /api/timeline + SHA-256 static cache headers
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    client = TestClient(app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "no-cache" in index_resp.headers.get("cache-control", "").lower()
    html = index_resp.text
    assert re.search(r"/static/styles\.css\?v=[0-9a-f]{8,}", html)
    assert re.search(r"/static/app\.js\?v=[0-9a-f]{8,}", html)
    for required_id in (
        'id="overview-activity-timeline"',
        'id="theme-toggle-btn"',
        'id="text-size-toggle-btn"',
        'id="board-screenshot-lightbox"',
        'id="project-overview-modal"',
        'id="tickets-nav-btn"',
    ):
        assert required_id in html

    tl_resp = client.get("/api/timeline?hours=24")
    assert tl_resp.status_code == 200
    assert "lanes" in tl_resp.json()


def test_timeline_frontend_boss_jump_pushes_history_and_popstate_returns_to_overview() -> None:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    hidden: false,
    disabled: false,
    value: "",
    nodeType: 1,
    _textContent: "",
    _scrollLeft: 0,
    clientWidth: 1200,
    get scrollWidth() {
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() { return this._scrollLeft; },
    set scrollLeft(v) { this._scrollLeft = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.childNodes = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) { this.childNodes = []; items.forEach((i) => this.appendChild(i)); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) { (listeners.get(type) || []).forEach((fn) => fn(ev)); },
    getBoundingClientRect() {
      return {
        left: 0, top: 0, right: this.clientWidth, bottom: 100,
        width: this.clientWidth, height: 100,
      };
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
    focus() {},
    scrollIntoView() {},
  };
  return node;
}

const byId = new Map();
function reg(tag, id) { const n = makeNode(tag, id); byId.set(id, n); return n; }

const tabOverview = reg("button", "tab-overview"); tabOverview.dataset.tab = "overview";
const tabBoss = reg("button", "tab-boss"); tabBoss.dataset.tab = "boss";
const panelOverview = reg("div", "panel-tab-overview");
const panelBoss = reg("div", "panel-tab-boss");
panelBoss.hidden = true;
panelBoss.classList.add("hidden");

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
timelineScroller.appendChild(timelineCanvas);
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
reg("button", "timeline-snap-now");

const rangeBtn24 = makeNode("button");
rangeBtn24.dataset.timelineHours = "24";
rangeBtn24.classList.add("timeline-range-btn", "is-active");

const tlPayload = {
  status: "ok",
  window_start: "2026-12-12T00:00:00Z",
  window_end: "2026-12-13T00:00:00Z",
  now: "2026-12-13T00:00:00Z",
  summary: {
    active_seconds: 1800, idle_seconds: 84600, utilization_pct: 2.1, idle_gaps_count: 1,
    cloud_seconds: 900, local_seconds: 900, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 500, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [{
    state: "busy_partial", active_crews: 1,
    start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z", duration_sec: 1800,
  }],
  lanes: [{
    crew_id: "Crew 1",
    spans: [{
      crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
      stage: "dev", role: "dev", outcome: "ok",
      start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z",
      duration_sec: 1800, is_live: false,
      cloud_seconds: 900, local_seconds: 900,
    }],
  }],
};

const historyStack = [{ state: { __hqTab: "#overview" }, hash: "#overview" }];
let historyIdx = 0;
const pushedHashes = [];

const windowListeners = new Map();
const fakeWindow = {
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  scrollX: 0,
  location: {
    get hash() { return historyStack[historyIdx].hash; },
    set hash(v) { historyStack[historyIdx].hash = String(v); },
  },
  history: {
    get state() { return historyStack[historyIdx].state; },
    pushState(st, _title, url) {
      historyStack.splice(historyIdx + 1);
      historyStack.push({ state: st, hash: String(url || "") });
      historyIdx = historyStack.length - 1;
      pushedHashes.push(String(url || ""));
    },
    replaceState(st, _title, url) {
      historyStack[historyIdx] = { state: st, hash: String(url || "") };
    },
    back() {
      if (historyIdx > 0) {
        historyIdx -= 1;
        fakeWindow.dispatch("popstate", { state: historyStack[historyIdx].state });
      }
    },
  },
  scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
  setTimeout: () => 1, clearTimeout: () => {},
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
  dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
  getSelection: () => null,
};

const fakeDocument = {
  documentElement: makeNode("html"),
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeNode("div", id));
    }
    return byId.get(id);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [tabOverview, tabBoss];
    if (sel === ".timeline-range-btn") return [rangeBtn24];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => makeNode(tag),
  createDocumentFragment: () => ({
    nodeType: 11, childNodes: [],
    appendChild(c) { this.childNodes.push(c); return c; },
  }),
  addEventListener() {},
};

const sandbox = {
  console, Math, Date, Number, String, Boolean, Array, Object, Map, Set, RegExp, JSON, Promise,
  Error, TypeError, RangeError, parseInt, parseFloat, isFinite, isNaN,
  encodeURIComponent, decodeURIComponent, URL, URLSearchParams,
  setTimeout: fakeWindow.setTimeout, clearTimeout: fakeWindow.clearTimeout,
  setInterval: fakeWindow.setInterval, clearInterval: fakeWindow.clearInterval,
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    const okJson = (payload) => ({ ok: true, status: 200, json: async () => payload });
    if (u.startsWith("/api/timeline")) return okJson(tlPayload);
    if (u.startsWith("/api/tickets/TKT-0072")) {
      return okJson({
        id: 72, ticket_key: "TKT-0072", title: "Timeline",
        status: "in_progress", project: "nostromo-hq", artifacts: [],
      });
    }
    return okJson({
      generated_at: "2026-12-13T00:00:00Z", git_commit: "abc1234",
      metrics: { status: "ok" },
      workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      agents: { status: "ok", agents: [] },
      tickets: {
        status: "ok", source: "http://127.0.0.1:8081", total: 1,
        tickets: [{
          id: 72, ticket_key: "TKT-0072", title: "Timeline",
          status: "in_progress", project: "nostromo-hq",
        }],
      },
      crew: { status: "ok", runs: [] },
      autopilot: {
        enabled: true, paused: false, timer_active: true,
        sweep_running: false, pause_file: "/tmp/p",
      },
      containers: { available: true, containers: [] },
    });
  },
  document: fakeDocument,
  window: fakeWindow,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

function findFirstCrewBar(root) {
  const stack = [root];
  while (stack.length > 0) {
    const cur = stack.shift();
    if (cur.classList && cur.classList.contains("tl-bar")) return cur;
    if (cur.childNodes) stack.push(...cur.childNodes);
  }
  return null;
}

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Zoom in and pan into history before clicking a crew bar
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 280;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 280);

  // Click crew bar -> jumps to Boss tab AND pushes #boss/TKT-0072 onto SPA history
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");
  crewBar.dispatch("click", { preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(panelOverview.hidden, true, "Overview should hide after Boss jump");
  assert.strictEqual(panelBoss.hidden, false, "Boss panel should be visible after Boss jump");
  assert(
    pushedHashes.includes("#boss/TKT-0072"),
    `Expected history.pushState('#boss/TKT-0072'), got ${JSON.stringify(pushedHashes)}`
  );

  // Simulate Android / browser Back gesture (popstate back to #overview)
  fakeWindow.history.back();
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(panelOverview.hidden, false, "Back popstate must return to Overview");
  assert.strictEqual(panelBoss.hidden, true, "Back popstate must hide Boss tab");
  assert.strictEqual(
    timelineScroller.scrollLeft,
    280,
    `Back popstate must restore timeline scrollLeft=280, got ${timelineScroller.scrollLeft}`
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Boss jump + popstate probe failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )


def test_godel_generic_tool_step_followed_by_system_message_not_billed_as_local(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Unclosed GENERIC tool step before SYSTEM_MESSAGE must not bill idle wait."""
    clear_timeline_caches()
    settings = _make_settings(tmp_path)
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
    settings = _make_settings(tmp_path)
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


def test_godel_mobile_timeline_boss_jump_android_back_returns_to_overview() -> None:
    """GÖDEL Probe 3: On mobile (390x844), Boss jump -> Android Back must return to Overview."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[1], "utf8");

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    hidden: false,
    disabled: false,
    value: "",
    nodeType: 1,
    _textContent: "",
    _scrollLeft: 0,
    clientWidth: 360,
    get scrollWidth() {
      const w = parseInt(this.style && this.style.width, 10);
      if (Number.isFinite(w) && w > 0) return w;
      const first = this.childNodes && this.childNodes[0];
      if (first && first.style && first.style.width) {
        const cw = parseInt(first.style.width, 10);
        if (Number.isFinite(cw) && cw > 0) return cw;
      }
      return this.clientWidth;
    },
    get scrollLeft() { return this._scrollLeft; },
    set scrollLeft(v) { this._scrollLeft = Math.max(0, Number(v) || 0); },
    get textContent() {
      if (this.childNodes.length === 0) return this._textContent;
      return this._textContent + this.childNodes.map((c) => c.textContent || "").join("");
    },
    set textContent(v) { this._textContent = String(v == null ? "" : v); this.childNodes = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const kids = child.childNodes.slice();
        child.childNodes = [];
        kids.forEach((k) => this.appendChild(k));
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    replaceChildren(...items) { this.childNodes = []; items.forEach((i) => this.appendChild(i)); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) { (listeners.get(type) || []).forEach((fn) => fn(ev)); },
    getBoundingClientRect() {
      return {
        left: 0, top: 0, right: this.clientWidth, bottom: 100,
        width: this.clientWidth, height: 100,
      };
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
    focus() {},
    scrollIntoView() {},
  };
  return node;
}

const byId = new Map();
function reg(tag, id) { const n = makeNode(tag, id); byId.set(id, n); return n; }

const tabOverview = reg("button", "tab-overview"); tabOverview.dataset.tab = "overview";
const tabBoss = reg("button", "tab-boss"); tabBoss.dataset.tab = "boss";
const panelOverview = reg("div", "panel-tab-overview");
const panelBoss = reg("div", "panel-tab-boss");
panelBoss.hidden = true;
panelBoss.classList.add("hidden");
const bossTicketsPanel = reg("section", "boss-tickets-panel");

reg("section", "overview-activity-timeline");
reg("span", "timeline-metric-util");
reg("span", "timeline-metric-compute");
reg("span", "timeline-metric-net");
reg("div", "timeline-notice");
reg("div", "timeline-viewport");
const timelineScroller = reg("div", "timeline-scroller");
const timelineCanvas = reg("div", "timeline-canvas");
timelineScroller.appendChild(timelineCanvas);
reg("div", "timeline-axis-track");
const timelineLanesBody = reg("div", "timeline-lanes-body");
reg("div", "timeline-empty-overlay");
reg("button", "timeline-zoom-out");
const timelineZoomIn = reg("button", "timeline-zoom-in");
reg("button", "timeline-snap-now");

const rangeBtn24 = makeNode("button");
rangeBtn24.dataset.timelineHours = "24";
rangeBtn24.classList.add("timeline-range-btn", "is-active");

const tlPayload = {
  status: "ok",
  window_start: "2026-12-12T00:00:00Z",
  window_end: "2026-12-13T00:00:00Z",
  now: "2026-12-13T00:00:00Z",
  summary: {
    active_seconds: 1800, idle_seconds: 84600, utilization_pct: 2.1, idle_gaps_count: 1,
    cloud_seconds: 900, local_seconds: 900, cloud_pct: 50.0, local_pct: 50.0,
    total_input_tokens: 1000, total_output_tokens: 500, net_rx_bytes: 1024, net_tx_bytes: 512,
  },
  system_spans: [{
    state: "busy_partial", active_crews: 1,
    start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z", duration_sec: 1800,
  }],
  lanes: [{
    crew_id: "Crew 1",
    spans: [{
      crew_id: "Crew 1", ticket_key: "TKT-0072", project: "nostromo-hq",
      stage: "dev", role: "dev", outcome: "ok",
      start: "2026-12-12T22:00:00Z", end: "2026-12-12T22:30:00Z",
      duration_sec: 1800, is_live: false,
      cloud_seconds: 900, local_seconds: 900,
    }],
  }],
};

const historyStack = [{ state: { __hqTab: "#overview" }, hash: "#overview" }];
let historyIdx = 0;

const windowListeners = new Map();
const fakeWindow = {
  innerWidth: 390,
  innerHeight: 844,
  scrollY: 0,
  scrollX: 0,
  matchMedia(query) {
    const m = /max-width:\s*(\d+)px/.exec(String(query || ""));
    const matches = m ? 390 <= Number(m[1]) : false;
    return { matches, media: query, addEventListener() {}, removeEventListener() {} };
  },
  location: {
    get hash() { return historyStack[historyIdx].hash; },
    set hash(v) { historyStack[historyIdx].hash = String(v); },
  },
  history: {
    get state() { return historyStack[historyIdx].state; },
    pushState(st, _title, url) {
      historyStack.splice(historyIdx + 1);
      historyStack.push({ state: st, hash: String(url || historyStack[historyIdx].hash) });
      historyIdx = historyStack.length - 1;
    },
    replaceState(st, _title, url) {
      historyStack[historyIdx] = { state: st, hash: String(url || historyStack[historyIdx].hash) };
    },
    back() {
      if (historyIdx > 0) {
        historyIdx -= 1;
        fakeWindow.dispatch("popstate", { state: historyStack[historyIdx].state });
      }
    },
  },
  scrollTo() {}, setInterval: () => 1, clearInterval: () => {},
  setTimeout: () => 1, clearTimeout: () => {},
  addEventListener(type, fn) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(fn);
  },
  dispatch(type, ev = {}) { (windowListeners.get(type) || []).forEach((fn) => fn(ev)); },
  getSelection: () => null,
};

const fakeDocument = {
  documentElement: makeNode("html"),
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) {
    if (!byId.has(id)) {
      byId.set(id, makeNode("div", id));
    }
    return byId.get(id);
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return [tabOverview, tabBoss];
    if (sel === ".timeline-range-btn") return [rangeBtn24];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => makeNode(tag),
  createDocumentFragment: () => ({
    nodeType: 11, childNodes: [],
    appendChild(c) { this.childNodes.push(c); return c; },
  }),
  addEventListener() {},
};

const sandbox = {
  console, Math, Date, Number, String, Boolean, Array, Object, Map, Set, RegExp, JSON, Promise,
  Error, TypeError, RangeError, parseInt, parseFloat, isFinite, isNaN,
  encodeURIComponent, decodeURIComponent, URL, URLSearchParams,
  setTimeout: fakeWindow.setTimeout, clearTimeout: fakeWindow.clearTimeout,
  setInterval: fakeWindow.setInterval, clearInterval: fakeWindow.clearInterval,
  requestAnimationFrame: (fn) => fn(),
  fetch: async (url) => {
    const u = String(url);
    const okJson = (payload) => ({ ok: true, status: 200, json: async () => payload });
    if (u.startsWith("/api/timeline")) return okJson(tlPayload);
    if (u.startsWith("/api/tickets/")) {
      return okJson({
        id: 72, ticket_key: "TKT-0072", title: "Timeline",
        status: "in_progress", project: "nostromo-hq", artifacts: [],
      });
    }
    return okJson({
      generated_at: "2026-12-13T00:00:00Z", git_commit: "abc1234",
      metrics: { status: "ok" },
      workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
      telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
      workloads: { status: "ok", user: "agent", processes: [], containers: [] },
      agents: { status: "ok", agents: [] },
      tickets: {
        status: "ok", source: "http://127.0.0.1:8081", total: 1,
        tickets: [{
          id: 72, ticket_key: "TKT-0072", title: "Timeline",
          status: "in_progress", project: "nostromo-hq",
        }],
      },
      crew: { status: "ok", runs: [] },
      autopilot: {
        enabled: true, paused: false, timer_active: true,
        sweep_running: false, pause_file: "/tmp/p",
      },
      containers: { available: true, containers: [] },
    });
  },
  document: fakeDocument,
  window: fakeWindow,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appJs, sandbox);

function findFirstCrewBar(root) {
  const stack = [root];
  while (stack.length > 0) {
    const cur = stack.shift();
    if (cur.classList && cur.classList.contains("tl-bar")) return cur;
    if (cur.childNodes) stack.push(...cur.childNodes);
  }
  return null;
}

(async () => {
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  // Zoom in and scroll timeline into history on mobile 390x844
  timelineZoomIn.dispatch("click");
  timelineZoomIn.dispatch("click");
  timelineScroller.scrollLeft = 180;
  timelineScroller.dispatch("scroll");
  assert.strictEqual(timelineScroller.scrollLeft, 180);

  // Tap crew bar -> jumps to Boss mobile detail at #boss/TKT-0072
  const crewBar = findFirstCrewBar(timelineLanesBody);
  assert(crewBar, "Expected rendered crew bar");
  crewBar.dispatch("click", { preventDefault() {}, stopPropagation() {} });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(fakeWindow.location.hash, "#boss/TKT-0072");
  assert.strictEqual(panelOverview.hidden, true, "Overview must hide on mobile Boss jump");
  assert.strictEqual(panelBoss.hidden, false, "Boss panel must show on mobile Boss jump");
  assert.strictEqual(
    bossTicketsPanel.dataset.mobileView,
    "detail",
    "Mobile Boss jump must open ticket detail view"
  );

  // Single Android Back swipe -> pops #boss/TKT-0072 back to #overview
  fakeWindow.history.back();
  await new Promise((r) => setImmediate(r));

  assert.strictEqual(fakeWindow.location.hash, "#overview");
  assert.strictEqual(
    panelOverview.hidden,
    false,
    "Mobile Android Back from Boss jump must return to Overview (not Boss list)"
  );
  assert.strictEqual(
    panelBoss.hidden,
    true,
    "Mobile Android Back from timeline Boss jump must hide Boss panel"
  );
  assert.strictEqual(
    timelineScroller.scrollLeft,
    180,
    `Mobile Android Back must restore timeline scrollLeft=180, got ${timelineScroller.scrollLeft}`
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", script, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        "Mobile Boss jump + Android Back probe failed:\n"
        f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )
