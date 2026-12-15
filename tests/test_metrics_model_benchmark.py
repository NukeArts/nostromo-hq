"""Deterministic unit tests for Health History Report Model Performance Scorecard (TKT-0307)."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_model_benchmark import collect_metrics_model_benchmark
from nostromo_hq.collectors.usage_quotas_codex import clear_codex_usage_cache
from nostromo_hq.collectors.usage_quotas_transcripts import clear_transcript_usage_cache
from nostromo_hq.models import (
    CgroupMetrics,
    CpuMetrics,
    DiskMetrics,
    HardwareHealthSnapshot,
    MemoryMetrics,
    MetricsPayload,
    NicThroughput,
    PsiMetric,
)
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_bundled_css,
    read_bundled_js,
)
from tests._test_helpers import find_node_binary, make_settings

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sample(load: float, temp: float | None = 60.0) -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="host-pulse",
        cpu=CpuMetrics(
            load_1m=load,
            load_5m=load,
            load_15m=load,
            running_tasks=2,
            total_tasks=200,
            cpu_count=6,
        ),
        memory=MemoryMetrics(
            total_bytes=16 * 1024**3,
            used_bytes=8 * 1024**3,
            available_bytes=8 * 1024**3,
            free_bytes=4 * 1024**3,
            used_percent=50.0,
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
            psi_cpu=PsiMetric(avg10=1.0, avg60=0.8),
            psi_memory=PsiMetric(avg10=0.0, avg60=0.0),
            psi_io=PsiMetric(avg10=0.2, avg60=0.1),
            nic=NicThroughput(interface="eno1", rx_kbps=20.0, tx_kbps=10.0),
        ),
    )


def _write_timeline(path: Path, records: list[dict[str, Any] | str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_transcript(
    brain_root: Path,
    conv_id: str,
    ticket_key: str,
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
                "step_index": 0,
                "type": "USER_INPUT",
                "content": f"Tracked Ticket: {ticket_key} | Crew: Crew 1",
                "created_at": _iso_utc(events[0][0] - 1.0 if events else mtime),
            }
        )
    ]
    for ts, model, inp, cache, out in events:
        lines.append(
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
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _write_codex_session(
    codex_dir: Path,
    filename: str,
    ticket_key: str,
    model: str,
    events: list[tuple[float, int, int, int]],
    *,
    mtime: float,
) -> Path:
    codex_dir.mkdir(parents=True, exist_ok=True)
    path = codex_dir / filename
    lines = [
        json.dumps(
            {
                "type": "session_meta",
                "timestamp": _iso_utc(events[0][0] - 2.0 if events else mtime),
                "payload": {"id": filename, "cwd": f"/tmp/worktrees/proj/{ticket_key}"},
            }
        ),
        json.dumps(
            {
                "type": "event_msg",
                "timestamp": _iso_utc(events[0][0] - 1.5 if events else mtime),
                "payload": {"type": "user_message", "message": f"Tracked Ticket: {ticket_key}"},
            }
        ),
        json.dumps(
            {
                "type": "turn_context",
                "timestamp": _iso_utc(events[0][0] - 1.0 if events else mtime),
                "payload": {"model": model},
            }
        ),
    ]
    for ts, inp, cache, out in events:
        lines.append(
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
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def _reset_caches() -> None:
    clear_transcript_usage_cache()
    clear_codex_usage_cache()


def test_empty_and_malformed_timeline_returns_clean_empty_payload(tmp_path: Path) -> None:
    now_ts = 1_760_000_000.0
    timeline_path = tmp_path / "crew-timeline.jsonl"
    _write_timeline(
        timeline_path,
        [
            "{not-valid-json",
            json.dumps(["a-list-not-dict"]),
            {"stage": "DEV-C1", "started_at": _iso_utc(now_ts - 100)},  # missing finished_at
            {
                "stage": "DEV-C1",
                "started_at": _iso_utc(now_ts - 50),
                "finished_at": _iso_utc(now_ts - 100),  # inverted
                "model": "gemini-4-neon-medium",
            },
            {
                "stage": "DEV-C1",
                "started_at": _iso_utc(now_ts - 90_000),  # outside 24h window
                "finished_at": _iso_utc(now_ts - 89_500),
                "model": "gemini-4-neon-medium",
            },
        ],
    )
    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")

    payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="all", now_ts=now_ts
    )
    assert payload.window == "24h"
    assert payload.role == "all"
    assert payload.total_stage_runs == 0
    assert payload.models == []


def test_fallback_attribution_transcript_and_codex_without_double_counting(tmp_path: Path) -> None:
    now_ts = 1_760_000_000.0
    t0 = now_ts - 1000.0
    timeline_path = tmp_path / "crew-timeline.jsonl"
    brain_dir = tmp_path / "brain"
    codex_dir = tmp_path / "codex"

    # Two historical spans missing `model` (one Gemini via transcript, one OpenAI via Codex),
    # plus an overlapping explicit Claude span on the same ticket to verify zero double-counting.
    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-0101",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(t0),
                "finished_at": _iso_utc(t0 + 120),
                "outcome": "ok",
            },
            {
                "ticket_key": "TKT-0101",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + 100),
                "finished_at": _iso_utc(t0 + 220),
                "outcome": "ok",
                "model": "claude-sonnet-4-6",
            },
            {
                "ticket_key": "TKT-0102",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(t0 + 300),
                "finished_at": _iso_utc(t0 + 420),
                "outcome": "ok",
            },
        ],
    )
    _write_transcript(
        brain_dir,
        "conv-1",
        "TKT-0101",
        [
            (t0 + 30, "gemini-4-neon-medium", 1000, 3000, 500),
            (t0 + 80, "gemini-4-neon-medium", 500, 1500, 500),
            (t0 + 110, "claude-sonnet-4-6", 400, 600, 200),
        ],
        mtime=now_ts,
    )
    _write_codex_session(
        codex_dir,
        "codex-1.jsonl",
        "TKT-0102",
        "gpt-5.3-codex",
        [
            (t0 + 340, 2000, 6000, 1000),
        ],
        mtime=now_ts,
    )

    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=codex_dir,
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")
    payload = collect_metrics_model_benchmark(
        settings,
        store,
        window="24h",
        role="all",
        now_ts=now_ts,
        brain_dirs=[brain_dir],
    )

    assert payload.total_stage_runs == 3
    assert payload.attributed_stage_runs == 3
    assert payload.fallback_attributed_runs == 2

    by_model = {m.model: m for m in payload.models}
    assert set(by_model.keys()) == {"gemini-4-neon-medium", "claude-sonnet-4-6", "gpt-5.3-codex"}

    gem = by_model["gemini-4-neon-medium"]
    assert gem.provider == "gemini"
    assert gem.turns == 2
    assert gem.total_tokens == 7000
    assert gem.cache_hit_pct == 75.0
    assert gem.avg_tokens_per_turn == 3500.0

    cld = by_model["claude-sonnet-4-6"]
    assert cld.provider == "claude"
    assert cld.turns == 1
    assert cld.total_tokens == 1200

    cdx = by_model["gpt-5.3-codex"]
    assert cdx.provider == "openai"
    assert cdx.turns == 1
    assert cdx.total_tokens == 9000
    assert cdx.cache_hit_pct == 75.0


def test_first_pass_pct_bounces_low_sample_and_top_performer_guards(tmp_path: Path) -> None:
    now_ts = 1_760_000_000.0
    t0 = now_ts - 3600.0
    timeline_path = tmp_path / "crew-timeline.jsonl"

    # Model A (gemini): 3 runs on TKT-1..3 — all ok, no bounces, 100s each -> Top Performer
    # Model B (openai): 3 runs on TKT-4..6 — TKT-5 bounces to DEV-C2 -> first_pass 66.7%
    # Model C (claude): 2 runs on TKT-7..8 — faster, but n=2 -> low_sample, NOT top_performer
    records = [
        {
            "ticket_key": "TKT-1",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0),
            "finished_at": _iso_utc(t0 + 100),
            "outcome": "ok",
            "model": "gemini-4-neon-medium",
        },
        {
            "ticket_key": "TKT-2",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 110),
            "finished_at": _iso_utc(t0 + 210),
            "outcome": "ok",
            "model": "gemini-4-neon-medium",
        },
        {
            "ticket_key": "TKT-3",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 220),
            "finished_at": _iso_utc(t0 + 320),
            "outcome": "ok",
            "model": "gemini-4-neon-medium",
        },
        {
            "ticket_key": "TKT-4",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 400),
            "finished_at": _iso_utc(t0 + 520),
            "outcome": "ok",
            "model": "gpt-5.3-codex",
        },
        {
            "ticket_key": "TKT-5",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 530),
            "finished_at": _iso_utc(t0 + 650),
            "outcome": "ok",
            "model": "gpt-5.3-codex",
        },
        {
            "ticket_key": "TKT-5",
            "stage": "DEV-C2",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 660),
            "finished_at": _iso_utc(t0 + 780),
            "outcome": "failed",
            "model": "gpt-5.3-codex",
        },
        {
            "ticket_key": "TKT-6",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 790),
            "finished_at": _iso_utc(t0 + 910),
            "outcome": "ok",
            "model": "gpt-5.3-codex",
        },
        {
            "ticket_key": "TKT-7",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 1000),
            "finished_at": _iso_utc(t0 + 1010),
            "outcome": "ok",
            "model": "claude-sonnet-4-6",
        },
        {
            "ticket_key": "TKT-8",
            "stage": "DEV-C1",
            "roles": ["dev"],
            "started_at": _iso_utc(t0 + 1020),
            "finished_at": _iso_utc(t0 + 1030),
            "outcome": "ok",
            "model": "claude-sonnet-4-6",
        },
    ]
    _write_timeline(timeline_path, records)

    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")
    payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="dev", now_ts=now_ts
    )

    by_model = {m.model: m for m in payload.models}
    assert by_model["gemini-4-neon-medium"].top_performer is True
    assert by_model["gemini-4-neon-medium"].low_sample is False
    assert by_model["gemini-4-neon-medium"].first_pass_pct == 100.0
    assert by_model["gemini-4-neon-medium"].stage_success_pct == 100.0

    assert by_model["gpt-5.3-codex"].top_performer is False
    assert by_model["gpt-5.3-codex"].low_sample is False
    assert by_model["gpt-5.3-codex"].stage_runs == 4
    assert by_model["gpt-5.3-codex"].stage_success_pct == 75.0
    assert by_model["gpt-5.3-codex"].distinct_tickets == 3
    assert by_model["gpt-5.3-codex"].first_pass_tickets == 2
    assert by_model["gpt-5.3-codex"].first_pass_pct == 66.7

    assert by_model["claude-sonnet-4-6"].low_sample is True
    assert by_model["claude-sonnet-4-6"].top_performer is False
    assert sum(1 for m in payload.models if m.top_performer) == 1


def test_all_low_sample_and_exact_tie_break_determinism(tmp_path: Path) -> None:
    now_ts = 1_760_000_000.0
    t0 = now_ts - 2000.0
    timeline_path = tmp_path / "crew-timeline.jsonl"

    # First verify: when ALL models have n < 3, none is crowned top_performer.
    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-1",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0),
                "finished_at": _iso_utc(t0 + 60),
                "outcome": "ok",
                "model": "gemini-4-neon-medium",
            },
            {
                "ticket_key": "TKT-2",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + 70),
                "finished_at": _iso_utc(t0 + 130),
                "outcome": "ok",
                "model": "claude-sonnet-4-6",
            },
        ],
    )
    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")
    low_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="qa", now_ts=now_ts
    )
    assert all(m.low_sample for m in low_payload.models)
    assert not any(m.top_performer for m in low_payload.models)

    # Exact tie-break between two identical n=3 models: alphabetical model name wins.
    tie_records = []
    for i in range(3):
        tie_records.append(
            {
                "ticket_key": f"TKT-1{i}",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + i * 100),
                "finished_at": _iso_utc(t0 + i * 100 + 50),
                "outcome": "ok",
                "model": "gemini-4-neon-medium",
            }
        )
        tie_records.append(
            {
                "ticket_key": f"TKT-2{i}",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + i * 100),
                "finished_at": _iso_utc(t0 + i * 100 + 50),
                "outcome": "ok",
                "model": "claude-sonnet-4-6",
            }
        )
    _write_timeline(timeline_path, tie_records)
    tie_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="qa", now_ts=now_ts
    )
    winners = [m for m in tie_payload.models if m.top_performer]
    assert len(winners) == 1
    assert winners[0].model == "claude-sonnet-4-6"


def test_role_filtering_and_overlapping_host_metrics_correlation(tmp_path: Path) -> None:
    now_ts = 1_760_000_000.0
    t0 = now_ts - 1800.0
    timeline_path = tmp_path / "crew-timeline.jsonl"

    # Two overlapping concurrent UI spans for gemini (t0..t0+120 and t0+60..t0+180)
    # plus a QA span for openai outside host samples -> nullable cpu/temp.
    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-10",
                "stage": "UI-DESIGNER",
                "roles": ["ui-designer"],
                "started_at": _iso_utc(t0),
                "finished_at": _iso_utc(t0 + 120),
                "outcome": "ok",
                "model": "gemini-4-neon-medium",
            },
            {
                "ticket_key": "TKT-11",
                "stage": "UI-GRADER-C1",
                "roles": ["ui-grader"],
                "started_at": _iso_utc(t0 + 60),
                "finished_at": _iso_utc(t0 + 180),
                "outcome": "ok",
                "model": "gemini-4-neon-medium",
            },
            {
                "ticket_key": "TKT-12",
                "stage": "QA-C1",
                "roles": ["qa"],
                "started_at": _iso_utc(t0 + 500),
                "finished_at": _iso_utc(t0 + 600),
                "outcome": "ok",
                "model": "gpt-5.3-codex",
            },
        ],
    )

    store = MetricsHistoryStore(tmp_path / "metrics.db")
    # 3 samples inside [t0, t0+180] with 6 cores: loads 3.0 (50%), 6.0 (100% in overlap!), 3.0 (50%)
    # Without interval merging, load 6.0 at t0+90 would be counted twice (avg 75%);
    # With interval merging, average of [50, 100, 50] is 66.7%.
    store.record(_sample(3.0, temp=58.0), now_ts=t0 + 30, force=True)
    store.record(_sample(6.0, temp=74.5), now_ts=t0 + 90, force=True)
    store.record(_sample(3.0, temp=62.0), now_ts=t0 + 150, force=True)

    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )

    ui_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="ui", now_ts=now_ts, cpu_count=6
    )
    assert len(ui_payload.models) == 1
    gem = ui_payload.models[0]
    assert gem.stage_runs == 2
    assert gem.avg_cpu_pct == 66.7
    assert gem.peak_temp_c == 74.5

    qa_payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="qa", now_ts=now_ts, cpu_count=6
    )
    assert len(qa_payload.models) == 1
    assert qa_payload.models[0].model == "gpt-5.3-codex"
    assert qa_payload.models[0].avg_cpu_pct is None
    assert qa_payload.models[0].peak_temp_c is None


def test_http_endpoint_all_windows_roles_and_validation(tmp_path: Path) -> None:
    timeline_path = tmp_path / "crew-timeline.jsonl"
    now_ts = datetime.now(tz=UTC).timestamp()
    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-0307",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(now_ts - 120),
                "finished_at": _iso_utc(now_ts - 60),
                "outcome": "ok",
                "model": "gemini-4-neon-medium",
            }
        ],
    )
    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=tmp_path / "brain",
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    app = create_app(settings)
    client = TestClient(app)

    for win in ("15m", "1h", "6h", "24h", "7d"):
        for role in ("all", "dev", "qa", "ui"):
            resp = client.get(f"/api/metrics/model-benchmark?window={win}&role={role}")
            assert resp.status_code == 200
            body = resp.json()
            assert body["window"] == win
            assert body["role"] == role
            assert isinstance(body["models"], list)

    assert client.get("/api/metrics/model-benchmark?window=99d").status_code == 422
    assert client.get("/api/metrics/model-benchmark?role=boss").status_code == 422


def test_static_assets_contract_and_js_syntax() -> None:
    assert "metrics-report-benchmark.css" in CSS_BUNDLE_ORDER
    assert "metrics-report-benchmark.js" in JS_BUNDLE_ORDER
    assert CSS_BUNDLE_ORDER.index("metrics-report-llm.css") < CSS_BUNDLE_ORDER.index(
        "metrics-report-benchmark.css"
    )
    assert JS_BUNDLE_ORDER.index("metrics-report-llm.js") < JS_BUNDLE_ORDER.index(
        "metrics-report-benchmark.js"
    )

    js_text = (STATIC_DIR / "js" / "metrics-report-benchmark.js").read_text(encoding="utf-8")
    css_text = (STATIC_DIR / "css" / "metrics-report-benchmark.css").read_text(encoding="utf-8")
    assert len(js_text.splitlines()) <= 600
    assert len(css_text.splitlines()) <= 600
    assert "setCustomTooltip" in js_text
    assert 'setAttribute("title"' not in js_text
    assert "tabular-nums" in css_text
    assert "@media (max-width: 760px)" in css_text
    assert "overflow-y: auto" not in css_text

    bundled_js = read_bundled_js(STATIC_DIR)
    bundled_css = read_bundled_css(STATIC_DIR)
    assert "buildMetricsModelBenchmarkSection" in bundled_js
    assert ".metrics-bench-card" in bundled_css

    node_bin = find_node_binary()
    if node_bin:
        res = subprocess.run(
            [str(node_bin), "--check", "-"],
            input=bundled_js,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert res.returncode == 0, f"Bundled JS syntax error: {res.stderr}"


def test_frontend_scorecard_role_toggle_stale_race_and_badges() -> None:
    node_bin = find_node_binary()
    if not node_bin:
        pytest.skip("Node.js runtime not available")

    bench_js = (STATIC_DIR / "js" / "metrics-report-benchmark.js").read_text(encoding="utf-8")
    harness = """
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');

