"""Tests for Overnight Pool, modal scroll containment, tooltip cutoff, and UX fixes."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.overnight_pool import (
    is_time_in_overnight_window,
    load_overnight_pool_state,
    record_overnight_user_activity,
    update_overnight_pool_state,
)
from nostromo_hq.collectors.timeline import collect_timeline
from nostromo_hq.models import (
    OvernightPoolUpdate,
    TicketDetailProxy,
    TicketsOverviewPayload,
    TicketSummary,
)
from tests._test_helpers import make_settings


def test_overnight_window_midnight_wrap_and_same_day() -> None:
    """Overnight window helper supports midnight wrap (22:00-07:00) and same-day windows."""
    # Midnight wrap: 22:00 -> 07:00
    assert is_time_in_overnight_window(datetime(2026, 12, 13, 22, 0), "22:00", "07:00") is True
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 2, 30), "22:00", "07:00") is True
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 6, 59), "22:00", "07:00") is True
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 7, 0), "22:00", "07:00") is False
    assert is_time_in_overnight_window(datetime(2026, 12, 13, 15, 0), "22:00", "07:00") is False

    # Same-day window: 01:00 -> 05:00
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 3, 0), "01:00", "05:00") is True
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 5, 0), "01:00", "05:00") is False
    assert is_time_in_overnight_window(datetime(2026, 12, 14, 0, 59), "01:00", "05:00") is False


def test_overnight_pool_start_stop_and_persistence(tmp_path: Path) -> None:
    """Default window is 01:00-10:00; Start activates manually; Stop deactivates even in window."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        ensure_crew_state=True,
        crew_state_dir=tmp_path / "hq-data" / "crew-state",
    )
    empty_brain = tmp_path / "empty_brain"
    daytime = datetime(2026, 12, 13, 14, 0, tzinfo=UTC)
    nighttime = datetime(2026, 12, 14, 2, 30, tzinfo=UTC)

    initial = load_overnight_pool_state(
        settings, queued_count=2, now_local=daytime, brain_dir=empty_brain
    )
    assert initial.enabled is True
    assert initial.active_now is False
    assert initial.queued_count == 2
    assert initial.start_time == "01:00"
    assert initial.end_time == "10:00"
    assert initial.defer_on_activity is True
    assert initial.activity_defer_minutes == 15

    started = update_overnight_pool_state(
        settings,
        OvernightPoolUpdate(action="start"),
        queued_count=2,
        now_local=daytime,
        brain_dir=empty_brain,
    )
    assert started.force_active is True
    assert started.active_now is True
    assert "Manual" in started.status_label

    stopped_day = update_overnight_pool_state(
        settings,
        OvernightPoolUpdate(action="stop"),
        queued_count=2,
        now_local=daytime,
        brain_dir=empty_brain,
    )
    assert stopped_day.force_active is False
    assert stopped_day.enabled is True
    assert stopped_day.active_now is False

    # Stopping while inside the scheduled window disarms schedule so it truly stops now.
    stopped_night = update_overnight_pool_state(
        settings,
        OvernightPoolUpdate(action="stop"),
        queued_count=2,
        now_local=nighttime,
        brain_dir=empty_brain,
    )
    assert stopped_night.force_active is False
    assert stopped_night.enabled is False
    assert stopped_night.active_now is False


