"""QA GÖDEL adversarial regression tests for TKT-0372 (pre-auth lockout DoS prevention)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from nostromo_hq import security
from nostromo_hq.app import create_app
from nostromo_hq.security import (
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
    clear_sessions,
)
from tests._test_helpers import make_settings

_STRONG_TOKEN = "hq-tkt0372-godel-strong-token-9876543210"


class _FakeClock:
    def __init__(self, initial: float = 7000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_auth_app(
    tmp_path: Path,
    *,
    max_failures: int = 3,
    window_seconds: float = 60.0,
    clock: _FakeClock | None = None,
) -> Any:
    resolved_clock = clock or _FakeClock()
    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=_STRONG_TOKEN,
        )
    )
    app.state.auth_rate_limiter = AuthRateLimiter(
        max_failures=max_failures,
        window_seconds=window_seconds,
        clock=resolved_clock,
    )
    app.state.session_login_rate_limiter = AuthRateLimiter(
        max_failures=max_failures,
        window_seconds=window_seconds,
        clock=resolved_clock,
    )
    return app


def test_godel_valid_cookie_with_empty_whitespace_or_duplicate_auth_header_never_bypasses_limiter(
    tmp_path: Path,
) -> None:
    """Empty, whitespace, mixed-case, or duplicate Authorization headers bypass cookie fast-path."""
    clear_sessions()
    clock = _FakeClock(7000.0)
    app = _make_auth_app(tmp_path, max_failures=4, clock=clock)
    shared_ip = ("10.72.1.10", 57100)

    client = TestClient(app, client=shared_ip)
    assert client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204
    valid_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert valid_cookie

    # 1. Empty Authorization header + valid cookie -> 401 and counts as failure #1.
    res_empty = client.get("/api/uber-agent/state", headers={"Authorization": ""})
    assert res_empty.status_code == 401

    # 2. Whitespace-only Authorization header + valid cookie -> 401 and counts as failure #2.
    res_ws = client.get("/api/uber-agent/state", headers={"Authorization": "   \t  "})
    assert res_ws.status_code == 401

    # 3. Mixed-case non-Bearer Authorization header + valid cookie -> 401 and counts as failure #3.
    res_mixed = client.get(
        "/api/uber-agent/state",
        headers={"AuThOrIzAtIoN": "Basic dXNlcjpwYXNz"},
    )
    assert res_mixed.status_code == 401

    # 4. Duplicate Authorization headers (even both valid Bearer!) + valid cookie -> 401 (#4).
    async def _send_duplicate_auth_header() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, client=shared_ip)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as async_client:
            return await async_client.get(
                "/api/uber-agent/state",
                headers=[
                    ("cookie", f"{SESSION_COOKIE_NAME}={valid_cookie}"),
                    ("authorization", f"Bearer {_STRONG_TOKEN}"),
                    ("authorization", f"Bearer {_STRONG_TOKEN}"),
                ],
            )

    res_dup = asyncio.run(_send_duplicate_auth_header())
    assert res_dup.status_code == 401

    # 5th attempt with any Authorization header (even empty) now trips 429 on auth_rate_limiter.
    res_429 = client.get("/api/uber-agent/state", headers={"Authorization": ""})
    assert res_429.status_code == 429
    assert int(res_429.headers["Retry-After"]) == 60
    assert res_429.headers.get("Cache-Control") == "no-store"

    # Valid session cookie alone (no Authorization header) still succeeds with 200.
    assert client.get("/api/uber-agent/state").status_code == 200


def test_godel_unrelated_cookies_and_suspicious_exempt_paths_never_trip_429_or_bypass_guards(
    tmp_path: Path,
) -> None:
    """Unrelated cookies do not count; Host/CSRF guards still run before cookie fast-path."""
    clear_sessions()
    clock = _FakeClock(8000.0)
    app = _make_auth_app(tmp_path, max_failures=2, clock=clock)
    shared_ip = ("10.72.1.20", 57200)
    client = TestClient(app, client=shared_ip)

    # Unrelated cookies (no nostromo_hq_session, no Authorization) must return 401, never 429.
    for _ in range(10):
        res = client.get(
            "/api/uber-agent/state",
            headers={"Cookie": "theme=dark; other_localhost_app=xyz; csrftoken=123"},
        )
        assert res.status_code == 401
        assert res.headers.get("WWW-Authenticate") == "Bearer"
    assert app.state.auth_rate_limiter.tracked_ip_count == 0

    # Suspicious path-encoded variants of exempt routes are not exempt: bare returns 401 (no count).
    for suspicious_path in ("/api/health//", "/static/%2e%2e/api/health"):
        res_bare = client.get(suspicious_path)
        assert res_bare.status_code == 401
        assert res_bare.headers.get("WWW-Authenticate") == "Bearer"
    assert app.state.auth_rate_limiter.tracked_ip_count == 0

    # Establish a valid session, then exhaust auth_rate_limiter on the same IP.
    assert client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204
    for _ in range(2):
        assert (
            client.get(
                "/api/health//",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == 401
        )
    assert (
        client.get(
            "/api/health//",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 429
    )

    # Host-header (421) and cross-origin CSRF (403) guards MUST still run before cookie fast-path.
    res_bad_host = client.get("/api/uber-agent/state", headers={"Host": "evil.example"})
    assert res_bad_host.status_code == 421

    res_csrf = client.post(
        "/api/auth/session",
        json={"token": _STRONG_TOKEN},
        headers={"Origin": "https://evil.example"},
    )
    assert res_csrf.status_code == 403


def test_godel_bidirectional_limiter_isolation_session_expiry_and_xff_spoof_resistance(
    tmp_path: Path,
) -> None:
    """Login lockout spares valid Bearer/logout; XFF spoofing fails; expired cookie trips 429."""
    clear_sessions()
    clock = _FakeClock(9000.0)
    app = _make_auth_app(tmp_path, max_failures=3, clock=clock)
    shared_ip = ("10.72.1.30", 57300)
    client = TestClient(app, client=shared_ip)

    # Exhaust session_login_rate_limiter while rotating spoofed X-Forwarded-For headers.
    for idx in range(3):
        res = client.post(
            "/api/auth/session",
            json={"token": f"bad-login-{idx}"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
        )
        assert res.status_code == 401

    # Spoofed X-Forwarded-For cannot evade session_login_rate_limiter lockout.
    res_login_429 = client.post(
        "/api/auth/session",
        json={"token": _STRONG_TOKEN},
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert res_login_429.status_code == 429
    assert int(res_login_429.headers["Retry-After"]) == 60

    # Reverse isolation: valid Bearer token on protected route STILL works while login is limited!
    res_bearer = client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_bearer.status_code == 200

    # Exempt logout endpoint remains reachable while login is limited.
    assert client.delete("/api/auth/session").status_code == 204

    # Advance past login lockout, create a valid session, then exhaust middleware limiter.
    clock.advance(60.0)
    assert client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204
    raw_sid = client.cookies.get(SESSION_COOKIE_NAME)
    assert raw_sid

    for idx in range(3):
        res_bad = client.get(
            "/api/uber-agent/state",
            headers={
                "Authorization": f"Bearer wrong-{idx}",
                "X-Forwarded-For": f"198.51.100.{idx + 10}",
            },
        )
        assert res_bad.status_code == 401

    # Valid session works while IP is rate-limited in middleware limiter.
    assert client.get("/api/uber-agent/state").status_code == 200

    # Simulate session expiry in _SESSIONS while the IP is still rate-limited:
    # the expired cookie must fall out of the fast-path and hit 429 (never 200).
    sid_hash = security._hash_session_id(raw_sid)
    with security._SESSIONS_LOCK:
        _, token_hash = security._SESSIONS[sid_hash]
        security._SESSIONS[sid_hash] = (0.0, token_hash)

    res_expired = client.get("/api/uber-agent/state")
    assert res_expired.status_code == 429
    assert int(res_expired.headers["Retry-After"]) == 60
    assert res_expired.headers.get("Cache-Control") == "no-store"
