"""GÖDEL Check adversarial regression tests for TKT-0352."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import Request
from fastapi.testclient import TestClient

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import SESSION_COOKIE_NAME, is_https_request
from tests._test_helpers import make_settings

_TEST_TOKEN = "godel-tkt0352-token-9f8e7d6c"

_ENV_VARS = (
    "NOSTROMO_HQ_HOST",
    "NOSTROMO_HQ_PORT",
    "NOSTROMO_HQ_AUTH_TOKEN",
    "NOSTROMO_HQ_ALLOW_INSECURE_BIND",
    "NOSTROMO_HQ_SSL_CERTFILE",
    "NOSTROMO_HQ_SSL_KEYFILE",
    "NOSTROMO_HQ_PROXY_HEADERS",
    "NOSTROMO_HQ_FORWARDED_ALLOW_IPS",
)


def _clear_hq_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def test_godel_uvicorn_config_accepts_exact_main_kwargs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Real uvicorn.Config accepts the exact kwargs emitted by main() without mock drift."""
    _clear_hq_env(monkeypatch)
    captured: list[tuple[Any, dict[str, Any]]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        captured.append((app, kwargs))

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    # 1. Default loopback HTTP
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    main(["--host", "127.0.0.1", "--port", "8086"])
    app_http, kwargs_http = captured[-1]
    cfg_http = uvicorn.Config(app_http, **kwargs_http)
    assert cfg_http.proxy_headers is False
    assert cfg_http.ssl_certfile is None
    assert cfg_http.ssl_keyfile is None

    # 2. Full TLS + proxy headers + forwarded_allow_ips
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_text("placeholder-cert", encoding="utf-8")
    key_path.write_text("placeholder-key", encoding="utf-8")
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)

    main(
        [
            "--host",
            "0.0.0.0",
            "--port",
            "8445",
            "--ssl-certfile",
            str(cert_path),
            "--ssl-keyfile",
            str(key_path),
            "--proxy-headers",
            "--forwarded-allow-ips",
            "127.0.0.1,::1",
        ]
    )
    app_tls, kwargs_tls = captured[-1]
    cfg_tls = uvicorn.Config(app_tls, **kwargs_tls)
    assert cfg_tls.proxy_headers is True
    assert cfg_tls.forwarded_allow_ips == "127.0.0.1,::1"
    assert cfg_tls.ssl_certfile == str(cert_path)
    assert cfg_tls.ssl_keyfile == str(key_path)


