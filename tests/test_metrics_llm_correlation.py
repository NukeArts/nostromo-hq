"""Deterministic unit tests for Health History Report LLM correlation (TKT-0306)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_llm_correlation import (
    OTHER_MODEL_LABEL,
    TOP_MODELS_LIMIT,
    collect_metrics_llm_correlation,
)
from nostromo_hq.collectors.usage_quotas_codex import clear_codex_usage_cache
from nostromo_hq.collectors.usage_quotas_transcripts import clear_transcript_usage_cache
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    CpuMetrics,
    DiskMetrics,
    HardwareHealthSnapshot,
    MemoryMetrics,
    MetricsHistoryWindow,
    MetricsPayload,
    NicThroughput,
    PsiMetric,
)
from nostromo_hq.static_assets import read_bundled_css, read_bundled_js
from tests._test_helpers import make_settings

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sample(load: float, mem: float, temp: float | None = 55.0) -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="host-pulse",
        cpu=CpuMetrics(
            load_1m=load,
            load_5m=load,
            load_15m=load,
            running_tasks=2,
            total_tasks=300,
            cpu_count=6,
        ),
        memory=MemoryMetrics(
            total_bytes=16 * 1024**3,
            used_bytes=int(16 * 1024**3 * (mem / 100.0)),
            available_bytes=10 * 1024**3,
            free_bytes=4 * 1024**3,
            used_percent=mem,
        ),
        disk=DiskMetrics(
            mount="/",
            total_bytes=500 * 1024**3,
            used_bytes=10 * 1024**3,
            free_bytes=490 * 1024**3,
            used_percent=2.0,
        ),
        cgroup=CgroupMetrics(
            available=True,
            memory_current_bytes=2 * 1024**3,
            memory_max_bytes=12 * 1024**3,
            memory_used_percent=16.7,
            memory_working_percent=14.0,
        ),
        hardware=HardwareHealthSnapshot(
            cpu_temp_c=temp,
            nvme_temp_c=40.0,
            swap_used_mib=8.0,
            swap_total_mib=8192.0,
            psi_cpu=PsiMetric(avg10=1.2, avg60=0.8),
            psi_memory=PsiMetric(avg10=0.0, avg60=0.0),
            psi_io=PsiMetric(avg10=0.4, avg60=0.2),
            nic=NicThroughput(interface="eno1", rx_kbps=40.0, tx_kbps=15.0),
        ),
    )


def _write_transcript(
    brain_root: Path,
    conv_id: str,
    events: list[tuple[float, str, int, int, int]],
    *,
    mtime: float,
) -> Path:
    logs_dir = brain_root / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    lines = [
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "created_at": _iso_utc(ts),
                "model": model,
                "input_tokens": inp,
                "cache_read_tokens": cache,
                "output_tokens": out,
            }
        )
        for ts, model, inp, cache, out in events
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _write_codex_session(
    codex_dir: Path,
    filename: str,
    events: list[tuple[float, str, int, int, int]],
    *,
    mtime: float,
) -> Path:
    codex_dir.mkdir(parents=True, exist_ok=True)
    path = codex_dir / filename
    lines = [
        json.dumps(
            {
                "type": "token_usage_record",
                "timestamp": _iso_utc(ts),
                "payload": {
                    "model": model,
                    "usage": {
                        "input_tokens": inp + cache,
                        "cached_input_tokens": cache,
                        "output_tokens": out,
                    },
                },
            }
        )
        for ts, model, inp, cache, out in events
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _isolated_llm_settings(tmp_path: Path) -> DashboardSettings:
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex_sessions"
    brain_dir.mkdir(parents=True, exist_ok=True)
    codex_dir.mkdir(parents=True, exist_ok=True)
    return make_settings(
        tmp_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=brain_dir,
        codex_sessions_dir=codex_dir,
    )


@pytest.fixture(autouse=True)
def _reset_caches() -> None:
    clear_transcript_usage_cache()
    clear_codex_usage_cache()


def test_llm_correlation_aligns_buckets_and_aggregates_providers(tmp_path: Path) -> None:
    settings = _isolated_llm_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    now_ts = 1_765_000_000.0

    # Record 3 host metric points spaced 600s apart inside 1h window
    t0, t1, t2 = now_ts - 1800.0, now_ts - 1200.0, now_ts - 600.0
    store.record(_sample(1.2, 35.0, 52.0), now_ts=t0, force=True)
    store.record(_sample(3.8, 58.0, 76.0), now_ts=t1, force=True)
    store.record(_sample(2.0, 42.0, 60.0), now_ts=t2, force=True)

    assert store.record_quota_snapshot({"gemini_5h": 18}, now_ts=t0, force=True)
    assert store.record_quota_snapshot(
        {"gemini_5h": 12, "codex_weekly": 81}, now_ts=t0 + 1, force=True
    )
    assert store.record_quota_snapshot({"gemini_5h": 100}, now_ts=t2, force=True)

    # Write Gemini + Claude transcript events and an OpenAI Codex session event
    _write_transcript(
        settings.transcripts_dir,
        "conv-a",
        [
            (t0 + 10.0, "gemini-2.5-pro", 1000, 500, 300),
            (t1 + 5.0, "claude-sonnet-4-5", 2000, 1000, 500),
        ],
        mtime=now_ts - 10.0,
    )
    _write_codex_session(
        settings.codex_sessions_dir,
        "rollout-1.jsonl",
        [
            (t1 + 19.0, "gpt-5-codex", 1500, 200, 400),
        ],
        mtime=now_ts - 5.0,
    )

    history = store.query("1h", now_ts=now_ts)
    payload = collect_metrics_llm_correlation(settings, store, window="1h", now_ts=now_ts)

    assert len(payload.buckets) == len(history.points) == 3
    assert [b.ts for b in payload.buckets] == [p.ts for p in history.points]
    assert [b.gemini_5h for b in payload.buckets] == [12, None, 100]
    assert [b.openai_weekly for b in payload.buckets] == [81, None, None]
    assert payload.resolution_sec == history.resolution_sec
    assert payload.total_turns == 3
    assert payload.total_tokens == (1800 + 3500 + 2100)
    assert payload.total_output_tokens == (300 + 500 + 400)

    # Bucket 0: Gemini only
    b0 = payload.buckets[0]
    assert b0.turns == 1
    assert b0.by_provider["gemini"].turns == 1
    assert b0.by_provider["gemini"].total_tokens == 1800
    assert b0.by_provider["claude"].turns == 0
    assert b0.by_provider["openai"].turns == 0

    # Bucket 1: Claude + OpenAI Codex
    b1 = payload.buckets[1]
    assert b1.turns == 2
    assert b1.by_provider["claude"].total_tokens == 3500
    assert b1.by_provider["openai"].total_tokens == 2100

    # Bucket 2: idle
    b2 = payload.buckets[2]
    assert b2.turns == 0
    assert b2.total_tokens == 0

    # Models sorted by total_tokens descending and shares sum to 100.0
    assert [m.model for m in payload.models] == [
        "claude-sonnet-4-5",
        "gpt-5-codex",
        "gemini-2.5-pro",
    ]
    assert [m.provider for m in payload.models] == ["claude", "openai", "gemini"]
    assert sum(m.share_pct for m in payload.models) == pytest.approx(100.0)


def test_llm_correlation_rolls_up_more_than_five_models_into_other(tmp_path: Path) -> None:
    settings = _isolated_llm_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    now_ts = 1_765_010_000.0

    t0, t1 = now_ts - 600.0, now_ts - 120.0
    store.record(_sample(1.5, 40.0, 58.0), now_ts=t0, force=True)
    store.record(_sample(2.5, 45.0, 64.0), now_ts=t1, force=True)

    # 7 distinct models -> top 5 kept + 2 rolled into Other
    model_events = [
        (t0 + 1.0, "gemini-2.5-pro", 7000, 0, 1000),
        (t0 + 2.0, "claude-opus-4", 6000, 0, 1000),
        (t0 + 3.0, "gpt-5-codex", 5000, 0, 1000),
        (t1 + 1.0, "gemini-2.5-flash", 4000, 0, 500),
        (t1 + 2.0, "claude-sonnet-4-5", 3000, 0, 500),
        (t1 + 3.0, "gemini-2.0-flash", 1000, 0, 200),
        (t1 + 4.0, "custom-local-llm", 800, 0, 100),
    ]
    _write_transcript(settings.transcripts_dir, "conv-many", model_events, mtime=now_ts - 5.0)

    payload = collect_metrics_llm_correlation(settings, store, window="1h", now_ts=now_ts)
    assert len(payload.models) == TOP_MODELS_LIMIT + 1
    assert payload.models[-1].model == OTHER_MODEL_LABEL
    assert payload.models[-1].is_other is True
    assert payload.models[-1].turns == 2
    assert payload.models[-1].total_tokens == (1200 + 900)
    assert sum(m.share_pct for m in payload.models) == pytest.approx(100.0)

    # Bucket 1 by_model should have rolled the 2 overflow models into "Other"
    b1_models = payload.buckets[1].by_model
    assert OTHER_MODEL_LABEL in b1_models
    assert b1_models[OTHER_MODEL_LABEL].turns == 2
    assert "gemini-2.0-flash" not in b1_models
    assert "custom-local-llm" not in b1_models


def test_llm_correlation_empty_history_and_zero_turn_window(tmp_path: Path) -> None:
    settings = _isolated_llm_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    now_ts = 1_765_020_000.0

    # Case 1: completely empty metrics history
    empty_payload = collect_metrics_llm_correlation(settings, store, window="24h", now_ts=now_ts)
    assert empty_payload.buckets == []
    assert empty_payload.models == []
    assert empty_payload.total_turns == 0
    assert empty_payload.total_tokens == 0

    # Case 2: metrics history present (including null cpu_temp_c), 0 LLM turns
    store.record(_sample(1.0, 30.0, None), now_ts=now_ts - 300.0, force=True)
    store.record(_sample(2.0, 35.0, 58.0), now_ts=now_ts - 60.0, force=True)

    zero_llm = collect_metrics_llm_correlation(settings, store, window="15m", now_ts=now_ts)
    assert len(zero_llm.buckets) == 2
    assert zero_llm.total_turns == 0
    assert zero_llm.total_tokens == 0
    assert zero_llm.models == []
    assert all(b.turns == 0 and b.total_tokens == 0 for b in zero_llm.buckets)


@pytest.mark.parametrize("window", ["15m", "1h", "6h", "24h", "7d"])
def test_api_metrics_llm_correlation_all_windows_and_422(
    tmp_path: Path,
    window: MetricsHistoryWindow,
) -> None:
    settings = _isolated_llm_settings(tmp_path)
    app = create_app(settings)
    store: MetricsHistoryStore = app.state.metrics_history
    now_ts = int(datetime.now(tz=UTC).timestamp())

    store.record(_sample(1.4, 41.0, 56.0), now_ts=now_ts - 180.0, force=True)
    store.record(_sample(2.6, 52.0, 68.0), now_ts=now_ts - 60.0, force=True)
    _write_transcript(
        settings.transcripts_dir,
        "conv-api",
        [(now_ts - 60, "gemini-2.5-pro", 500, 100, 200)],
        mtime=now_ts - 10.0,
    )

    client = TestClient(app)
    resp = client.get(f"/api/metrics/llm-correlation?window={window}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["window"] == window
    assert body["total_turns"] == 1
    assert body["total_tokens"] == 800
    assert len(body["buckets"]) == 2
    assert len(body["models"]) == 1
    for provider in ("gemini", "claude", "openai"):
        for period in ("5h", "weekly"):
            assert body["buckets"][0][f"{provider}_{period}"] is None
    assert body["models"][0]["model"] == "gemini-2.5-pro"
    assert body["models"][0]["share_pct"] == pytest.approx(100.0)


def test_api_metrics_llm_correlation_rejects_invalid_window(tmp_path: Path) -> None:
    settings = _isolated_llm_settings(tmp_path)
    app = create_app(settings)
    client = TestClient(app)
    resp = client.get("/api/metrics/llm-correlation?window=99d")
    assert resp.status_code == 422


def test_frontend_bundle_includes_llm_charts_and_design_tokens(tmp_path: Path) -> None:
    js_bundle = read_bundled_js(STATIC_DIR)
    css_bundle = read_bundled_css(STATIC_DIR)

    # JS contract checks
    assert "/api/metrics/llm-correlation?window=" in js_bundle
    assert "buildMetricsLlmChartsSection" in js_bundle
    assert "LLM Activity vs. Local Spikes" in js_bundle
    assert "Active Models Timeline" in js_bundle
    assert "No Cloud LLM activity in this window" in js_bundle
    assert "setCustomTooltip" in js_bundle

    # CSS dual-theme tokens, concentric radii, mobile touch targets, zero nested scroll traps
    assert "--llm-prov-gemini:" in css_bundle
    assert "--llm-prov-openai:" in css_bundle
    assert "--llm-prov-claude:" in css_bundle
    assert "--llm-overlay-cpu:" in css_bundle
    assert "--llm-overlay-temp:" in css_bundle
    assert ".metrics-llm-switch-btn" in css_bundle
    assert "min-height: 34px;" in css_bundle

    llm_css = (STATIC_DIR / "css" / "metrics-report-llm.css").read_text(encoding="utf-8")
    assert "999px" not in llm_css
    assert "overflow-y: auto" not in llm_css

    # Validate assembled JS syntax with node --check when available
    node_bin = shutil.which("node")
    if node_bin:
        bundle_path = tmp_path / "app.js"
        bundle_path.write_text(js_bundle, encoding="utf-8")
        proc = subprocess.run(
            [node_bin, "--check", str(bundle_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"JS syntax check failed: {proc.stderr}"
