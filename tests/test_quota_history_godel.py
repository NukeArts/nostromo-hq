"""Adversarial quota history regressions for TKT-0326 QA Cycle 1."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import usage_quotas
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.usage_quotas_codex import parse_codex_rate_limits
from nostromo_hq.models.usage_quotas import QuotaBucket, QuotaSnapshot
from tests._test_helpers import make_settings
from tests.test_metrics_llm_correlation import _sample


def test_repeated_codex_event_does_not_create_new_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed_at = datetime(2026, 12, 16, tzinfo=UTC)
    now = observed_at + timedelta(seconds=20)
    event = parse_codex_rate_limits(
        {"primary": {"used_percent": 65, "resets_at": observed_at.timestamp() + 3600}},
        observed_at.isoformat(),
    )
    assert event is not None

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    def fail_agy(*_args, **_kwargs):
        raise RuntimeError("AGY temporarily unavailable")

    monkeypatch.setattr(usage_quotas, "datetime", Clock)
    monkeypatch.setattr(usage_quotas, "collect_quota_snapshot", fail_agy)
    monkeypatch.setattr(usage_quotas, "collect_codex_usage_and_quotas", lambda *_: ([], event))

    settings = make_settings(tmp_path)
    store = MetricsHistoryStore(settings.metrics_history_db)
    usage_quotas.sample_usage_quota_history(settings, store)
    now += timedelta(seconds=240)
    # A fresh AGY reading cannot turn the rediscovered Codex event into a new point.
    monkeypatch.setattr(
        usage_quotas,
        "collect_quota_snapshot",
        lambda *_args, **_kwargs: QuotaSnapshot(
            status="ok",
            buckets=[
                QuotaBucket(
                    provider_group="Gemini",
                    window_label="Five Hour Limit Remaining",
                    remaining_pct=80,
                    used_pct=20,
                    severity="ok",
                )
            ],
        ),
    )
    payload = usage_quotas.collect_usage_quotas(
        settings, now_dt=now, refresh_quota=True, quota_history=store
    )
    assert payload.quota.status == "ok"

    readings = store.query_quota_buckets(observed_at.timestamp(), now.timestamp(), 1)
    assert {ts: (row["codex_5h"], row["gemini_5h"]) for ts, row in readings.items()} == {
        observed_at.timestamp(): (35, None),
        now.timestamp(): (None, 80),
    }


def test_distinct_provider_observations_share_a_bucket(tmp_path: Path) -> None:
    store = MetricsHistoryStore(tmp_path / "metrics_history.db")
    observed_ts = 1_800_000_000
    assert store.record_quota_snapshot(
        {"codex_5h": 35, "gemini_5h": 80}, now_ts=observed_ts + 20, codex_ts=observed_ts
    )
    assert not store.record_quota_snapshot(
        {"codex_5h": 35, "gemini_5h": 70}, now_ts=observed_ts + 259, codex_ts=observed_ts
    )
    (bucket,) = store.query_quota_buckets(observed_ts, observed_ts + 20, 30).values()
    assert (bucket["codex_5h"], bucket["gemini_5h"]) == (35, 80)


def test_cached_correlation_remains_compatible_when_host_grid_changes(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path))
    store: MetricsHistoryStore = app.state.metrics_history
    start = int(datetime.now(UTC).timestamp()) - 3600
    sample = _sample(1, 25)
    for offset in (0, 2820):
        assert store.record(sample, now_ts=start + offset, force=True)
    assert store.record_quota_snapshot({"codex_weekly": 72}, now_ts=start, force=True)

    correlation_url = "/api/metrics/llm-correlation?window=24h"
    with TestClient(app) as client:
        initial = client.get(correlation_url)
        assert initial.status_code == 200
        assert initial.json()["resolution_sec"] == 30
        assert initial.json()["buckets"][0]["openai_weekly"] == 72

        assert store.record(sample, now_ts=start + 2910, force=True)
        history = client.get("/api/metrics/history?window=24h").json()
        assert history["resolution_sec"] == 31
        correlation = client.get(correlation_url).json()
        refreshed = client.get(correlation_url + "&refresh=true").json()
        assert refreshed["resolution_sec"] == history["resolution_sec"]
        assert refreshed["buckets"][0]["openai_weekly"] == 72

        assert correlation["resolution_sec"] == history["resolution_sec"]
        assert correlation["buckets"][0]["openai_weekly"] == 72


def test_existing_database_shares_quota_throttle_across_writers(tmp_path: Path) -> None:
    db_path = tmp_path / "metrics_history.db"
    first_store = MetricsHistoryStore(db_path)
    second_store = MetricsHistoryStore(db_path)
    started_at = 1_800_000_000
    assert first_store.record(_sample(1, 25), now_ts=started_at, force=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("DROP TABLE quota_samples")

    # Open a legacy host-only database and exercise two independent writer locks.
    first_store = MetricsHistoryStore(db_path)
    assert first_store.query_quota_buckets(started_at, started_at, 60) == {}
    assert second_store.query_quota_buckets(started_at, started_at, 60) == {}
    barrier = Barrier(2)

    def write(store: MetricsHistoryStore, value: float) -> bool:
        barrier.wait(timeout=5)
        return store.record_quota_snapshot({"claude_5h": value}, now_ts=started_at)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(write, first_store, 0)
        second = executor.submit(write, second_store, 100)
        assert sum((first.result(timeout=10), second.result(timeout=10))) == 1

    (row,) = first_store.query_quota_buckets(started_at, started_at, 60).values()
    assert row["claude_5h"] in (0, 100)
    assert first_store.query("24h", now_ts=started_at).sample_count == 1
