"""Regression tests for TKT-0360: fail closed on non-loopback plaintext HTTP."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings

_STRONG_TOKEN = "tkt0360-strong-token-0123456789abcdef"

_HQ_ENV_VARS = (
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
    for var in _HQ_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize(
    "host",
    ["0.0.0.0", "::", "[::]", "192.168.1.50", "10.0.0.5", "fe80::1", "nostromo.local"],
)
def test_non_loopback_plaintext_http_fails_closed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """AC 1: enforce_bind_security and create_app exit with code 2 on non-loopback HTTP."""
    caplog.set_level(logging.INFO)
    settings = make_settings(
        tmp_path,
        host=host,
        auth_token=_STRONG_TOKEN,
        allow_insecure_bind=False,
    )
    assert settings.tls_enabled is False

    caplog.clear()
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    error_messages = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any(
        "--ssl-certfile" in msg
        and "--ssl-keyfile" in msg
        and "reverse proxy" in msg.lower()
        and "plaintext HTTP" in msg
        for msg in error_messages
    )
    assert all(_STRONG_TOKEN not in r.getMessage() for r in caplog.records)

    caplog.clear()
    with pytest.raises(SystemExit) as app_exc:
        create_app(settings)
    assert app_exc.value.code == 2
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert all(_STRONG_TOKEN not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost"])
def test_loopback_plaintext_http_allowed_without_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """AC 2a: Loopback HTTP startup succeeds without TLS (silently with a strong token)."""
    caplog.set_level(logging.WARNING)
    caplog.clear()
    settings = make_settings(tmp_path, host=host, auth_token=_STRONG_TOKEN)
    enforce_bind_security(settings)
    app = create_app(settings)
    assert app.state.settings.host == host
    assert caplog.records == []

    # Loopback local-dev mode (tokenless + allow_insecure_bind) still emits no plaintext HTTP warn.
    caplog.clear()
    dev_settings = make_settings(tmp_path, host=host, auth_token=None, allow_insecure_bind=True)
    enforce_bind_security(dev_settings)
    dev_app = create_app(dev_settings)
    assert dev_app.state.settings.host == host
    assert not any("plaintext HTTP" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.50"])
def test_non_loopback_with_tls_and_strong_token_succeeds(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """AC 2b: Non-loopback bind with valid TLS cert/key and strong token succeeds silently."""
    caplog.set_level(logging.WARNING)
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    settings = make_settings(
        tmp_path,
        host=host,
        auth_token=_STRONG_TOKEN,
        ssl_certfile=cert_path,
        ssl_keyfile=key_path,
    )
    assert settings.tls_enabled is True

    enforce_bind_security(settings)
    app = create_app(settings)
    assert app.state.settings.tls_enabled is True
    assert caplog.records == []


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.50"])
def test_allow_insecure_bind_warns_and_allows_non_loopback_plaintext_http(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """AC 3: allow_insecure_bind=True logs SECURITY WARNING and allows non-loopback HTTP."""
    caplog.set_level(logging.WARNING)
    settings = make_settings(
        tmp_path,
        host=host,
        auth_token=_STRONG_TOKEN,
        allow_insecure_bind=True,
    )

    caplog.clear()
    enforce_bind_security(settings)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "SECURITY WARNING" in msg
        and "plaintext HTTP" in msg
        and "NOSTROMO_HQ_ALLOW_INSECURE_BIND" in msg
        for msg in warnings
    )
    assert all(_STRONG_TOKEN not in r.getMessage() for r in caplog.records)

    caplog.clear()
    app = create_app(settings)
    assert app.state.settings.allow_insecure_bind is True
    assert any(
        r.levelno == logging.WARNING and "SECURITY WARNING" in r.getMessage()
        for r in caplog.records
    )


def test_edge_cases_partial_tls_placeholder_with_tls_and_main_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 5: Partial TLS rejected, placeholder rejected even with TLS+override, main() exits 2."""
    _clear_hq_env(monkeypatch)
    caplog.set_level(logging.INFO)
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"

    # 1. Partial TLS config is rejected earlier by DashboardSettings.
    with pytest.raises(ValidationError, match="ssl_certfile and ssl_keyfile"):
        DashboardSettings(host="0.0.0.0", auth_token=_STRONG_TOKEN, ssl_certfile=cert_path)
    with pytest.raises(ValidationError, match="ssl_certfile and ssl_keyfile"):
        DashboardSettings(host="0.0.0.0", auth_token=_STRONG_TOKEN, ssl_keyfile=key_path)

    # 2. Placeholder token is still rejected even when allow_insecure_bind=True AND TLS is enabled.
    caplog.clear()
    with pytest.raises(SystemExit) as placeholder_exc:
        enforce_bind_security(
            DashboardSettings(
                host="0.0.0.0",
                auth_token="__REPLACE_ME__",
                allow_insecure_bind=True,
                ssl_certfile=cert_path,
                ssl_keyfile=key_path,
            )
        )
    assert placeholder_exc.value.code == 2
    assert any(
        r.levelno == logging.ERROR and "placeholder" in r.getMessage().lower()
        for r in caplog.records
    )

    # 3. main() exits with code 2 on non-loopback HTTP even with a strong auth token.
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        uvicorn_calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _STRONG_TOKEN)

    for bad_host in ("0.0.0.0", "::", "192.168.1.50"):
        caplog.clear()
        with pytest.raises(SystemExit) as main_exc:
            main(["--host", bad_host, "--port", "8099"])
        assert main_exc.value.code == 2
        assert uvicorn_calls == []
        assert any(
            r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage()
            for r in caplog.records
        )

    # 4. main() succeeds on non-loopback once TLS cert/key are passed.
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
        ]
    )
    assert len(uvicorn_calls) == 1
    assert uvicorn_calls[0]["host"] == "0.0.0.0"
    assert uvicorn_calls[0]["ssl_certfile"] == str(cert_path)
    assert uvicorn_calls[0]["ssl_keyfile"] == str(key_path)
