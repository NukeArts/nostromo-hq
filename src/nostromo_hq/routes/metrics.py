"""FastAPI routes for host metrics, history reports, and power profile controls."""

from __future__ import annotations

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


def register_metrics_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    facade: RouteFacade,
) -> None:
    """Register host metrics, history/report exports, and power-profile endpoints."""
    metrics_history: MetricsHistoryStore = app.state.metrics_history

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
    ) -> LlmCorrelationPayload:
        return collect_metrics_llm_correlation(
            settings,
            metrics_history,
            window=window,
        )

    @app.get("/api/metrics/model-benchmark", response_model=ModelBenchmarkPayload)
    def get_metrics_model_benchmark(
        window: MetricsHistoryWindow = "24h",
        role: ModelBenchmarkRole = "all",
    ) -> ModelBenchmarkPayload:
        return collect_metrics_model_benchmark(
            settings,
            metrics_history,
            window=window,
            role=role,
        )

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
