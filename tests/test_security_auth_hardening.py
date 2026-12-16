"""Regression tests for TKT-0351: auth rate limiting and minimum token entropy."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import app as app_module
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    MIN_AUTH_TOKEN_LEN,
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
    clear_sessions,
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
        app.state.session_login_rate_limiter = AuthRateLimiter(clock=clock)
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
    """AC 4, 5 & GÖDEL: Middleware rate-limits Bearer/cookies; other IP and login are isolated."""
    caplog.set_level(logging.WARNING)
    clock = _FakeClock(3000.0)
    app = _make_auth_app(tmp_path, clock=clock)

    attacker = TestClient(app, client=("10.20.0.99", 52000))
    bystander = TestClient(app, client=("10.20.0.100", 52001))
    wrong_bearer = "attacker-wrong-bearer-token-999"

    # 6 bad Bearer failures + 4 stale-cookie failures on middleware = 10 total.
    for _ in range(6):
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Authorization": f"Bearer {wrong_bearer}"},
            ).status_code
            == 401
        )
    for _ in range(4):
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={wrong_bearer}"},
            ).status_code
            == 401
        )

    # Unauthorized protected requests with credentials return 429 for attacker IP.
    res_mw = attacker.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {wrong_bearer}"},
    )
    assert res_mw.status_code == 429
    assert int(res_mw.headers["Retry-After"]) >= 1
    assert res_mw.headers.get("Cache-Control") == "no-store"

    # Valid Bearer requests from the rate-limited IP must also return 429 (no token oracle).
    res_mw_valid = attacker.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_mw_valid.status_code == 429
    assert int(res_mw_valid.headers["Retry-After"]) >= 1
    assert res_mw_valid.headers.get("Cache-Control") == "no-store"

    # POST /api/auth/session uses its own dedicated limiter (TKT-0372) so middleware exhaustion
    # does not lock out legitimate logins from the same IP.
    res_session = attacker.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert res_session.status_code == 204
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


def test_middleware_rate_limit_prevents_protected_endpoint_token_oracle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TKT-0368: Rate-limited IP gets 429 on valid Bearer/session without running verification."""
    clear_sessions()
    clock = _FakeClock(4000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    app.state.auth_rate_limiter = AuthRateLimiter(max_failures=3, window_seconds=60.0, clock=clock)

    real_is_authorized = app_module.is_authorized_request
    auth_check_calls = 0

    def _counting_is_authorized(request: Any, expected_token: str | None) -> bool:
        nonlocal auth_check_calls
        auth_check_calls += 1
        return real_is_authorized(request, expected_token)

    monkeypatch.setattr(app_module, "is_authorized_request", _counting_is_authorized)

    attacker_ip = ("10.40.0.10", 54000)
    other_ip = ("10.40.0.20", 54001)
    attacker = TestClient(app, client=attacker_ip)
    authed_same_ip = TestClient(app, client=attacker_ip)
    other_client = TestClient(app, client=other_ip)

    # Establish valid sessions on both IPs and confirm normal traffic causes zero lockouts.
    login_same = authed_same_ip.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_same.status_code == 204
    assert other_client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204
    for _ in range(5):
        assert authed_same_ip.get("/api/uber-agent/state").status_code == 200
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
            ).status_code
            == 200
        )
    assert app.state.auth_rate_limiter.tracked_ip_count == 0

    # Trip the rate limit from attacker_ip on a protected endpoint; failures return 401 + header.
    for _ in range(3):
        bad = attacker.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert bad.status_code == 401
        assert bad.headers.get("WWW-Authenticate") == "Bearer"

    calls_before_lockout = auth_check_calls

    # Once rate-limited, valid Bearer, invalid Bearer, and stale session cookie all get 429
    # without invoking is_authorized_request() at all (no token verification oracle).
    for res in (
        attacker.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        ),
        attacker.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer still-wrong"},
        ),
        attacker.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}=stale-session-id"},
        ),
    ):
        assert res.status_code == 429
        assert int(res.headers["Retry-After"]) == 60
        assert res.headers.get("Cache-Control") == "no-store"
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"

    assert auth_check_calls == calls_before_lockout

    # Valid session cookie (no Authorization header) is preserved past IP rate limits (TKT-0372).
    assert authed_same_ip.get("/api/uber-agent/state").status_code == 200

    # Auth-exempt routes remain accessible even from the rate-limited IP.
    assert attacker.get("/api/health").status_code == 200
    assert attacker.get("/login").status_code == 200

    # Different, non-rate-limited IP continues to succeed with both Bearer and session cookie.
    assert other_client.get("/api/uber-agent/state").status_code == 200
    assert (
        other_client.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        ).status_code
        == 200
    )

    # After the lockout window expires, valid Bearer and preserved session cookie succeed again.
    clock.advance(60.0)
    assert authed_same_ip.get("/api/uber-agent/state").status_code == 200
    assert (
        attacker.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        ).status_code
        == 200
    )