class FakeEl {
  constructor(tag, cls = '', text = '') {
    this.tagName = tag.toUpperCase();
    this.className = cls || '';
    this.textContent = text === undefined || text === null ? '' : String(text);
    this.children = [];
    this.attrs = {};
    this.listeners = {};
    this.style = {};
    this.offsetHeight = 180;
    this.classList = {
      add: (c) => {
        if (!this.className.split(/\\s+/).includes(c)) {
          this.className = (this.className + ' ' + c).trim();
        }
      },
      remove: (c) => {
        this.className = this.className.split(/\\s+/).filter((x) => x && x !== c).join(' ');
      },
      toggle: (c, on) => { on ? this.classList.add(c) : this.classList.remove(c); },
      contains: (c) => this.className.split(/\\s+/).includes(c),
    };
  }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  click() { for (const fn of (this.listeners.click || [])) fn(); }
}

const state = {
  metricsReportWindow: '24h',
  metricsBenchmarkRole: 'all',
  metricsBenchmarkRequestSeq: 0,
};
const tooltips = [];
function el(tag, cls, text) { return new FakeEl(tag, cls, text); }
function clearNode(node) { node.children = []; }
function setCustomTooltip(node, txt) { tooltips.push({ node, txt }); }

const resolvers = [];
global.fetch = (url) => new Promise((resolve) => { resolvers.push({ url, resolve }); });