def test_overnight_pool_defers_15_minutes_on_user_activity(tmp_path: Path) -> None:
    """Recent Superboss/HQ activity dynamically defers overnight start by +15m."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        ensure_crew_state=True,
        crew_state_dir=tmp_path / "hq-data" / "crew-state",
    )
    empty_brain = tmp_path / "empty_brain"
    at_01_05 = datetime(2026, 12, 14, 1, 5, tzinfo=UTC)

    # Record activity at 01:05 -> deferred until 01:20
    recorded = record_overnight_user_activity(
        settings, queued_count=3, now_local=at_01_05, brain_dir=empty_brain
    )
    assert recorded.in_window is True
    assert recorded.deferred_by_activity is True
    assert recorded.active_now is False
    assert "01:20" in recorded.status_label

    # At 01:19 still deferred
    at_01_19 = datetime(2026, 12, 14, 1, 19, tzinfo=UTC)
    still_deferred = load_overnight_pool_state(
        settings, queued_count=3, now_local=at_01_19, brain_dir=empty_brain
    )
    assert still_deferred.deferred_by_activity is True
    assert still_deferred.active_now is False

    # At 01:20 cooldown expires -> automatically active!
    at_01_20 = datetime(2026, 12, 14, 1, 20, tzinfo=UTC)
    now_active = load_overnight_pool_state(
        settings, queued_count=3, now_local=at_01_20, brain_dir=empty_brain
    )
    assert now_active.deferred_by_activity is False
    assert now_active.active_now is True

    # Manual Start Pool always overrides deferral immediately
    record_overnight_user_activity(
        settings, queued_count=3, now_local=at_01_20, brain_dir=empty_brain
    )
    forced = update_overnight_pool_state(
        settings,
        OvernightPoolUpdate(action="start"),
        queued_count=3,
        now_local=at_01_20,
        brain_dir=empty_brain,
    )
    assert forced.active_now is True
    assert forced.deferred_by_activity is False


def test_overnight_pool_and_ticket_proxy_routes(tmp_path: Path) -> None:
    """GET/POST /api/autopilot/overnight and ticket overnight proxy routes work cleanly."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        ensure_crew_state=True,
        crew_state_dir=tmp_path / "hq-data" / "crew-state",
    )
    app = create_app(settings=settings)
    overview = TicketsOverviewPayload(
        status="ok",
        source="http://127.0.0.1:8081",
        total=2,
        by_status={"open": 2},
        projects=["nostromo-hq"],
        tickets=[
            TicketSummary(
                id=1,
                ticket_key="TKT-0001",
                project="nostromo-hq",
                type="task",
                title="Night job",
                status="open",
                overnight=True,
                created_at="2026-12-13T00:00:00Z",
                updated_at="2026-12-13T00:00:00Z",
            ),
            TicketSummary(
                id=2,
                ticket_key="TKT-0002",
                project="nostromo-hq",
                type="feature",
                title="Day job",
                status="open",
                overnight=False,
                created_at="2026-12-13T00:00:00Z",
                updated_at="2026-12-13T00:00:00Z",
            ),
        ],
    )
    fake_detail = TicketDetailProxy(
        id=2,
        ticket_key="TKT-0002",
        project="nostromo-hq",
        type="feature",
        title="Day job",
        status="open",
        overnight=True,
        created_at="2026-12-13T00:00:00Z",
        updated_at="2026-12-13T00:00:00Z",
    )

    with (
        patch("nostromo_hq.app.collect_tickets_overview", return_value=overview),
        patch("nostromo_hq.app.set_ticket_overnight", return_value=fake_detail),
        patch(
            "nostromo_hq.app.remove_ticket_overnight",
            return_value=fake_detail.model_copy(update={"overnight": False}),
        ),
        TestClient(app) as client,
    ):
        r_get = client.get("/api/autopilot/overnight")
        assert r_get.status_code == 200
        assert r_get.json()["queued_count"] == 1

        r_post = client.post(
            "/api/autopilot/overnight",
            json={"start_time": "23:00", "end_time": "06:30", "action": "start"},
        )
        assert r_post.status_code == 200
        body = r_post.json()
        assert body["start_time"] == "23:00"
        assert body["end_time"] == "06:30"
        assert body["active_now"] is True

        r_bad = client.post("/api/autopilot/overnight", json={"start_time": "99:99"})
        assert r_bad.status_code == 422

        assert client.post("/api/tickets/TKT-0002/overnight").json()["overnight"] is True
        assert client.post("/api/tickets/TKT-0002/overnight/remove").json()["overnight"] is False
        assert client.delete("/api/tickets/TKT-0002/overnight").json()["overnight"] is False