def test_godel_rate_limit_blocks_spoofed_forwarded_headers_and_suspicious_exempt_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Spoofed proxy headers & suspicious exempt-path variants cannot bypass lockout."""
    clear_sessions()
    clock = _FakeClock(4500.0)
    app = _make_auth_app(tmp_path, clock=clock)
    app.state.auth_rate_limiter = AuthRateLimiter(max_failures=3, window_seconds=60.0, clock=clock)

    real_is_authorized = app_module.is_authorized_request
    auth_check_calls = 0

    def _counting_is_authorized(request: Any, expected_token: str | None) -> bool:
        nonlocal auth_check_calls
        auth_check_calls += 1
        return real_is_authorized(request, expected_token)

    monkeypatch.setattr(app_module, "is_authorized_request", _counting_is_authorized)

    attacker = TestClient(app, client=("10.50.0.10", 55000))
    for _ in range(3):
        assert (
            attacker.get(
                "/api/uber-agent/state",
                headers={"Authorization": "Bearer bad-token"},
            ).status_code
            == 401
        )

    calls_before_lockout = auth_check_calls
    valid_auth = {"Authorization": f"Bearer {_STRONG_TOKEN}"}

    # Spoofed forwarding headers must NOT reset client IP or invoke token verification.
    spoofed_res = attacker.get(
        "/api/uber-agent/state",
        headers={
            **valid_auth,
            "X-Forwarded-For": "203.0.113.99",
            "X-Real-IP": "203.0.113.100",
            "Forwarded": "for=203.0.113.101",
        },
    )
    assert spoofed_res.status_code == 429

    # Suspicious path-encoding, unsafe method on exempt read path, and protected HTML routes
    # must all return 429 with Cache-Control: no-store + full security headers.
    probed_responses = [
        spoofed_res,
        attacker.post("/api/health", headers=valid_auth),
        attacker.get("/api/health%2f", headers=valid_auth),
        attacker.get("/static/../api/uber-agent/state", headers=valid_auth),
        attacker.get("/", headers=valid_auth),
        attacker.get("/agent-specs", headers=valid_auth),
    ]
    for res in probed_responses:
        assert res.status_code == 429
        assert int(res.headers["Retry-After"]) == 60
        assert res.headers.get("Cache-Control") == "no-store"
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"
        assert res.headers.get("Referrer-Policy") == "no-referrer"
        assert res.headers.get("Permissions-Policy") == "camera=(), microphone=(), geolocation=()"
        assert res.headers.get("Content-Security-Policy")

    assert auth_check_calls == calls_before_lockout


def test_godel_sub_threshold_failures_plus_heavy_valid_traffic_and_partial_window_expiry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Sub-threshold failures + heavy valid traffic never self-lock; partial expiry works."""
    clear_sessions()
    clock = _FakeClock(5000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    app.state.auth_rate_limiter = AuthRateLimiter(max_failures=3, window_seconds=60.0, clock=clock)

    real_is_authorized = app_module.is_authorized_request
    auth_check_calls = 0

    def _counting_is_authorized(request: Any, expected_token: str | None) -> bool:
        nonlocal auth_check_calls
        auth_check_calls += 1
        return real_is_authorized(request, expected_token)

    monkeypatch.setattr(app_module, "is_authorized_request", _counting_is_authorized)

    shared_ip = ("10.50.0.20", 55001)
    bearer_client = TestClient(app, client=shared_ip)
    session_client = TestClient(app, client=shared_ip)
    login_res = session_client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_res.status_code == 204

    # Record max_failures - 1 failures at t=5000.0.
    for _ in range(2):
        assert (
            bearer_client.get(
                "/api/uber-agent/state",
                headers={"Authorization": "Bearer bad-token"},
            ).status_code
            == 401
        )

    # Heavy valid traffic (Bearer + session) must never accumulate failures or trigger lockout.
    for _ in range(25):
        assert session_client.get("/api/uber-agent/state").status_code == 200
        assert (
            bearer_client.get(
                "/api/uber-agent/state",
                headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
            ).status_code
            == 200
        )

    # Advance 30s and trip the 3rd failure at t=5030.0.
    clock.advance(30.0)
    assert (
        bearer_client.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer bad-token"},
        ).status_code
        == 401
    )

    calls_before_lockout = auth_check_calls
    locked_30 = bearer_client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert locked_30.status_code == 429
    assert int(locked_30.headers["Retry-After"]) == 30

    # At t=5059.5 (0.5s before oldest failures expire), Bearer is still locked with Retry-After=1
    # while the valid session cookie continues to succeed (TKT-0372).
    clock.advance(29.5)
    assert session_client.get("/api/uber-agent/state").status_code == 200
    locked_1 = bearer_client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert locked_1.status_code == 429
    assert int(locked_1.headers["Retry-After"]) == 1
    assert auth_check_calls == calls_before_lockout

    # At t=5060.0, the two t=5000.0 failures expire (only 1 remains at t=5030.0) -> immediate 200.
    clock.advance(0.5)
    assert session_client.get("/api/uber-agent/state").status_code == 200
    assert (
        bearer_client.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        ).status_code
        == 200
    )


