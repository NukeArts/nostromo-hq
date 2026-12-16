"""FastAPI routes for host metrics, history reports, and power profile controls."""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import FastAPI, Response

from nostromo_hq.collectors import (
    MetricsHistoryStore,
    collect_metrics_llm_correlation,
    collect_metrics_model_benchmark,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    LlmCorrelationPayload,
    MetricsHistoryPayload,
    MetricsHistoryReport,
    MetricsHistoryWindow,
    MetricsPayload,
    ModelBenchmarkPayload,
    ModelBenchmarkRole,
    PowerProfileState,
    PowerProfileUpdate,
)
from nostromo_hq.routes.facade import RouteFacade

_LLM_METRICS_CACHE_TTL_SEC = 45.0
_HostBucketGrid = tuple[int, tuple[int | None, ...]]


def register_metrics_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register host metrics, history/report exports, and power-profile endpoints."""
    metrics_history: MetricsHistoryStore = app.state.metrics_history
    analytics_cache_lock = threading.Lock()
    llm_corr_cache: dict[str, tuple[float, _HostBucketGrid, LlmCorrelationPayload]] = {}
    benchmark_cache: dict[tuple[str, str], tuple[float, Any]] = {}

    @app.get("/api/metrics", response_model=MetricsPayload)
    def get_metrics() -> MetricsPayload:
        payload = facade.collect_metrics(settings)
        if payload.status == "ok":
            metrics_history.record(payload)
        return payload

    @app.get("/api/metrics/history", response_model=MetricsHistoryPayload)
    def get_metrics_history(
        window: MetricsHistoryWindow = "1h",
    ) -> MetricsHistoryPayload:
        return metrics_history.query(window)

    @app.get("/api/metrics/report", response_model=MetricsHistoryReport)
    def get_metrics_report(
        window: MetricsHistoryWindow = "24h",
    ) -> MetricsHistoryReport:
        return metrics_history.generate_report(window)

    @app.get("/api/metrics/llm-correlation", response_model=LlmCorrelationPayload)
    def get_metrics_llm_correlation(
        window: MetricsHistoryWindow = "24h",
        refresh: bool = False,
    ) -> LlmCorrelationPayload:
        ref_ts = time.time()
        history = metrics_history.query(window, now_ts=ref_ts)
        grid = (history.resolution_sec, tuple(point.bucket_start_ts for point in history.points))
        now = time.monotonic()
        if not refresh:
            with analytics_cache_lock:
                cached = llm_corr_cache.get(window)
                if (
                    cached is not None
                    and cached[1] == grid
                    and (now - cached[0]) < _LLM_METRICS_CACHE_TTL_SEC
                ):
                    return cached[2]
        payload = collect_metrics_llm_correlation(
            settings,
            metrics_history,
            window=window,
            now_ts=ref_ts,
            history=history,
        )
        with analytics_cache_lock:
            llm_corr_cache[window] = (time.monotonic(), grid, payload)
        return payload

    @app.get("/api/metrics/model-benchmark", response_model=ModelBenchmarkPayload)
    def get_metrics_model_benchmark(
        window: MetricsHistoryWindow = "24h",
        role: ModelBenchmarkRole = "all",
        refresh: bool = False,
    ) -> ModelBenchmarkPayload:
        cache_key = (window, role)
        now = time.monotonic()
        if not refresh:
            with analytics_cache_lock:
                cached = benchmark_cache.get(cache_key)
                if cached is not None and (now - cached[0]) < _LLM_METRICS_CACHE_TTL_SEC:
                    return cached[1]
        payload = collect_metrics_model_benchmark(
            settings,
            metrics_history,
            window=window,
            role=role,
        )
        with analytics_cache_lock:
            benchmark_cache[cache_key] = (time.monotonic(), payload)
        return payload

    @app.get("/api/metrics/report.csv")
    def download_metrics_report_csv(
        window: MetricsHistoryWindow = "24h",
    ) -> Response:
        csv_text = metrics_history.export_csv(window)
        filename = f"nostromo-health-report-{window}.csv"
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/power-profile", response_model=PowerProfileState)
    def get_power_profile() -> PowerProfileState:
        return facade.load_power_profile(settings)

    @app.post("/api/power-profile", response_model=PowerProfileState)
    def set_power_profile(payload: PowerProfileUpdate) -> PowerProfileState:
        return facade.save_power_profile(
            settings,
            payload.profile,
            thermal_guard_c=payload.thermal_guard_c,
        )