def test_timeline_marks_dead_pid_crew_state_not_live(tmp_path: Path) -> None:
    """Dead PID in crew-state JSON must NOT render as a live span stretching to now."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        ensure_crew_state=True,
        crew_state_dir=tmp_path / "hq-data" / "crew-state",
    )
    now = datetime(2026, 12, 13, 19, 10, 0, tzinfo=UTC)
    started = (now - timedelta(minutes=8)).isoformat()
    updated = (now - timedelta(minutes=7)).isoformat()
    state_file = settings.crew_state_dir / "TKT-0199.json"
    state_file.write_text(
        json.dumps(
            {
                "crew_id": "Crew 1",
                "ticket_key": "TKT-0199",
                "project": "nostromo-tickets",
                "pid": 99999999,
                "status": "running",
                "current_stage": "BOSS-PLAN",
                "started_at": started,
                "updated_at": updated,
                "stage_timings": [
                    {"stage": "BOSS-PLAN", "started_at": started, "finished_at": None}
                ],
            }
        ),
        encoding="utf-8",
    )

    payload = collect_timeline(
        settings,
        hours=2,
        now=now,
        crew_timeline_path=tmp_path / "missing.jsonl",
        crew_state_dir=settings.crew_state_dir,
        runs_jsonl_path=tmp_path / "missing_runs.jsonl",
        transcripts_dir=tmp_path / "missing_transcripts",
        proc_net_dev_path=tmp_path / "missing_net",
        net_counters_path=tmp_path / "net.json",
    )
    crew1_lanes = [lane for lane in payload.lanes if lane.crew_id == "Crew 1"]
    assert crew1_lanes
    spans = [sp for sp in crew1_lanes[0].spans if sp.ticket_key == "TKT-0199"]
    assert len(spans) == 1
    assert spans[0].is_live is False
    assert spans[0].outcome == "failed"


def test_ux_fixes_static_assets_and_js_syntax(tmp_path: Path) -> None:
    """Verify Health History, scroll-lock, tooltips, services, timeline, and overnight UI assets."""
    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        ensure_crew_state=True,
        crew_state_dir=tmp_path / "hq-data" / "crew-state",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        html = client.get("/").text
        js = client.get("/static/app.js").text
        css = client.get("/static/styles.css").text

        # Overnight pool controls (custom popover, zero native <input type="time">) & Boss button
        assert 'id="overview-overnight-pool-bar"' in html
        assert 'id="overnight-window-trigger"' in html
        assert 'id="overnight-window-popover"' in html
        assert 'type="time"' not in html
        assert 'id="overnight-run-toggle-btn"' in html
        assert 'id="boss-overnight-ticket-btn"' in html

        # Local services & overnight pool hydration fixes (no undefined fetchJson)
        assert "async function fetchLocalServices()" in js
        assert "if (data.services)" in js
        assert "fetchJson(" not in js

        # Timeline zoom pills & per-lane live now hairline
        assert "const isZoomed = Math.abs((state.timeline.zoom || 1) - 1) > 0.001;" in js
        assert "laneLiveMap" in js
        assert ".tl-now-hairline.is-live" in css

        # Health history zero hover layout shift + pure CSS modal scroll-lock + unclipped tooltips
        assert "height: 60px;" in css
        assert "html.is-modal-open" in css
        assert "body.is-modal-open" in css
        assert "overscroll-behavior: contain;" in css
        assert "initModalScrollLock" in js
        lock_fn_start = js.index("function initModalScrollLock()")
        lock_fn_end = js.index("initModalScrollLock();", lock_fn_start)
        assert '"wheel"' not in js[lock_fn_start:lock_fn_end]
        tooltip_start = css.index(".nostromo-tooltip {")
        tooltip_end = css.index("}", tooltip_start)
        tooltip_block = css[tooltip_start:tooltip_end]
        assert "-webkit-line-clamp" not in tooltip_block

    node_bin = shutil.which("node")
    if node_bin:
        out_js = tmp_path / "bundled.js"
        out_js.write_text(js, encoding="utf-8")
        proc = subprocess.run(
            [node_bin, "--check", str(out_js)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
