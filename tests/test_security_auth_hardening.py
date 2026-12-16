"""Regression tests for TKT-0351: auth rate limiting and minimum token entropy."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    MIN_AUTH_TOKEN_LEN,
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
)
from tests._test_helpers import make_settings

_STRONG_TOKEN = "hq-strong-secret-token-0123456789"
_SHORT_TOKEN = "too-short-secret-123"


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_auth_app(
    tmp_path: Path,
    *,
    token: str | None = _STRONG_TOKEN,
    clock: _FakeClock | None = None,
    **overrides: Any,
) -> Any:
    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=token,
            **overrides,
        )
    )
    if clock is not None:
        app.state.auth_rate_limiter = AuthRateLimiter(clock=clock)
    return app


def test_enforce_bind_security_rejects_short_token_on_non_loopback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 1: Non-loopback bind with token < 24 chars exits with code 2 without logging token."""
    assert MIN_AUTH_TOKEN_LEN == 24
    caplog.set_level(logging.DEBUG)

    for short_token in (_SHORT_TOKEN, "x" * 23, f"  {'y' * 23}  "):
        caplog.clear()
        settings = DashboardSettings(
            host="0.0.0.0",
            auth_token=short_token,
            allow_insecure_bind=False,
        )
        with pytest.raises(SystemExit) as exc_info:
            enforce_bind_security(settings)
        assert exc_info.value.code == 2
        assert any(r.levelno >= logging.ERROR and "24" in r.getMessage() for r in caplog.records)
        cleaned = short_token.strip()
        assert all(cleaned not in r.getMessage() for r in caplog.records)


