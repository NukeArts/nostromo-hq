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
    classify_model_pool,
    clear_usage_quotas_caches,
    collect_quota_snapshot,
    collect_usage_quotas,
    parse_agy_usage_output,
)
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings


def _build_quota_settings(tmp_path: Path, *, max_crews_profile: str = "full") -> DashboardSettings:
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
    return make_settings(
        tmp_path,
        transcripts_dir=tmp_path / "cli-brain",
        codex_sessions_dir=tmp_path / "codex-sessions",
        procfs_root=fake_proc,
        power_profile_file=power_file,
        agy_bin=str(fake_agy),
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
    settings = _build_quota_settings(tmp_path)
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
    missing_settings = _build_quota_settings(tmp_path)
    missing_settings.agy_bin = str(tmp_path / "does-not-exist-agy")

    snap_missing = collect_quota_snapshot(missing_settings)
    assert snap_missing.status == "unavailable"
    assert snap_missing.buckets == []
    assert snap_missing.error

    settings = _build_quota_settings(tmp_path)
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
    settings = _build_quota_settings(tmp_path, max_crews_profile="full")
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
        assert [c.crew_id for c in p24.crews] == [
            "Crew 1",
            "Crew 2",
            "Crew 3",
            "Crew 4",
            "Crew 5",
            "Crew 6",
        ]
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
            "Crew 5",
            "Crew 6",
            "IDE / Other",
        ]
        assert p7d.totals["total_tokens"] == 14100
        pools_by_key = {p.pool: p for p in p7d.pools}
        assert pools_by_key["gemini"].total_tokens == 6700
        assert pools_by_key["claude"].total_tokens == 3000
        assert pools_by_key["openai"].total_tokens == 4400
        by_crew_7d = {c.crew_id: c for c in p7d.crews}
        assert by_crew_7d["IDE / Other"].primary_pool == "openai"


def test_usage_quotas_api_route_and_query_validation(tmp_path: Path) -> None:
    """GET /api/usage-quotas supports window + refresh_quota and rejects invalid windows."""
    clear_usage_quotas_caches()
    settings = _build_quota_settings(tmp_path, max_crews_profile="balanced")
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
        ts = datetime.fromisoformat(body["generated_at"]).timestamp()
        store = app.state.metrics_history
        recorded = store.query_quota_buckets(ts - 1, ts + 30, 60)
        (readings,) = recorded.values()
        assert readings["gemini_weekly"] == 80
        assert readings["claude_5h"] == 95
        assert [c["crew_id"] for c in body["crews"]] == ["Crew 1", "Crew 2", "Crew 3"]

        resp_refresh = client.get("/api/usage-quotas?window=7d&refresh_quota=true")
        assert resp_refresh.status_code == 200
        assert resp_refresh.json()["window"] == "7d"
        assert resp_refresh.json()["quota"]["cached"] is False

        resp_bad = client.get("/api/usage-quotas?window=99d")
        assert resp_bad.status_code == 422


def _write_codex_session(
    root: Path,
    rel_path: str,
    records: list[dict[str, object]],
    *,
    mtime: float | None = None,
) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(rec) for rec in records) + "\n",
        encoding="utf-8",
    )
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_classify_model_pool_three_providers() -> None:
    """Model pool classifier routes Gemini, Claude, and OpenAI Codex models accurately."""
    assert classify_model_pool("gemini-4-neon-high") == "gemini"
    assert classify_model_pool("claude-sonnet-5-5-medium") == "claude"
    assert classify_model_pool("gpt-6.3-astra") == "openai"
    assert classify_model_pool("gpt-5.3-codex") == "openai"
    assert classify_model_pool("o1-preview") == "openai"
    assert classify_model_pool("o3-mini") == "openai"
    assert classify_model_pool("o4-mini") == "openai"
    assert classify_model_pool("codex-mini-latest") == "openai"
    assert classify_model_pool("llama-3.3-70b") == "other"


def test_codex_sessions_dir_from_env(tmp_path: Path, monkeypatch: object) -> None:
    """NOSTROMO_HQ_CODEX_SESSIONS_DIR configures DashboardSettings.codex_sessions_dir."""
    custom_dir = tmp_path / "custom-codex"
    monkeypatch.setenv("NOSTROMO_HQ_CODEX_SESSIONS_DIR", str(custom_dir))  # type: ignore[attr-defined]
    settings = DashboardSettings.from_env()
    assert settings.codex_sessions_dir == custom_dir


