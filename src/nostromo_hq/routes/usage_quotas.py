"""FastAPI route registration for GET /api/usage-quotas with stale-while-revalidate cache."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Annotated

from fastapi import FastAPI, Query

from nostromo_hq.collectors.usage_quotas import (
    collect_usage_quotas,
    register_usage_quotas_cache_clear_hook,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.usage_quotas import UsageQuotasPayload, UsageWindow

logger = logging.getLogger(__name__)

USAGE_QUOTAS_CACHE_TTL_SECONDS = 30.0
USAGE_QUOTAS_STALE_MAX_SECONDS = 600.0


def register_usage_quotas_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
) -> None:
    """Register the Usage & Quotas route with startup pre-warm and stale-while-revalidate."""
    cache_lock = threading.Lock()
    cache: dict[UsageWindow, tuple[float, UsageQuotasPayload]] = {}
    in_flight: set[UsageWindow] = set()

    def _clear_route_cache() -> None:
        with cache_lock:
            cache.clear()
            in_flight.clear()

    register_usage_quotas_cache_clear_hook(_clear_route_cache)

    def _compute(window: UsageWindow, *, refresh_quota: bool) -> UsageQuotasPayload:
        crew_manager = getattr(app.state, "crew_manager", None)
        payload = collect_usage_quotas(
            settings,
            window=window,
            refresh_quota=refresh_quota,
            quota_history=getattr(app.state, "metrics_history", None),
            crew_manager=crew_manager,
        )
        with cache_lock:
            cache[window] = (time.monotonic(), payload)
        return payload

    def _trigger_background_refresh(window: UsageWindow) -> None:
        with cache_lock:
            if window in in_flight:
                return
            in_flight.add(window)

        def _worker() -> None:
            try:
                _compute(window, refresh_quota=False)
            except Exception:
                logger.debug("Background usage-quotas refresh failed for %s", window, exc_info=True)
            finally:
                with cache_lock:
                    in_flight.discard(window)

        threading.Thread(
            target=_worker,
            name=f"usage-quotas-warm-{window}",
            daemon=True,
        ).start()

    # Pre-warm the default 24h snapshot once on live server boot (skip during pytest runs).
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        _trigger_background_refresh("24h")

    @app.get("/api/usage-quotas", response_model=UsageQuotasPayload)
    def get_usage_quotas(
        window: Annotated[
            UsageWindow,
            Query(description="Token telemetry lookback window (1h, 6h, 24h, or 7d)"),
        ] = "24h",
        refresh_quota: Annotated[
            bool,
            Query(description="Bypass the 60s in-memory quota cache and re-run agy usage"),
        ] = False,
    ) -> UsageQuotasPayload:
        if refresh_quota:
            return _compute(window, refresh_quota=True)

        now = time.monotonic()
        with cache_lock:
            entry = cache.get(window)
        if entry is not None:
            cached_at, payload = entry
            age = now - cached_at
            if age <= USAGE_QUOTAS_CACHE_TTL_SECONDS:
                return payload
            if age <= USAGE_QUOTAS_STALE_MAX_SECONDS:
                _trigger_background_refresh(window)
                return payload

        return _compute(window, refresh_quota=False)
