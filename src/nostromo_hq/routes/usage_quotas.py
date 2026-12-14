"""FastAPI route registration for GET /api/usage-quotas (TKT-0219)."""

from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, Query

from nostromo_hq.collectors.usage_quotas import collect_usage_quotas
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.usage_quotas import UsageQuotasPayload, UsageWindow


def register_usage_quotas_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
) -> None:
    """Register the Usage & Quotas telemetry and live account quota route."""

    @app.get("/api/usage-quotas", response_model=UsageQuotasPayload)
    def get_usage_quotas(
        window: Annotated[
            UsageWindow,
            Query(description="Token telemetry lookback window (6h, 24h, or 7d)"),
        ] = "24h",
        refresh_quota: Annotated[
            bool,
            Query(description="Bypass the 60s in-memory quota cache and re-run agy usage"),
        ] = False,
    ) -> UsageQuotasPayload:
        crew_manager = getattr(app.state, "crew_manager", None)
        return collect_usage_quotas(
            settings,
            window=window,
            refresh_quota=refresh_quota,
            crew_manager=crew_manager,
        )