const fn = new Function(
  'state', 'el', 'clearNode', 'setCustomTooltip', 'fetch',
  src + '\\nreturn { buildMetricsModelBenchmarkSection };'
);
const { buildMetricsModelBenchmarkSection } = fn(
  state, el, clearNode, setCustomTooltip, global.fetch
);

function findAll(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const ch of (root.children || [])) findAll(ch, pred, out);
  return out;
}

const initialPayload = {
  window: '24h', role: 'all', attributed_stage_runs: 5,
  models: [
    {
      model: 'gemini-4-neon-medium', provider: 'gemini', stage_runs: 3,
      stage_success_pct: 100, first_pass_pct: 100, distinct_tickets: 3,
      first_pass_tickets: 3, median_duration_sec: 95, turns: 10, total_tokens: 50000,
      cache_hit_pct: 80, avg_tokens_per_turn: 5000, avg_cpu_pct: 42.3, peak_temp_c: 64.2,
      low_sample: false, top_performer: true, composite_score: 98.5,
    },
    {
      model: 'gpt-5.3-codex', provider: 'openai', stage_runs: 2,
      stage_success_pct: 50, first_pass_pct: null, distinct_tickets: 0,
      first_pass_tickets: 0, median_duration_sec: 140, turns: 0, total_tokens: 0,
      cache_hit_pct: 0, avg_tokens_per_turn: 0, avg_cpu_pct: null, peak_temp_c: null,
      low_sample: true, top_performer: false, composite_score: 50.0,
    },
  ],
};

