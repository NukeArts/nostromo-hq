"""Regression tests for TKT-0352: TLS/proxy-header CLI options and X-Forwarded-Proto hardening."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from nostromo_hq import build_parser, main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import SESSION_COOKIE_NAME, is_https_request
from tests._test_helpers import make_settings

_TEST_TOKEN = "tkt0352-test-token-7a6b5c4d"


def _make_asgi_request(
    *,
    scheme: str = "http",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/session",
            "raw_path": b"/api/auth/session",
            "headers": headers or [],
            "query_string": b"",
            "scheme": scheme,
            "server": ("127.0.0.1", 8080),
        }
    )


def test_is_https_request_ignores_spoofed_forwarded_headers() -> None:
    """is_https_request() relies solely on ASGI request.url.scheme."""
    http_plain = _make_asgi_request(scheme="http")
    assert is_https_request(http_plain) is False

    http_spoofed_xfp = _make_asgi_request(
        scheme="http",
        headers=[(b"x-forwarded-proto", b"https")],
    )
    assert is_https_request(http_spoofed_xfp) is False

    http_spoofed_multi = _make_asgi_request(
        scheme="http",
        headers=[
            (b"x-forwarded-proto", b"https, http"),
            (b"forwarded", b"proto=https"),
        ],
    )
    assert is_https_request(http_spoofed_multi) is False

    https_direct = _make_asgi_request(scheme="https")
    assert is_https_request(https_direct) is True

    https_with_spoofed_http_header = _make_asgi_request(
        scheme="https",
        headers=[(b"x-forwarded-proto", b"http")],
    )
    assert is_https_request(https_with_spoofed_http_header) is True


def test_auth_session_secure_cookie_flag_follows_scheme_not_x_forwarded_proto(
    tmp_path: Path,
) -> None:
    """POST/DELETE /api/auth/session set Secure cookie flag strictly from request.url.scheme."""
    app = create_app(make_settings(tmp_path, auth_token=_TEST_TOKEN))

    http_client = TestClient(app, base_url="http://testserver")
    res_post_spoofed = http_client.post(
        "/api/auth/session",
        json={"token": _TEST_TOKEN},
        headers={"X-Forwarded-Proto": "https", "Forwarded": "proto=https"},
    )
    assert res_post_spoofed.status_code == 204
    set_cookie_http = res_post_spoofed.headers.get("set-cookie", "").lower()
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie_http
    assert "; secure" not in set_cookie_http

    res_del_spoofed = http_client.delete(
        "/api/auth/session",
        headers={"X-Forwarded-Proto": "https", "Forwarded": "proto=https"},
    )
    assert res_del_spoofed.status_code == 204
    del_cookie_http = res_del_spoofed.headers.get("set-cookie", "").lower()
    assert SESSION_COOKIE_NAME in del_cookie_http
    assert "; secure" not in del_cookie_http

    https_client = TestClient(app, base_url="https://testserver")
    res_post_https = https_client.post(
        "/api/auth/session",
        json={"token": _TEST_TOKEN},
        headers={"X-Forwarded-Proto": "http"},
    )
    assert res_post_https.status_code == 204
    set_cookie_https = res_post_https.headers.get("set-cookie", "").lower()
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie_https
    assert "; secure" in set_cookie_https

    res_del_https = https_client.delete(
        "/api/auth/session",
        headers={"X-Forwarded-Proto": "http"},
    )
    assert res_del_https.status_code == 204
    del_cookie_https = res_del_https.headers.get("set-cookie", "").lower()
    assert SESSION_COOKIE_NAME in del_cookie_https
    assert "; secure" in del_cookie_https


def test_build_parser_defaults_and_tls_proxy_flags() -> None:
    """build_parser() exposes TLS and proxy-header options with safe defaults."""
    parser = build_parser()
    defaults = parser.parse_args([])
    assert defaults.host is None
    assert defaults.port is None
    assert defaults.ssl_certfile is None
    assert defaults.ssl_keyfile is None
    assert defaults.proxy_headers is False
    assert defaults.forwarded_allow_ips is None

    parsed = parser.parse_args(
        [
            "--host",
            "0.0.0.0",
            "--port",
            "8443",
            "--ssl-certfile",
            "/etc/ssl/cert.pem",
            "--ssl-keyfile",
            "/etc/ssl/key.pem",
            "--proxy-headers",
            "--forwarded-allow-ips",
            "127.0.0.1,::1",
        ]
    )
    assert parsed.host == "0.0.0.0"
    assert parsed.port == 8443
    assert parsed.ssl_certfile == "/etc/ssl/cert.pem"
    assert parsed.ssl_keyfile == "/etc/ssl/key.pem"
    assert parsed.proxy_headers is True
    assert parsed.forwarded_allow_ips == "127.0.0.1,::1"


def test_main_wires_tls_and_proxy_options_to_uvicorn_and_logs_scheme(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """main() passes proxy_headers=False by default and forwards TLS/proxy options accurately."""
    caplog.set_level(logging.INFO)
    for var in (
        "NOSTROMO_HQ_HOST",
        "NOSTROMO_HQ_PORT",
        "NOSTROMO_HQ_AUTH_TOKEN",
        "NOSTROMO_HQ_ALLOW_INSECURE_BIND",
        "NOSTROMO_HQ_SSL_CERTFILE",
        "NOSTROMO_HQ_SSL_KEYFILE",
        "NOSTROMO_HQ_PROXY_HEADERS",
        "NOSTROMO_HQ_FORWARDED_ALLOW_IPS",
    ):
        monkeypatch.delenv(var, raising=False)

    calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    # Default loopback HTTP with valid token: proxy_headers=False, no TLS or forwarded_allow_ips.
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    caplog.clear()
    main(["--host", "127.0.0.1", "--port", "8085"])
    assert calls[-1] == {
        "host": "127.0.0.1",
        "port": 8085,
        "log_level": "info",
        "proxy_headers": False,
    }
    assert any("http://127.0.0.1:8085" in r.getMessage() for r in caplog.records)

    # Full TLS + proxy headers + forwarded_allow_ips via CLI flags.
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    caplog.clear()
    main(
        [
            "--host",
            "0.0.0.0",
            "--port",
            "8443",
            "--ssl-certfile",
            str(cert_path),
            "--ssl-keyfile",
            str(key_path),
            "--proxy-headers",
            "--forwarded-allow-ips",
            "127.0.0.1",
        ]
    )
    assert calls[-1] == {
        "host": "0.0.0.0",
        "port": 8443,
        "log_level": "info",
        "proxy_headers": True,
        "ssl_certfile": str(cert_path),
        "ssl_keyfile": str(key_path),
        "forwarded_allow_ips": "127.0.0.1",
    }
    assert any("https://0.0.0.0:8443" in r.getMessage() for r in caplog.records)
    assert not any(
        r.levelno >= logging.WARNING and "plaintext HTTP" in r.getMessage() for r in caplog.records
    )

    # Env var fallback works for TLS and proxy options.
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", str(cert_path))
    monkeypatch.setenv("NOSTROMO_HQ_SSL_KEYFILE", str(key_path))
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "1")
    monkeypatch.setenv("NOSTROMO_HQ_FORWARDED_ALLOW_IPS", "10.0.0.1")
    caplog.clear()
    main(["--host", "127.0.0.1", "--port", "8444"])
    assert calls[-1] == {
        "host": "127.0.0.1",
        "port": 8444,
        "log_level": "info",
        "proxy_headers": True,
        "ssl_certfile": str(cert_path),
        "ssl_keyfile": str(key_path),
        "forwarded_allow_ips": "10.0.0.1",
    }
    assert any("https://127.0.0.1:8444" in r.getMessage() for r in caplog.records)


def test_partial_tls_configuration_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Partial SSL cert/key config fails closed and never silently starts plaintext HTTP."""
    caplog.set_level(logging.ERROR)
    for var in (
        "NOSTROMO_HQ_SSL_CERTFILE",
        "NOSTROMO_HQ_SSL_KEYFILE",
        "NOSTROMO_HQ_PROXY_HEADERS",
        "NOSTROMO_HQ_FORWARDED_ALLOW_IPS",
    ):
        monkeypatch.delenv(var, raising=False)

    uvicorn_called = False

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        nonlocal uvicorn_called
        del app, kwargs
        uvicorn_called = True

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    # Direct DashboardSettings validation rejects partial TLS.
    with pytest.raises(ValidationError, match="ssl_certfile and ssl_keyfile"):
        DashboardSettings(ssl_certfile=Path("/tmp/cert.pem"))
    with pytest.raises(ValidationError, match="ssl_certfile and ssl_keyfile"):
        DashboardSettings(ssl_keyfile=Path("/tmp/key.pem"))

    # CLI partial TLS fails with SystemExit(2) and never invokes uvicorn.run.
    for argv in (
        ["--ssl-certfile", "/tmp/cert.pem"],
        ["--ssl-keyfile", "/tmp/key.pem"],
    ):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_info:
            main(argv)
        assert exc_info.value.code == 2
        assert uvicorn_called is False
        assert any(r.levelno >= logging.ERROR for r in caplog.records)

    # Env-only partial TLS also fails closed.
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", "/tmp/cert.pem")
    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2
    assert uvicorn_called is False


