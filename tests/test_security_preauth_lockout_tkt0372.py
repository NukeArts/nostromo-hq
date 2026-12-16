"""Regression tests for TKT-0372: prevent pre-auth lockout DoS against valid sessions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.security import (
    DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES,
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
    clear_sessions,
)
from tests._test_helpers import make_settings

REPO_ROOT = Path(__file__).resolve().parents[1]
_STRONG_TOKEN = "hq-tkt0372-strong-secret-token-0123456789"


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
    max_failures: int = DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES,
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


def test_valid_session_cookie_survives_ip_rate_limit_exhaustion(tmp_path: Path) -> None:
    """AC 1: Valid session cookie (no Authorization header) returns 200 even when IP is limited."""
    clear_sessions()
    clock = _FakeClock(1000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    shared_ip = ("10.72.0.10", 51000)

    authed_browser = TestClient(app, client=shared_ip)
    attacker = TestClient(app, client=shared_ip)

    login_res = authed_browser.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_res.status_code == 204
    assert SESSION_COOKIE_NAME in authed_browser.cookies

    # Exhaust app.state.auth_rate_limiter from the same IP with 10+ bad Bearer & stale cookie hits.
    for idx in range(DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES):
        headers = (
            {"Authorization": f"Bearer wrong-token-{idx}"}
            if idx % 2 == 0
            else {"Cookie": f"{SESSION_COOKIE_NAME}=stale-cookie-{idx}"}
        )
        res = attacker.get("/api/uber-agent/state", headers=headers)
        assert res.status_code == 401

    # Confirm the IP is now rate-limited in app.state.auth_rate_limiter.
    limited_bearer = attacker.get(
        "/api/uber-agent/state",
        headers={"Authorization": "Bearer wrong-after-limit"},
    )
    assert limited_bearer.status_code == 429
    assert int(limited_bearer.headers["Retry-After"]) >= 1
    assert limited_bearer.headers.get("Cache-Control") == "no-store"

    limited_cookie = attacker.get(
        "/api/uber-agent/state",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}=stale-after-limit"},
    )
    assert limited_cookie.status_code == 429

    # Valid session cookie on the same IP continues to succeed across protected routes.
    assert authed_browser.get("/api/uber-agent/state").status_code == 200
    assert authed_browser.get("/").status_code == 200


def test_bare_credential_less_requests_return_401_and_never_trip_429(tmp_path: Path) -> None:
    """AC 2: Credential-less requests (no Authorization/cookie) return 401 and never trip 429."""
    clear_sessions()
    clock = _FakeClock(2000.0)
    app = _make_auth_app(tmp_path, max_failures=3, clock=clock)
    client = TestClient(app, client=("10.72.0.20", 52000))

    for _ in range(15):
        res_api = client.get("/api/uber-agent/state")
        assert res_api.status_code == 401
        assert res_api.headers.get("WWW-Authenticate") == "Bearer"
        assert res_api.headers.get("X-Content-Type-Options") == "nosniff"
        assert res_api.headers.get("X-Frame-Options") == "DENY"

        res_root = client.get("/")
        assert res_root.status_code == 401
        assert res_root.headers.get("WWW-Authenticate") == "Bearer"

        # Empty cookie value also carries no session credential.
        res_empty_cookie = client.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}="},
        )
        assert res_empty_cookie.status_code == 401
        assert res_empty_cookie.headers.get("WWW-Authenticate") == "Bearer"

    assert app.state.auth_rate_limiter.tracked_ip_count == 0

    # Even after the IP is rate-limited via bad Bearer attempts, bare requests still return 401.
    for _ in range(3):
        assert (
            client.get(
                "/api/uber-agent/state",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == 401
        )
    assert (
        client.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 429
    )
    bare_after_limit = client.get("/api/uber-agent/state")
    assert bare_after_limit.status_code == 401
    assert bare_after_limit.headers.get("WWW-Authenticate") == "Bearer"


def test_middleware_exhaustion_does_not_lock_out_session_login_and_login_limits_independently(
    tmp_path: Path,
) -> None:
    """AC 3: POST /api/auth/session uses a dedicated limiter isolated from middleware failures."""
    clear_sessions()
    clock = _FakeClock(3000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    assert app.state.session_login_rate_limiter is not app.state.auth_rate_limiter

    shared_ip = ("10.72.0.30", 53000)
    client = TestClient(app, client=shared_ip)

    # Exhaust middleware limiter via stale cookies and bad Bearer tokens.
    for _ in range(5):
        assert (
            client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}=expired-session"},
            ).status_code
            == 401
        )
    for _ in range(5):
        assert (
            client.get(
                "/api/uber-agent/state",
                headers={"Authorization": "Bearer bad-bearer"},
            ).status_code
            == 401
        )
    assert (
        client.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}=expired-session"},
        ).status_code
        == 429
    )

    # Legitimate login on POST /api/auth/session STILL succeeds despite middleware lockout.
    login_res = client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_res.status_code == 204
    assert SESSION_COOKIE_NAME in client.cookies
    assert client.get("/api/uber-agent/state").status_code == 200

    # Repeated bad POST /api/auth/session attempts are still rate-limited independently.
    for _ in range(DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES):
        assert client.post("/api/auth/session", json={"token": "bad-login"}).status_code == 401
    limited_login = client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert limited_login.status_code == 429
    assert int(limited_login.headers["Retry-After"]) >= 1
    assert limited_login.headers.get("Cache-Control") == "no-store"

    # Existing valid session cookie still works even while login limiter is exhausted.
    assert client.get("/api/uber-agent/state").status_code == 200


def test_session_login_falls_back_to_auth_rate_limiter_when_dedicated_absent(
    tmp_path: Path,
) -> None:
    """create_auth_session falls back to app.state.auth_rate_limiter only if dedicated is absent."""
    clear_sessions()
    clock = _FakeClock(3500.0)
    app = _make_auth_app(tmp_path, max_failures=2, clock=clock)
    delattr(app.state, "session_login_rate_limiter")

    client = TestClient(app, client=("10.72.0.35", 53500))
    for _ in range(2):
        assert client.post("/api/auth/session", json={"token": "bad-login"}).status_code == 401
    assert client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 429


def test_bad_bearer_and_stale_cookie_still_trigger_429_at_default_threshold(
    tmp_path: Path,
) -> None:
    """Invalid Authorization headers and stale cookies each trigger 429 after 10 failures."""
    clear_sessions()
    clock = _FakeClock(4000.0)
    app = _make_auth_app(tmp_path, clock=clock)

    bearer_attacker = TestClient(app, client=("10.72.0.41", 54100))
    for _ in range(DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES):
        assert (
            bearer_attacker.get(
                "/api/uber-agent/state",
                headers={"Authorization": "Bearer wrong-token"},
            ).status_code
            == 401
        )
    assert (
        bearer_attacker.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 429
    )

    cookie_attacker = TestClient(app, client=("10.72.0.42", 54200))
    for _ in range(DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES):
        assert (
            cookie_attacker.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}=stale-session-value"},
            ).status_code
            == 401
        )
    assert (
        cookie_attacker.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}=stale-session-value"},
        ).status_code
        == 429
    )


def test_godel_valid_cookie_with_auth_header_does_not_bypass_rate_limit_and_exempt_routes_ok(
    tmp_path: Path,
) -> None:
    """AC 6 GÖDEL: Valid cookie + Authorization header still rate-limits; exempt routes stay ok."""
    clear_sessions()
    clock = _FakeClock(5000.0)
    app = _make_auth_app(tmp_path, max_failures=3, clock=clock)
    client = TestClient(app, client=("10.72.0.50", 55000))

    assert client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204
    assert SESSION_COOKIE_NAME in client.cookies

    # Carrying BOTH a valid session cookie AND an invalid Authorization header must NOT bypass
    # rate-limiting: it fails with 401 and increments app.state.auth_rate_limiter.
    for _ in range(3):
        res = client.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer invalid-override"},
        )
        assert res.status_code == 401

    # 4th attempt with valid cookie + invalid Authorization header gets 429.
    res_429_bad = client.get(
        "/api/uber-agent/state",
        headers={"Authorization": "Bearer invalid-override"},
    )
    assert res_429_bad.status_code == 429
    assert int(res_429_bad.headers["Retry-After"]) == 60
    assert res_429_bad.headers.get("Cache-Control") == "no-store"

    # Valid cookie + valid Authorization header also gets 429 (no Bearer token oracle).
    res_429_valid_bearer = client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_429_valid_bearer.status_code == 429

    # Valid cookie WITHOUT Authorization header still succeeds (200).
    assert client.get("/api/uber-agent/state").status_code == 200

    # Exempt routes remain reachable regardless of middleware rate-limit state.
    assert client.get("/login").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.delete("/api/auth/session").status_code == 204


def test_reverse_proxy_docs_in_systemd_unit_and_env_example() -> None:
    """AC 4: systemd unit & .env.example document proxy flags and X-Forwarded-For warning."""
    unit_text = (REPO_ROOT / "deploy" / "systemd" / "nostromo-hq.service").read_text(
        encoding="utf-8"
    )
    # Loopback-safe default ExecStart remains active (without --proxy-headers).
    active_exec_lines = [
        line.strip() for line in unit_text.splitlines() if line.strip().startswith("ExecStart=")
    ]
    assert active_exec_lines == ["ExecStart=%h/.local/bin/nostromo-hq --host 127.0.0.1 --port 8080"]
    assert "--proxy-headers --forwarded-allow-ips=127.0.0.1" in unit_text
    assert "X-Forwarded-For" in unit_text
    assert "overwrite" in unit_text.lower()

    env_text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "NOSTROMO_HQ_PROXY_HEADERS" in env_text
    assert "NOSTROMO_HQ_FORWARDED_ALLOW_IPS" in env_text
    assert "--proxy-headers --forwarded-allow-ips=127.0.0.1" in env_text
    assert "X-Forwarded-For" in env_text
    assert "overwrite" in env_text.lower()