def test_codex_session_token_normalization_rate_limits_and_symlink_safety(tmp_path: Path) -> None:
    """Normalizes Codex cached input, merges 6 quota buckets, and rejects symlinks."""
    clear_usage_quotas_caches()
    settings = _build_quota_settings(tmp_path, max_crews_profile="full")
    now = datetime(2026, 12, 14, 12, 10, 0, tzinfo=UTC)
    now_ts = now.timestamp()

    # 1. AGY transcripts: Gemini on Crew 1 + Claude on Crew 2
    t_1h = (now - timedelta(hours=1)).isoformat()
    _write_transcript(
        settings.transcripts_dir,
        "conv-gem",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Tracked Ticket: TKT-0201 | Crew: Crew 1",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-high",
                "input_tokens": 2000,
                "cache_read_tokens": 8000,
                "output_tokens": 1000,
                "created_at": t_1h,
            },
        ],
        mtime=now_ts - 3600,
    )
    _write_transcript(
        settings.transcripts_dir,
        "conv-claude",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "Tracked Ticket: TKT-0202 | Crew: Crew 2",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "claude-sonnet-5-5-medium",
                "input_tokens": 1500,
                "cache_read_tokens": 3500,
                "output_tokens": 500,
                "created_at": t_1h,
            },
        ],
        mtime=now_ts - 3600,
    )

    # 2. Codex session on Crew 3 (exact codex-cli 0.177.4 schema)
    t_codex = "2026-12-14T12:05:50.224Z"
    _write_codex_session(
        settings.codex_sessions_dir,
        "2026/12/14/rollout-crew3.jsonl",
        [
            {
                "timestamp": "2026-12-14T12:05:00Z",
                "type": "turn_context",
                "payload": {
                    "cwd": "/home/agent/.local/share/nostromo-worktrees/nostromo-hq/feat-codex",
                    "model": "gpt-6.3-astra",
                },
            },
            {
                "timestamp": "2026-12-14T12:05:01Z",
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": "Tracked Ticket: TKT-0225 | Crew: Crew 3 — implement feature",
                },
            },
            {
                "timestamp": t_codex,
                "type": "token_usage_record",
                "payload": {
                    "model": "gpt-6.3-astra",
                    "usage": {
                        "input_tokens": 11149,
                        "cached_input_tokens": 9344,
                        "output_tokens": 5,
                        "total_tokens": 11154,
                    },
                },
            },
            {
                "timestamp": "2026-12-14T12:05:50.226Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "limit_id": "codex",
                        "primary": {
                            "used_percent": 35.4,
                            "window_minutes": 300,
                            "resets_at": 1797267634,
                        },
                        "secondary": {
                            "used_percent": 88.2,
                            "window_minutes": 10080,
                            "resets_at": 1797854434,
                        },
                        "plan_type": "plus",
                    },
                },
            },
        ],
        mtime=now_ts - 250,
    )

    # 3. Interactive Codex session (no Crew/Ticket) -> IDE / Other
    _write_codex_session(
        settings.codex_sessions_dir,
        "2026/12/14/rollout-ide.jsonl",
        [
            {
                "timestamp": "2026-12-14T11:30:00Z",
                "type": "response_item",
                "payload": {
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Quick refactor question"}],
                },
            },
            {
                "timestamp": "2026-12-14T11:30:05Z",
                "type": "token_usage_record",
                "payload": {
                    "model": "o3-mini",
                    "usage": {
                        "input_tokens": 1000,
                        "cached_input_tokens": 200,
                        "output_tokens": 300,
                        "total_tokens": 1300,
                    },
                },
            },
        ],
        mtime=now_ts - 2400,
    )

    # 4. Symlink escape inside codex_sessions_dir MUST be ignored (both tokens and rate_limits)
    outside_codex = tmp_path / "outside-codex.jsonl"
    outside_codex.write_text(
        json.dumps(
            {
                "timestamp": "2026-12-14T12:09:00Z",
                "type": "token_usage_record",
                "payload": {
                    "model": "gpt-6.3-astra",
                    "usage": {
                        "input_tokens": 999999,
                        "cached_input_tokens": 0,
                        "output_tokens": 1,
                        "total_tokens": 1000000,
                    },
                },
            }
        )
        + "\n"
        + json.dumps(
            {
                "timestamp": "2026-12-14T12:09:59Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "primary": {
                            "used_percent": 99.0,
                            "window_minutes": 300,
                            "resets_at": 1797267634,
                        },
                        "plan_type": "enterprise",
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.utime(outside_codex, (now_ts, now_ts))
    os.symlink(outside_codex, settings.codex_sessions_dir / "2026/12/14/evil-symlink.jsonl")

    agy_stdout = (
        "Gemini Models\tWeekly Limit Remaining\t70%\t2026-12-19T21:51:49Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t82%\t2026-12-14T12:40:55Z\n"
        "Claude and GPT models\tWeekly Limit Remaining\t96%\t2026-12-21T11:25:04Z\n"
        "Claude and GPT models\tFive Hour Limit Remaining\t91%\t2026-12-14T16:25:04Z\n"
    )
    mock_proc = subprocess.CompletedProcess(["agy", "usage"], 0, stdout=agy_stdout, stderr="")

    with patch("nostromo_hq.collectors.usage_quotas.subprocess.run", return_value=mock_proc):
        payload = collect_usage_quotas(settings, window="24h", now_dt=now, now_mono=3000.0)

    # All 6 buckets present: 2 Gemini + 2 Claude + 2 OpenAI Codex (Plus)
    assert payload.quota.status == "ok"
    assert len(payload.quota.buckets) == 6
    codex_buckets = [b for b in payload.quota.buckets if "OpenAI Codex" in b.provider_group]
    assert len(codex_buckets) == 2
    assert codex_buckets[0].provider_group == "OpenAI Codex (Plus)"
    assert codex_buckets[0].window_label == "Weekly Limit Remaining"
    assert codex_buckets[0].used_pct == 88
    assert codex_buckets[0].remaining_pct == 12
    assert codex_buckets[0].severity == "danger"
    assert codex_buckets[0].resets_at == "2026-12-21T12:00:34Z"

    assert codex_buckets[1].provider_group == "OpenAI Codex (Plus)"
    assert codex_buckets[1].window_label == "Five Hour Limit Remaining"
    assert codex_buckets[1].used_pct == 35
    assert codex_buckets[1].remaining_pct == 65
    assert codex_buckets[1].severity == "ok"
    assert codex_buckets[1].resets_at == "2026-12-14T17:00:34Z"

    # Normalized token accounting parity on Crew 3
    by_crew = {c.crew_id: c for c in payload.crews}
    c3 = by_crew["Crew 3"]
    assert c3.primary_pool == "openai"
    assert c3.input_tokens == 1805
    assert c3.cache_read_tokens == 9344
    assert c3.output_tokens == 5
    assert c3.total_tokens == 11154
    assert c3.cache_hit_pct == 83.8

    # IDE / Other got interactive Codex session
    ide = by_crew["IDE / Other"]
    assert ide.primary_pool == "openai"
    assert ide.input_tokens == 800
    assert ide.cache_read_tokens == 200
    assert ide.output_tokens == 300
    assert ide.total_tokens == 1300

    # Top ticket TKT-0225 attributed with project from turn_context.cwd
    by_tkt = {t.ticket_key: t for t in payload.top_tickets}
    assert by_tkt["TKT-0225"].crew_id == "Crew 3"
    assert by_tkt["TKT-0225"].project == "nostromo-hq"
    assert by_tkt["TKT-0225"].total_tokens == 11154

    # 3-pool split (Gemini + Claude + OpenAI Codex)
    pools = {p.pool: p for p in payload.pools}
    assert pools["gemini"].label == "Gemini"
    assert pools["gemini"].total_tokens == 11000
    assert pools["claude"].label == "Claude"
    assert pools["claude"].total_tokens == 5500
    assert pools["openai"].label == "OpenAI Codex"
    assert pools["openai"].total_tokens == 12454

    # Even when agy CLI is unavailable, Codex quota buckets still render with status="ok"
    clear_usage_quotas_caches()
    settings.agy_bin = str(tmp_path / "missing-agy-binary")
    payload_no_agy = collect_usage_quotas(settings, window="24h", now_dt=now, now_mono=3100.0)
    assert payload_no_agy.quota.status == "ok"
    assert len(payload_no_agy.quota.buckets) == 2
    assert all(b.provider_group == "OpenAI Codex (Plus)" for b in payload_no_agy.quota.buckets)
