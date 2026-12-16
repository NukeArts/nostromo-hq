"""QA GÖDEL adversarial regression probes for TKT-0351."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import AuthRateLimiter, get_client_ip
from tests._test_helpers import make_settings

_STRONG_TOKEN = "hq-godel-strong-token-0123456789"


class _FakeClock:
    def __init__(self, initial: float = 5000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_auth_app(
    tmp_path: Path,
    *,
    clock: _FakeClock,
    token: str | None = _STRONG_TOKEN,
) -> Any:
    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=token,
        )
    )
    app.state.auth_rate_limiter = AuthRateLimiter(clock=clock)
    app.state.session_login_rate_limiter = AuthRateLimiter(clock=clock)
    return app


def test_godel_429_preserves_cache_control_no_store_on_root_and_protected_page_paths(
    tmp_path: Path,
) -> None:
    """GÖDEL 1: 429 on /, /agent-specs, and non-exempt /static/* keeps Cache-Control: no-store."""
    clock = _FakeClock(5000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    client = TestClient(app, client=("10.30.0.1", 53000))

    for _ in range(10):
        res = client.get("/api/uber-agent/state", headers={"Authorization": "Bearer wrong"})
        assert res.status_code == 401

    for path in ("/", "/agent-specs", "/static/../etc/passwd"):
        res_429 = client.get(path, headers={"Authorization": "Bearer wrong"})
        assert res_429.status_code == 429, f"Expected 429 for {path!r}, got {res_429.status_code}"
        assert int(res_429.headers["Retry-After"]) >= 1
        assert res_429.headers.get("Cache-Control") == "no-store", (
            f"429 on {path!r} clobbered Cache-Control to {res_429.headers.get('Cache-Control')!r}"
        )


def test_godel_429_rejections_do_not_extend_lockout_and_partial_window_recovers(
    tmp_path: Path,
) -> None:
    """GÖDEL 2: 429 must not extend lockout; pre-body 429 beats 413; partial window recovers."""
    clock = _FakeClock(6000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    client = TestClient(app, client=("10.30.0.2", 53001))

    # 5 failures at t=6000, then 5 failures at t=6030 on each limiter -> Retry-After=30.
    bad_headers = {"Authorization": "Bearer wrong"}
    for _ in range(5):
        assert client.post("/api/auth/session", json={"token": "bad"}).status_code == 401
        assert client.get("/api/uber-agent/state", headers=bad_headers).status_code == 401
    clock.advance(30.0)
    for _ in range(5):
        assert client.post("/api/auth/session", json={"token": "bad"}).status_code == 401
        assert client.get("/api/uber-agent/state", headers=bad_headers).status_code == 401

    # Repeated requests during lockout (including >8192B body) must NOT extend Retry-After.
    for delta, expected_retry in ((5.0, 25), (10.0, 15), (10.0, 5)):
        clock.advance(delta)
        res_oversized = client.post(
            "/api/auth/session",
            content=b"x" * 9000,
            headers={"Content-Type": "application/json"},
        )
        assert res_oversized.status_code == 429
        assert int(res_oversized.headers["Retry-After"]) == expected_retry

        res_mw = client.get("/api/uber-agent/state", headers=bad_headers)
        assert res_mw.status_code == 429
        assert int(res_mw.headers["Retry-After"]) == expected_retry

    # Advance to t=6060 -> first 5 expire, 5 remain from t=6030 -> valid request succeeds.
    clock.advance(5.0)
    res_ok = client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_ok.status_code == 200

    # 5 more failures at t=6060 re-trigger 429 anchored to the t=6030 batch (Retry-After=30).
    for _ in range(5):
        assert client.get("/api/uber-agent/state", headers=bad_headers).status_code == 401
    res_relimited = client.get("/api/uber-agent/state", headers=bad_headers)
    assert res_relimited.status_code == 429
    assert int(res_relimited.headers["Retry-After"]) == 30


def test_godel_form_login_query_secret_non_leakage_and_missing_client_fallback(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GÖDEL 3: Form/malformed logins rate-limit; query secrets never log; missing client works."""
    caplog.set_level(logging.WARNING)
    clock = _FakeClock(7000.0)
    app = _make_auth_app(tmp_path, clock=clock)
    client = TestClient(app, client=("10.30.0.3", 53002))

    form_secret = "form-submitted-wrong-secret-777"
    query_secret = "query-string-secret-should-not-log-888"

    # Mix form-encoded, malformed JSON, and empty body on /api/auth/session = 10 total.
    for _ in range(4):
        res = client.post("/api/auth/session", data={"token": form_secret})
        assert res.status_code == 401
    for _ in range(3):
        res = client.post(
            "/api/auth/session",
            content=b"{not-json",
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 401
    for _ in range(3):
        res = client.post("/api/auth/session", content=b"")
        assert res.status_code == 401

    res_session_429 = client.post("/api/auth/session", data={"token": form_secret})
    assert res_session_429.status_code == 429

    # Query-string secret on middleware never logs secret even on bare 401.
    res_query_401 = client.get(f"/api/uber-agent/state?token={query_secret}")
    assert res_query_401.status_code == 401

    messages = [r.getMessage() for r in caplog.records]
    assert any("10.30.0.3" in m and "/api/uber-agent/state" in m for m in messages)
    assert all(form_secret not in m and query_secret not in m for m in messages)

    # Direct unit probe for missing/whitespace client host fallback.
    fake_req_none = SimpleNamespace(client=None)
    fake_req_blank = SimpleNamespace(client=SimpleNamespace(host="   "))
    assert get_client_ip(fake_req_none) == "unknown"  # type: ignore[arg-type]
    assert get_client_ip(fake_req_blank) == "unknown"  # type: ignore[arg-type]


def test_godel_min_token_entropy_unicode_whitespace_and_ipv6_bind_boundaries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GÖDEL 4: Non-loopback ::, whitespace-only 24+ chars, and multi-byte <24 chars all exit 2."""
    caplog.set_level(logging.DEBUG)

    # IPv6 non-loopback wildcard with short token -> SystemExit(2).
    with pytest.raises(SystemExit) as exc_v6:
        enforce_bind_security(DashboardSettings(host="::", auth_token="short-v6-token"))
    assert exc_v6.value.code == 2

    # 30 whitespace characters normalize to None -> SystemExit(2).
    with pytest.raises(SystemExit) as exc_ws:
        enforce_bind_security(DashboardSettings(host="0.0.0.0", auth_token=" " * 30))
    assert exc_ws.value.code == 2

    # 12 multi-byte Unicode characters (36 UTF-8 bytes, but len == 12 < 24) -> SystemExit(2).
    short_unicode = "🔐" * 12
    assert len(short_unicode.encode("utf-8")) > 24
    with pytest.raises(SystemExit) as exc_uni:
        enforce_bind_security(DashboardSettings(host="0.0.0.0", auth_token=short_unicode))
    assert exc_uni.value.code == 2
    assert all(short_unicode not in r.getMessage() for r in caplog.records)

    # 24 Unicode characters on non-loopback with TLS -> allowed without warning.
    caplog.clear()
    strong_unicode = "🔐" * 24
    enforce_bind_security(
        DashboardSettings(
            host="::",
            auth_token=strong_unicode,
            ssl_certfile=Path("/tmp/cert.pem"),
            ssl_keyfile=Path("/tmp/key.pem"),
        )
    )
    assert not any("SECURITY WARNING" in r.getMessage() for r in caplog.records)
    assert all(strong_unicode not in r.getMessage() for r in caplog.records)

    # Non-default 127.0.0.0/8 loopback fails closed on short token unless local_dev is enabled.
    caplog.clear()
    with pytest.raises(SystemExit) as exc_loop:
        enforce_bind_security(DashboardSettings(host="127.0.0.2", auth_token="short"))
    assert exc_loop.value.code == 2

    caplog.clear()
    enforce_bind_security(
        DashboardSettings(host="127.0.0.2", auth_token="short", allow_insecure_bind=True)
    )
    assert any("SECURITY WARNING" in r.getMessage() for r in caplog.records)