def test_enforce_bind_security_allows_strong_loopback_and_insecure_override(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 2: >=24-char non-loopback, short loopback, and allow_insecure_bind override succeed."""
    caplog.set_level(logging.INFO)

    # Exact 24-character token on non-loopback with TLS succeeds cleanly without warning.
    boundary_token = "a" * MIN_AUTH_TOKEN_LEN
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host="0.0.0.0",
            auth_token=boundary_token,
            ssl_certfile=Path("/tmp/cert.pem"),
            ssl_keyfile=Path("/tmp/key.pem"),
        )
    )
    assert not any("SECURITY WARNING" in r.getMessage() for r in caplog.records)
    assert all(boundary_token not in r.getMessage() for r in caplog.records)

    # Short token on loopback hosts without allow_insecure_bind fails closed (TKT-0359).
    for loop_host in ("127.0.0.1", "::1", "localhost"):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_loop:
            enforce_bind_security(DashboardSettings(host=loop_host, auth_token=_SHORT_TOKEN))
        assert exc_loop.value.code == 2

    # Short token on loopback WITH allow_insecure_bind=True (no proxy headers) warns and starts.
    for loop_host in ("127.0.0.1", "::1", "localhost"):
        caplog.clear()
        enforce_bind_security(
            DashboardSettings(
                host=loop_host,
                auth_token=_SHORT_TOKEN,
                allow_insecure_bind=True,
                proxy_headers=False,
            )
        )
        assert any(
            r.levelno >= logging.WARNING
            and "SECURITY WARNING" in r.getMessage()
            and "24" in r.getMessage()
            for r in caplog.records
        )
        assert all(_SHORT_TOKEN not in r.getMessage() for r in caplog.records)

    # Short token on non-loopback fails closed even when allow_insecure_bind=True (TKT-0359).
    caplog.clear()
    with pytest.raises(SystemExit) as exc_non_loop:
        enforce_bind_security(
            DashboardSettings(
                host="192.168.1.50",
                auth_token=_SHORT_TOKEN,
                allow_insecure_bind=True,
            )
        )
    assert exc_non_loop.value.code == 2
    assert all(_SHORT_TOKEN not in r.getMessage() for r in caplog.records)


def test_auth_rate_limiter_sliding_window_and_validation() -> None:
    """AC 3/6: Sliding window expires oldest failures and validates constructor bounds."""
    with pytest.raises(ValueError):
        AuthRateLimiter(max_failures=0)
    with pytest.raises(ValueError):
        AuthRateLimiter(window_seconds=0)
    with pytest.raises(ValueError):
        AuthRateLimiter(max_tracked_ips=0)

    clock = _FakeClock(100.0)
    limiter = AuthRateLimiter(max_failures=4, window_seconds=60.0, clock=clock)

    limiter.record_failure("10.0.0.1")
    limiter.record_failure("10.0.0.1")
    clock.advance(20.0)
    limiter.record_failure("10.0.0.1")
    limiter.record_failure("10.0.0.1")

    # 4 failures in window (two at t=100, two at t=120) -> retry_after = 40s.
    assert limiter.retry_after_seconds("10.0.0.1") == 40
    assert limiter.retry_after_seconds("10.0.0.2") is None

    # Advance to t=159.5 -> still 1s left.
    clock.advance(39.5)
    assert limiter.retry_after_seconds("10.0.0.1") == 1

    # Advance to t=160.0 -> first two expire, leaving 2 -> unlocked!
    clock.advance(0.5)
    assert limiter.retry_after_seconds("10.0.0.1") is None


def test_auth_rate_limiter_bounds_memory_under_ip_flood_and_concurrency() -> None:
    """AC 6 & GÖDEL: High-cardinality IP floods stay <= max_tracked_ips and thread-safe."""
    clock = _FakeClock(500.0)
    limiter = AuthRateLimiter(max_failures=10, window_seconds=60.0, max_tracked_ips=32, clock=clock)

    for idx in range(120):
        limiter.record_failure(f"198.51.100.{idx}")
        assert limiter.tracked_ip_count <= 32
    assert limiter.tracked_ip_count == 32

    # Advance past window so expired IPs are pruned cleanly before evicting fresh ones.
    clock.advance(61.0)
    limiter.record_failure("203.0.113.1")
    assert limiter.tracked_ip_count == 1

    # Concurrent bursts stay bounded and never raise.
    errors: list[Exception] = []

    def _worker(worker_id: int) -> None:
        try:
            for j in range(50):
                ip = f"192.0.2.{(worker_id * 10 + j) % 64}"
                limiter.record_failure(ip)
                limiter.retry_after_seconds(ip)
        except Exception as exc:  # pragma: no cover - defensive
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)
    assert errors == []
    assert limiter.tracked_ip_count <= 32


def test_session_endpoint_rate_limits_recovers_and_ignores_xff(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 3 & 5: POST /api/auth/session returns 429 + Retry-After after 10 failures & recovers."""
    caplog.set_level(logging.WARNING)
    clock = _FakeClock(2000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    client = TestClient(app, client=("10.10.0.1", 51000))
    bad_secret = "submitted-wrong-secret-xyz"

    for attempt in range(10):
        res = client.post(
            "/api/auth/session",
            json={"token": bad_secret},
            headers={"X-Forwarded-For": f"203.0.113.{attempt + 1}"},
        )
        assert res.status_code == 401
        assert res.headers.get("Cache-Control") == "no-store"

    # 11th attempt (even with valid token and spoofed X-Forwarded-For) -> 429.
    res_limited = client.post(
        "/api/auth/session",
        json={"token": _STRONG_TOKEN},
        headers={"X-Forwarded-For": "203.0.113.250"},
    )
    assert res_limited.status_code == 429
    retry_after = int(res_limited.headers["Retry-After"])
    assert 1 <= retry_after <= 60
    assert res_limited.headers.get("Cache-Control") == "no-store"
    assert "set-cookie" not in res_limited.headers
    assert res_limited.headers.get("X-Content-Type-Options") == "nosniff"
    assert res_limited.headers.get("X-Frame-Options") == "DENY"

    # Advance past sliding window -> valid login recovers cleanly.
    clock.advance(60.0)
    res_ok = client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert res_ok.status_code == 204
    assert SESSION_COOKIE_NAME in res_ok.headers.get("set-cookie", "")

    # Logs include client IP, path, and status, and never leak either token.
    messages = [r.getMessage() for r in caplog.records]
    assert any("10.10.0.1" in m and "/api/auth/session" in m and "401" in m for m in messages)
    assert any("10.10.0.1" in m and "/api/auth/session" in m and "429" in m for m in messages)
    assert all(bad_secret not in m and _STRONG_TOKEN not in m for m in messages)


def test_middleware_rate_limit_shared_across_endpoints_and_isolated_per_ip(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 4, 5 & GÖDEL: Split-counting across session & Bearer triggers 429; other IP unaffected."""
    caplog.set_level(logging.WARNING)
    clock = _FakeClock(3000.0)
    app = _make_auth_app(tmp_path, clock=clock)

    attacker = TestClient(app, client=("10.20.0.99", 52000))
    bystander = TestClient(app, client=("10.20.0.100", 52001))
    wrong_bearer = "attacker-wrong-bearer-token-999"

    # 5 failures on POST /api/auth/session + 5 failures on Bearer/cookie middleware = 10 total.
    for _ in range(5):
        assert attacker.post("/api/auth/session", json={"token": wrong_bearer}).status_code == 401
    for _ in range(3):
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Authorization": f"Bearer {wrong_bearer}"},
            ).status_code
            == 401
        )
    for _ in range(2):
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={wrong_bearer}"},
            ).status_code
            == 401
        )

    # Unauthorized protected requests and POST /api/auth/session return 429 for attacker IP.
    res_mw = attacker.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {wrong_bearer}"},
    )
    assert res_mw.status_code == 429
    assert int(res_mw.headers["Retry-After"]) >= 1
    assert res_mw.headers.get("Cache-Control") == "no-store"

    # Already-authorized Bearer requests from the same IP are not locked out on protected routes.
    res_mw_valid = attacker.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_mw_valid.status_code == 200

    res_session = attacker.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert res_session.status_code == 429
    assert int(res_session.headers["Retry-After"]) >= 1
    assert res_session.headers.get("Cache-Control") == "no-store"

    # Public exempt health endpoint stays reachable.
    assert attacker.get("/api/health").status_code == 200

    # A different client IP is NOT rate-limited and authenticates cleanly.
    res_bystander = bystander.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_bystander.status_code == 200

    # Failure logs contain IP/path/status and never leak secrets.
    messages = [r.getMessage() for r in caplog.records]
    assert any("10.20.0.99" in m and "/api/uber-agent/state" in m and "401" in m for m in messages)
    assert any("10.20.0.99" in m and "/api/uber-agent/state" in m and "429" in m for m in messages)
    assert all(wrong_bearer not in m and _STRONG_TOKEN not in m for m in messages)
