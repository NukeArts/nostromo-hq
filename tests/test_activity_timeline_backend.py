"""Backend collector, API, and static HTML/CSS tests for Activity Timeline (TKT-0072)."""

from __future__ import annotations

import json
import os
import re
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
from tests._static_bundle import (
    materialized_index_html_path,
    materialized_styles_css_path,
)
from tests._test_helpers import contrast_ratio, make_settings

INDEX_HTML_PATH = materialized_index_html_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def test_timeline_empty_and_missing_files_defaults(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = make_settings(tmp_path)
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
    client = TestClient(create_app(make_settings(tmp_path)))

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
    settings = make_settings(tmp_path)
    with pytest.raises(TimelineQueryError):
        collect_timeline(settings, hours=0)
    with pytest.raises(TimelineQueryError):
        collect_timeline(settings, hours=200)


def test_timeline_multi_source_merge_dedup_race_legacy_and_runs_backfill(tmp_path: Path) -> None:
    clear_timeline_caches()
    settings = make_settings(tmp_path)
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
    settings = make_settings(tmp_path)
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
    settings = make_settings(tmp_path)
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
    settings = make_settings(tmp_path)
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
        ratio = contrast_ratio("#ffffff", fill)
        assert ratio >= 4.5, f"Role {name} ({fill}) failed WCAG AA vs #ffffff: {ratio:.2f}"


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
    settings = make_settings(tmp_path)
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
