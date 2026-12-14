"""Deterministic backend tests for Usage & Quotas collector and API (TKT-0219)."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.collectors.usage_quotas import (
    clear_usage_quotas_caches,
    collect_quota_snapshot,
    collect_usage_quotas,
    parse_agy_usage_output,
)
from nostromo_hq.config import DashboardSettings


def _make_settings(tmp_path: Path, *, max_crews_profile: str = "full") -> DashboardSettings:
    power_file = tmp_path / "power-profile.json"
    power_file.write_text(
        json.dumps({"profile": max_crews_profile, "thermal_guard_c": 75.0}),
        encoding="utf-8",
    )
    fake_agy = tmp_path / "agy"
    fake_agy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_agy.chmod(0o755)
    fake_proc = tmp_path / "proc"
    fake_proc.mkdir(parents=True, exist_ok=True)
    return DashboardSettings(
        ide_brain_dir=tmp_path / "ide-brain",
        transcripts_dir=tmp_path / "cli-brain",
        crew_state_dir=tmp_path / "crew-state",
        crew_log_dir=tmp_path / "crew-runs",
        autopilot_state_dir=tmp_path / "autopilot",
        procfs_root=fake_proc,
        power_profile_file=power_file,
        agy_bin=str(fake_agy),
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _write_transcript(
    root: Path,
    conv_id: str,
    records: list[dict[str, object]],
    *,
    mtime: float | None = None,
) -> Path:
    logs_dir = root / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    path.write_text(
        "\n".join(json.dumps(rec) for rec in records) + "\n",
        encoding="utf-8",
    )
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_parse_agy_usage_output_tty_ansi_spinner_and_severity_thresholds() -> None:
    """Parser strips ANSI/CR spinners, handles missing reset times, and scores severities."""
    raw = (
        "\x1b[2K\r⠋ Fetching usage...\r\x1b[32mGemini Models\x1b[0m          "
        "Weekly Limit Remaining     14%   2026-12-19 22:51 CET\n"
        "Gemini Models          Five Hour Limit Remaining  15%   2026-12-14 13:40 CET\n"
        "Claude and GPT models  Weekly Limit Remaining     40%\n"
        "Claude and GPT models  Five Hour Limit Remaining  41%\n"
        "Claude and GPT models  Bonus Limit Remaining      100%\n"
    )
    buckets = parse_agy_usage_output(raw)
    assert len(buckets) == 5

    assert buckets[0].provider_group == "Gemini Models"
    assert buckets[0].window_label == "Weekly Limit Remaining"
    assert buckets[0].remaining_pct == 14
    assert buckets[0].used_pct == 86
    assert buckets[0].resets_at == "2026-12-19 22:51 CET"
    assert buckets[0].severity == "danger"

    assert buckets[1].remaining_pct == 15
    assert buckets[1].used_pct == 85
    assert buckets[1].severity == "warn"

    assert buckets[2].provider_group == "Claude and GPT models"
    assert buckets[2].remaining_pct == 40
    assert buckets[2].used_pct == 60
    assert buckets[2].resets_at is None
    assert buckets[2].severity == "warn"

    assert buckets[3].remaining_pct == 41
    assert buckets[3].severity == "ok"

    assert buckets[4].remaining_pct == 100
    assert buckets[4].used_pct == 0
    assert buckets[4].resets_at is None
    assert buckets[4].severity == "ok"


def test_parse_agy_usage_output_tab_separated_iso_timestamps() -> None:
    """Piped non-TTY tab-separated `agy usage` output parses accurately."""
    raw = (
        "Gemini Models\tWeekly Limit Remaining\t70%\t2026-12-19T21:51:49Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t82%\t2026-12-14T12:40:55Z\n"
        "Claude and GPT models\tWeekly Limit Remaining\t96%\t2026-12-21T11:25:04Z\n"
        "Claude and GPT models\tFive Hour Limit Remaining\t91%\t2026-12-14T16:25:04Z\n"
    )
    buckets = parse_agy_usage_output(raw)
    assert len(buckets) == 4
    assert [b.remaining_pct for b in buckets] == [70, 82, 96, 91]
    assert buckets[0].resets_at == "2026-12-19T21:51:49Z"
    assert all(b.severity == "ok" for b in buckets)


def test_quota_snapshot_ttl_cache_and_refresh_bypass(tmp_path: Path) -> None:
    """60s TTL cache reuses snapshot until expired or refresh=True bypasses it."""
    clear_usage_quotas_caches()
    settings = _make_settings(tmp_path)
    out_v1 = "Gemini Models\tWeekly Limit Remaining\t70%\t2026-12-19T21:51:49Z\n"
    out_v2 = "Gemini Models\tWeekly Limit Remaining\t65%\t2026-12-19T21:51:49Z\n"

    calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        assert cmd[1] == "usage"
        assert kwargs.get("timeout") == 10.0
        stdout = out_v1 if calls == 1 else out_v2
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", side_effect=fake_run):
        snap1 = collect_quota_snapshot(settings, refresh=False, now_mono=1000.0)
        assert snap1.status == "ok"
        assert snap1.cached is False
        assert snap1.buckets[0].remaining_pct == 70
        assert calls == 1

        # Within 60s TTL -> cached hit, no second subprocess
        snap2 = collect_quota_snapshot(settings, refresh=False, now_mono=1045.0)
        assert snap2.status == "ok"
        assert snap2.cached is True
        assert snap2.buckets[0].remaining_pct == 70
        assert calls == 1

        # Explicit refresh bypasses TTL
        snap3 = collect_quota_snapshot(settings, refresh=True, now_mono=1050.0)
        assert snap3.status == "ok"
        assert snap3.cached is False
        assert snap3.buckets[0].remaining_pct == 65
        assert calls == 2


def test_quota_snapshot_unavailable_fallbacks(tmp_path: Path) -> None:
    """Missing agy binary, non-zero exit, and timeout degrade cleanly to unavailable."""
    clear_usage_quotas_caches()
    missing_settings = _make_settings(tmp_path)
    missing_settings.agy_bin = str(tmp_path / "does-not-exist-agy")

    snap_missing = collect_quota_snapshot(missing_settings)
    assert snap_missing.status == "unavailable"
    assert snap_missing.buckets == []
    assert snap_missing.error

    settings = _make_settings(tmp_path)
    with patch(
        "nostromo_hq.collectors.usage_quotas.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["agy", "usage"], timeout=10.0),
    ):
        snap_timeout = collect_quota_snapshot(settings, refresh=True)
        assert snap_timeout.status == "unavailable"
        assert "timed out" in (snap_timeout.error or "")

    with patch(
        "nostromo_hq.collectors.usage_quotas.subprocess.run",
        return_value=subprocess.CompletedProcess(["agy", "usage"], 1, stdout="", stderr="auth err"),
    ):
        snap_err = collect_quota_snapshot(settings, refresh=True)
        assert snap_err.status == "unavailable"
        assert "auth err" in (snap_err.error or "")


def test_collect_usage_quotas_crews_pools_window_and_symlink_safety(tmp_path: Path) -> None:
    """Aggregates Crew 1..4 + IDE/Other, rejects symlinks, filters windows, and hydrates active."""
    clear_usage_quotas_caches()
    settings = _make_settings(tmp_path, max_crews_profile="full")
    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()

    # Crew 1: Gemini run 2 hours ago (inside 6h, 24h, 7d)
    t_2h = (now - timedelta(hours=2)).isoformat()
    _write_transcript(
        settings.transcripts_dir,
        "conv-crew1",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Tracked Ticket: `TKT-0101` | Project: `alpha` | Crew: `Crew 1`",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-high",
                "input_tokens": 1000,
                "cache_read_tokens": 4000,
                "output_tokens": 500,
                "created_at": t_2h,
            },
        ],
        mtime=now_ts - 7200,
    )

    # Crew 2: Mixed Gemini + Claude run 10 hours ago (outside 6h, inside 24h & 7d)
    t_10h = (now - timedelta(hours=10)).isoformat()
    _write_transcript(
        settings.transcripts_dir,
        "conv-crew2",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Tracked Ticket: `TKT-0102` | Crew: `Crew 2`",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "claude-sonnet-5-5-medium",
                "input_tokens": 2000,
                "cache_read_tokens": 0,
                "output_tokens": 1000,
                "created_at": t_10h,
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-high",
                "input_tokens": 500,
                "cache_read_tokens": 500,
                "output_tokens": 200,
                "created_at": t_10h,
            },
        ],
        mtime=now_ts - 36000,
    )

    # IDE / Other: Claude/GPT chat 3 days ago (only in 7d window)
    t_3d = (now - timedelta(days=3)).isoformat()
    _write_transcript(
        settings.ide_brain_dir,
        "conv-ide",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Help me debug a query in workspace/beta",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gpt-5.3-codex",
                "input_tokens": 3000,
                "cache_read_tokens": 1000,
                "output_tokens": 400,
                "created_at": t_3d,
            },
        ],
        mtime=now_ts - 3 * 86400,
    )

    # Malicious symlink pointing outside brain dir MUST be ignored
    secret_dir = tmp_path / "outside-secret"
    secret_logs = secret_dir / ".system_generated" / "logs"
    secret_logs.mkdir(parents=True)
    secret_tr = secret_logs / "transcript.jsonl"
    secret_tr.write_text(
        json.dumps(
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Tracked Ticket: `TKT-9999` | Crew: `Crew 3`",
            }
        )
        + "\n"
        + json.dumps(
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-high",
                "input_tokens": 999999,
                "cache_read_tokens": 0,
                "output_tokens": 1,
                "created_at": t_2h,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(secret_tr, (now_ts, now_ts))
    os.symlink(secret_dir, settings.ide_brain_dir / "conv-symlink-escape")

    # Active crew-state entry for Crew 1 + project backfill for TKT-0102
    settings.crew_state_dir.mkdir(parents=True, exist_ok=True)
    fake_pid = os.getpid()
    (settings.procfs_root / str(fake_pid)).mkdir(parents=True, exist_ok=True)
    (settings.crew_state_dir / "TKT-0101.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0101",
                "project": "alpha",
                "crew_id": "Crew 1",
                "status": "running",
                "pid": fake_pid,
                "started_at": t_2h,
            }
        ),
        encoding="utf-8",
    )
    (settings.crew_state_dir / "TKT-0102.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0102",
                "project": "gamma",
                "crew_id": "Crew 2",
                "status": "succeeded",
                "started_at": t_10h,
            }
        ),
        encoding="utf-8",
    )

    mock_proc = subprocess.CompletedProcess(
        ["agy", "usage"],
        0,
        stdout="Gemini Models\tWeekly Limit Remaining\t70%\t2026-12-19T21:51:49Z\n",
        stderr="",
    )

    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", return_value=mock_proc):
        # 24h window: includes Crew 1 + Crew 2, excludes 3d IDE chat and symlink escape
        p24 = collect_usage_quotas(settings, window="24h", now_dt=now, now_mono=2000.0)
        assert p24.status == "ok"
        assert p24.window == "24h"
        assert [c.crew_id for c in p24.crews] == ["Crew 1", "Crew 2", "Crew 3", "Crew 4"]
        by_crew = {c.crew_id: c for c in p24.crews}
        assert by_crew["Crew 1"].active is True
        assert by_crew["Crew 1"].active_ticket_key == "TKT-0101"
        assert by_crew["Crew 1"].primary_pool == "gemini"
        assert by_crew["Crew 1"].total_tokens == 5500
        assert by_crew["Crew 1"].cache_hit_pct == 80.0
        assert by_crew["Crew 2"].primary_pool == "mixed"
        assert by_crew["Crew 2"].total_tokens == 4200
        # Symlinked Crew 3 transcript must be ignored (0 tokens, idle)
        assert by_crew["Crew 3"].total_tokens == 0
        assert by_crew["Crew 3"].primary_pool == "idle"
        assert p24.totals["total_tokens"] == 9700
        assert p24.totals["turns"] == 3
        assert len(p24.top_tickets) == 2
        assert p24.top_tickets[0].ticket_key == "TKT-0101"
        assert p24.top_tickets[1].ticket_key == "TKT-0102"
        assert p24.top_tickets[1].project == "gamma"

        # 6h window: only Crew 1
        p6 = collect_usage_quotas(settings, window="6h", now_dt=now, now_mono=2005.0)
        assert p6.totals["total_tokens"] == 5500
        assert p6.totals["turns"] == 1

        # 7d window: includes IDE / Other as 5th lane
        p7d = collect_usage_quotas(settings, window="7d", now_dt=now, now_mono=2010.0)
        assert [c.crew_id for c in p7d.crews] == [
            "Crew 1",
            "Crew 2",
            "Crew 3",
            "Crew 4",
            "IDE / Other",
        ]
        assert p7d.totals["total_tokens"] == 14100
        pools_by_key = {p.pool: p for p in p7d.pools}
        assert pools_by_key["gemini"].total_tokens == 6700
        assert pools_by_key["claude"].total_tokens == 7400


def test_usage_quotas_api_route_and_query_validation(tmp_path: Path) -> None:
    """GET /api/usage-quotas supports window + refresh_quota and rejects invalid windows."""
    clear_usage_quotas_caches()
    settings = _make_settings(tmp_path, max_crews_profile="balanced")
    app = create_app(settings)
    app.state.crew_manager = CrewManager(settings, proc_root=settings.procfs_root)
    client = TestClient(app)

    mock_proc = subprocess.CompletedProcess(
        ["agy", "usage"],
        0,
        stdout=(
            "Gemini Models\tWeekly Limit Remaining\t80%\t2026-12-19T21:51:49Z\n"
            "Claude and GPT models\tFive Hour Limit Remaining\t95%\n"
        ),
        stderr="",
    )

    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", return_value=mock_proc):
        resp = client.get("/api/usage-quotas?window=24h")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["window"] == "24h"
        assert body["quota"]["status"] == "ok"
        assert len(body["quota"]["buckets"]) == 2
        assert [c["crew_id"] for c in body["crews"]] == ["Crew 1", "Crew 2"]

        resp_refresh = client.get("/api/usage-quotas?window=7d&refresh_quota=true")
        assert resp_refresh.status_code == 200
        assert resp_refresh.json()["window"] == "7d"
        assert resp_refresh.json()["quota"]["cached"] is False

        resp_bad = client.get("/api/usage-quotas?window=99d")
        assert resp_bad.status_code == 422