def test_godel_concurrent_valid_and_invalid_burst_never_exceeds_max_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Concurrent mixed valid/invalid burst never exceeds max_failures 401s or leaks."""
    clear_sessions()
    clock = _FakeClock(6000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    app.state.auth_rate_limiter = AuthRateLimiter(max_failures=3, window_seconds=60.0, clock=clock)

    real_is_authorized = app_module.is_authorized_request
    auth_check_calls = 0
    calls_lock = threading.Lock()

    def _counting_is_authorized(request: Any, expected_token: str | None) -> bool:
        nonlocal auth_check_calls
        with calls_lock:
            auth_check_calls += 1
        return real_is_authorized(request, expected_token)

    monkeypatch.setattr(app_module, "is_authorized_request", _counting_is_authorized)

    shared_ip = ("10.50.0.30", 55002)
    barrier = threading.Barrier(12)

    def _send(use_valid: bool) -> int:
        token = _STRONG_TOKEN if use_valid else "wrong-concurrent-token"
        with TestClient(app, client=shared_ip) as client:
            barrier.wait(timeout=10.0)
            res = client.get(
                "/api/uber-agent/state",
                headers={"Authorization": f"Bearer {token}"},
            )
            return res.status_code

    # 8 invalid + 4 valid requests racing concurrently from the same IP.
    flags = [False] * 8 + [True] * 4
    with ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(_send, flags))

    assert statuses.count(401) == 3
    assert statuses.count(429) >= 5
    assert set(statuses) <= {200, 401, 429}

    # After the burst, the IP is definitively locked out: valid Bearer gets 429 with 0 auth calls.
    calls_after_burst = auth_check_calls
    with TestClient(app, client=shared_ip) as probe:
        res = probe.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        )
        assert res.status_code == 429
        assert int(res.headers["Retry-After"]) == 60
        assert res.headers.get("Cache-Control") == "no-store"
    assert auth_check_calls == calls_after_burst