def test_enforce_bind_security_warns_on_non_loopback_cleartext_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """enforce_bind_security() rejects non-loopback HTTP unless overridden; loopback/TLS silent."""
    caplog.set_level(logging.WARNING)

    # 1. Loopback with strong token and without TLS -> silent.
    caplog.clear()
    enforce_bind_security(DashboardSettings(host="127.0.0.1", auth_token=_TEST_TOKEN))
    assert caplog.records == []

    # 2. Non-loopback with auth_token and NO TLS -> fails closed with SystemExit(2) + ERROR.
    caplog.clear()
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(DashboardSettings(host="0.0.0.0", auth_token=_TEST_TOKEN))
    assert exc_info.value.code == 2
    assert any(
        r.levelno == logging.ERROR
        and "plaintext HTTP" in r.getMessage()
        and "--ssl-certfile" in r.getMessage()
        and "--ssl-keyfile" in r.getMessage()
        and "tailscale serve" in r.getMessage()
        for r in caplog.records
    )

    # 3. Non-loopback with auth_token AND TLS -> silent.
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host="0.0.0.0",
            auth_token=_TEST_TOKEN,
            ssl_certfile=Path("/tmp/cert.pem"),
            ssl_keyfile=Path("/tmp/key.pem"),
        )
    )
    assert caplog.records == []

    # 4. Non-loopback without auth_token and without allow_insecure_bind -> SystemExit(2).
    caplog.clear()
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(
            DashboardSettings(
                host="0.0.0.0",
                ssl_certfile=Path("/tmp/cert.pem"),
                ssl_keyfile=Path("/tmp/key.pem"),
            )
        )
    assert exc_info.value.code == 2

    # 5. Non-loopback without token fails closed even with allow_insecure_bind (TKT-0359);
    #    loopback local_dev logs SECURITY WARNING without a non-loopback plaintext HTTP warning.
    caplog.clear()
    with pytest.raises(SystemExit) as exc_non_loop:
        enforce_bind_security(DashboardSettings(host="0.0.0.0", allow_insecure_bind=True))
    assert exc_non_loop.value.code == 2

    caplog.clear()
    enforce_bind_security(DashboardSettings(host="127.0.0.1", allow_insecure_bind=True))
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "SECURITY WARNING" in m
        and "NOSTROMO_HQ_AUTH_TOKEN" in m
        and "NOSTROMO_HQ_ALLOW_INSECURE_BIND" in m
        for m in messages
    )
    assert not any("plaintext HTTP" in m for m in messages)

    # 6. Non-loopback with strong token, allow_insecure_bind, no TLS -> TLS SECURITY WARNING.
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(host="0.0.0.0", auth_token=_TEST_TOKEN, allow_insecure_bind=True)
    )
    tls_messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "SECURITY WARNING" in m and "plaintext HTTP" in m and "NOSTROMO_HQ_ALLOW_INSECURE_BIND" in m
        for m in tls_messages
    )