def test_godel_mixed_env_cli_tls_and_whitespace_override_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Whitespace overrides fail closed; mixed env/CLI pairs and tilde paths work."""
    _clear_hq_env(monkeypatch)
    calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"

    # 1. Both env vars set, CLI passes whitespace for --ssl-certfile -> fails closed.
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", str(cert_path))
    monkeypatch.setenv("NOSTROMO_HQ_SSL_KEYFILE", str(key_path))
    with pytest.raises(SystemExit) as exc_info:
        main(["--ssl-certfile", "   "])
    assert exc_info.value.code == 2
    assert calls == []

    # 2. Whitespace-only env cert + real env key -> fails closed.
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", "   ")
    monkeypatch.setenv("NOSTROMO_HQ_SSL_KEYFILE", str(key_path))
    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2
    assert calls == []

    # 3. Mixed source pair (cert from env, key from CLI) + whitespace forwarded_allow_ips omitted.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", str(cert_path))
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "0")
    monkeypatch.setenv("NOSTROMO_HQ_FORWARDED_ALLOW_IPS", "   ")
    main(["--ssl-keyfile", str(key_path), "--proxy-headers"])
    assert calls[-1]["ssl_certfile"] == str(cert_path)
    assert calls[-1]["ssl_keyfile"] == str(key_path)
    assert calls[-1]["proxy_headers"] is True
    assert "forwarded_allow_ips" not in calls[-1]

    # 4. Tilde paths expand cleanly before reaching Uvicorn.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    main(["--ssl-certfile", "~/tls/cert.pem", "--ssl-keyfile", "~/tls/key.pem"])
    assert not calls[-1]["ssl_certfile"].startswith("~")
    assert not calls[-1]["ssl_keyfile"].startswith("~")
    assert calls[-1]["ssl_certfile"] == str(Path.home() / "tls" / "cert.pem")
    assert calls[-1]["ssl_keyfile"] == str(Path.home() / "tls" / "key.pem")


def test_godel_form_login_and_alt_proxy_headers_cannot_spoof_secure_cookie(
    tmp_path: Path,
) -> None:
    """Form login 303 redirect and scheme case-folding ignore all spoofed proxy headers."""
    app = create_app(make_settings(tmp_path, auth_token=_TEST_TOKEN))
    spoof_headers = {
        "X-Forwarded-Proto": "https",
        "Forwarded": "for=192.0.2.1;proto=https;by=203.0.113.1",
        "X-Forwarded-Ssl": "on",
        "Front-End-Https": "on",
        "X-Url-Scheme": "https",
    }

    http_client = TestClient(app, base_url="http://testserver")
    res_http = http_client.post(
        "/api/auth/session",
        data={"token": _TEST_TOKEN},
        headers=spoof_headers,
        follow_redirects=False,
    )
    assert res_http.status_code == 303
    cookie_http = res_http.headers.get("set-cookie", "").lower()
    assert f"{SESSION_COOKIE_NAME}=" in cookie_http
    assert "; secure" not in cookie_http

    https_client = TestClient(app, base_url="https://testserver")
    res_https = https_client.post(
        "/api/auth/session",
        data={"token": _TEST_TOKEN},
        headers={"X-Forwarded-Proto": "http", "Forwarded": "proto=http"},
        follow_redirects=False,
    )
    assert res_https.status_code == 303
    cookie_https = res_https.headers.get("set-cookie", "").lower()
    assert f"{SESSION_COOKIE_NAME}=" in cookie_https
    assert "; secure" in cookie_https

    # Case-insensitive scheme handling and non-HTTPS schemes.
    for scheme, expected in (
        ("HTTPS", True),
        ("HtTpS", True),
        ("http", False),
        ("ws", False),
        ("wss", False),
        ("", False),
    ):
        req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/auth/session",
                "raw_path": b"/api/auth/session",
                "headers": [
                    (b"host", b"testserver"),
                    (b"x-forwarded-proto", b"https"),
                ],
                "query_string": b"",
                "scheme": scheme,
                "server": ("127.0.0.1", 8080),
            }
        )
        assert is_https_request(req) is expected


def test_godel_ipv6_bind_security_matrix_and_no_raw_forwarded_header_reads(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """IPv6 non-loopback binds warn without TLS; loopback stays silent; no raw forwarded reads."""
    caplog.set_level(logging.WARNING)

    # Loopback variants (IPv4, IPv6, bracketed IPv6, uppercase localhost) stay silent without TLS.
    for loopback_host in ("127.0.0.1", "127.0.0.2", "::1", "[::1]", "LOCALHOST"):
        caplog.clear()
        enforce_bind_security(DashboardSettings(host=loopback_host, auth_token=_TEST_TOKEN))
        assert caplog.records == [], f"Unexpected warning for loopback host {loopback_host!r}"

    # Non-loopback IPv6 binds without TLS fail closed (SystemExit(2)) by default.
    for non_loopback_host in ("::", "fe80::1"):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_info:
            enforce_bind_security(DashboardSettings(host=non_loopback_host, auth_token=_TEST_TOKEN))
        assert exc_info.value.code == 2
        assert any(
            r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage()
            for r in caplog.records
        ), f"Missing plaintext HTTP error for non-loopback host {non_loopback_host!r}"

        # With explicit allow_insecure_bind=True, warns and allows startup.
        caplog.clear()
        enforce_bind_security(
            DashboardSettings(
                host=non_loopback_host,
                auth_token=_TEST_TOKEN,
                allow_insecure_bind=True,
            )
        )
        assert any(
            r.levelno == logging.WARNING
            and "SECURITY WARNING" in r.getMessage()
            and "plaintext HTTP" in r.getMessage()
            for r in caplog.records
        ), f"Missing plaintext HTTP warning for overridden host {non_loopback_host!r}"

    # Non-loopback IPv6 bind WITH auth_token AND TLS is silent.
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host="::",
            auth_token=_TEST_TOKEN,
            ssl_certfile=Path("/tmp/cert.pem"),
            ssl_keyfile=Path("/tmp/key.pem"),
        )
    )
    assert caplog.records == []

    # Static source invariant: no src/nostromo_hq/*.py module reads raw forwarded headers.
    src_root = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq"
    forbidden_header_read = re.compile(
        r"""headers\.get\(\s*["'](?:x-forwarded-proto|x-forwarded-ssl|front-end-https|x-url-scheme|forwarded)["']""",
        re.IGNORECASE,
    )
    for py_file in sorted(src_root.rglob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        assert not forbidden_header_read.search(content), (
            f"Raw proxy header read found in {py_file.relative_to(src_root)}"
        )