const sec = buildMetricsModelBenchmarkSection({
  windowKey: '24h', benchmarkPayload: initialPayload, benchmarkError: false,
});
const topBadges = findAll(
  sec, (n) => n.className.includes('metrics-bench-badge') && n.textContent === 'Top Performer'
);
const lowBadges = findAll(
  sec, (n) => n.className.includes('metrics-bench-badge') && n.textContent === 'Low sample'
);
// Rendered once in desktop table + once in mobile cards
if (topBadges.length !== 2 || lowBadges.length !== 2) {
  throw new Error(`Expected 2 top + 2 low badges, got ${topBadges.length}/${lowBadges.length}`);
}
if (tooltips.length < 4) {
  throw new Error('Expected custom tooltips attached to desktop rows and mobile cards');
}

// Rapidly toggle Dev then QA; resolve QA first, then stale Dev -> QA result must win!
const roleBtns = findAll(sec, (n) => n.className.includes('metrics-bench-role-btn'));
const devBtn = roleBtns.find((b) => b.getAttribute('data-benchmark-role') === 'dev');
const qaBtn = roleBtns.find((b) => b.getAttribute('data-benchmark-role') === 'qa');
devBtn.click();
qaBtn.click();

(async () => {
  if (resolvers.length !== 2) throw new Error('Expected 2 in-flight role fetches');
  // Resolve QA (newer) first
  resolvers[1].resolve({
    ok: true,
    json: async () => ({ window: '24h', role: 'qa', attributed_stage_runs: 0, models: [] }),
  });
  await new Promise((r) => setTimeout(r, 10));
  // Now resolve stale Dev (older)
  resolvers[0].resolve({
    ok: true,
    json: async () => ({
      window: '24h', role: 'dev', attributed_stage_runs: 3,
      models: [{
        model: 'stale-dev-model', provider: 'claude', stage_runs: 3,
        stage_success_pct: 100, first_pass_pct: 100, median_duration_sec: 50,
        turns: 1, total_tokens: 100, cache_hit_pct: 0, avg_tokens_per_turn: 100,
        avg_cpu_pct: null, peak_temp_c: null, low_sample: false, top_performer: true,
      }],
    }),
  });
  await new Promise((r) => setTimeout(r, 10));
  const notices = findAll(sec, (n) => n.className.includes('metrics-bench-notice'));
  if (notices.length !== 1 || !notices[0].textContent.includes('QA')) {
    throw new Error('Stale Dev response overwrote QA empty notice');
  }
  const staleNodes = findAll(sec, (n) => n.textContent.includes('stale-dev-model'));
  if (staleNodes.length !== 0) {
    throw new Error('Stale Dev model leaked into DOM');
  }
  console.log('OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res = subprocess.run(
        [str(node_bin), "-e", harness, str(STATIC_DIR / "js" / "metrics-report-benchmark.js")],
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, f"JS scorecard behavior test failed: {res.stderr}\n{res.stdout}"
    assert "OK" in res.stdout
    assert bench_js


def test_fallback_pass2_folds_case_variant_token_tallies(tmp_path: Path) -> None:
    """Pass 2 fallback attribution sums case-variant model turns before choosing winner."""
    now_ts = 1_760_000_000.0
    t0 = now_ts - 600.0
    timeline_path = tmp_path / "crew-timeline.jsonl"
    brain_dir = tmp_path / "brain"

    _write_timeline(
        timeline_path,
        [
            {
                "ticket_key": "TKT-0999",
                "stage": "DEV-C1",
                "roles": ["dev"],
                "started_at": _iso_utc(t0),
                "finished_at": _iso_utc(t0 + 120),
                "outcome": "ok",
            }
        ],
    )
    # Combined Gemini tokens (1,000 + 1,000 = 2,000) beat Claude (1,500) only when case-folded.
    _write_transcript(
        brain_dir,
        "conv-case-fold",
        "TKT-0999",
        [
            (t0 + 20, "Gemini-4-Neon-Medium", 400, 400, 200),
            (t0 + 40, "gemini-4-neon-medium", 400, 400, 200),
            (t0 + 60, "claude-sonnet-4-6", 600, 600, 300),
        ],
        mtime=now_ts,
    )
    settings = make_settings(
        tmp_path,
        crew_timeline_path=timeline_path,
        transcripts_dir=brain_dir,
        ide_brain_dir=tmp_path / "ide_brain",
        codex_sessions_dir=tmp_path / "codex",
    )
    store = MetricsHistoryStore(tmp_path / "metrics.db")
    payload = collect_metrics_model_benchmark(
        settings, store, window="24h", role="dev", now_ts=now_ts, brain_dirs=[brain_dir]
    )

    assert len(payload.models) == 1
    entry = payload.models[0]
    assert entry.model == "gemini-4-neon-medium"
    assert entry.provider == "gemini"
    assert entry.turns == 2
    assert entry.total_tokens == 2000
