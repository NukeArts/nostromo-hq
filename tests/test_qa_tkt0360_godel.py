"""GÖDEL Check adversarial regression tests for TKT-0360."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import make_settings

_STRONG_TOKEN = "godel-tkt0360-strong-token-9876543210"
_SHORT_TOKEN = "short-secret-123"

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


def test_godel_proxy_headers_cannot_bypass_non_loopback_tls_requirement(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Enabling --proxy-headers on a non-loopback listener must still fail closed without TLS."""
    _clear_hq_env(monkeypatch)
    caplog.set_level(logging.WARNING)
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        uvicorn_calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _STRONG_TOKEN)
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "1")
    monkeypatch.setenv("NOSTROMO_HQ_FORWARDED_ALLOW_IPS", "127.0.0.1")

    for bad_host in ("0.0.0.0", "::"):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_info:
            main(
                [
                    "--host",
                    bad_host,
                    "--port",
                    "8091",
                    "--proxy-headers",
                    "--forwarded-allow-ips",
                    "127.0.0.1",
                ]
            )
        assert exc_info.value.code == 2
        assert uvicorn_calls == []
        assert any(
            r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage()
            for r in caplog.records
        )
        assert all(_STRONG_TOKEN not in r.getMessage() for r in caplog.records)

    # Loopback behind a local reverse proxy with --proxy-headers remains allowed silently.
    caplog.clear()
    main(["--host", "127.0.0.1", "--port", "8091", "--proxy-headers"])
    assert len(uvicorn_calls) == 1
    assert uvicorn_calls[0]["host"] == "127.0.0.1"
    assert uvicorn_calls[0]["proxy_headers"] is True
    assert caplog.records == []


@pytest.mark.parametrize(
    "host",
    [
        "",
        "   ",
        "0:0:0:0:0:0:0:0",
        "::ffff:0.0.0.0",
        "::ffff:192.168.1.10",
        "localhost.localdomain",
        "127.0.0.1.evil.com",
    ],
)
def test_godel_ambiguous_non_loopback_hosts_fail_closed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """Empty, expanded-unspecified, IPv4-mapped, and lookalike hosts must fail closed."""
    caplog.set_level(logging.WARNING)
    settings = make_settings(tmp_path, host=host, auth_token=_STRONG_TOKEN)

    caplog.clear()
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any(
        r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage() for r in caplog.records
    )


@pytest.mark.parametrize("host", ["LOCALHOST.", " 127.0.0.1 ", "[::1]", "127.255.255.254"])
def test_godel_canonical_loopback_variants_remain_silent(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """Case/whitespace/dot-normalized loopback addresses stay allowed without TLS."""
    caplog.set_level(logging.WARNING)
    settings = make_settings(tmp_path, host=host, auth_token=_STRONG_TOKEN)

    caplog.clear()
    enforce_bind_security(settings)
    assert caplog.records == []


def test_godel_whitespace_tls_flags_and_strict_override_bool_parsing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Whitespace TLS values and non-truthy override env strings must never bypass TLS guard."""
    _clear_hq_env(monkeypatch)
    caplog.set_level(logging.WARNING)
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        uvicorn_calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _STRONG_TOKEN)

    # 1. Both TLS flags whitespace-only -> normalized to None -> tls_enabled is False -> exit 2.
    caplog.clear()
    with pytest.raises(SystemExit) as ws_both_exc:
        main(
            [
                "--host",
                "0.0.0.0",
                "--ssl-certfile",
                "   ",
                "--ssl-keyfile",
                "\t",
            ]
        )
    assert ws_both_exc.value.code == 2
    assert uvicorn_calls == []
    assert any(
        r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage() for r in caplog.records
    )

    # 2. One real TLS path + one whitespace path -> rejected by DashboardSettings -> main() exit 2.
    caplog.clear()
    with pytest.raises(SystemExit) as ws_half_exc:
        main(
            [
                "--host",
                "0.0.0.0",
                "--ssl-certfile",
                str(tmp_path / "cert.pem"),
                "--ssl-keyfile",
                "   ",
            ]
        )
    assert ws_half_exc.value.code == 2
    assert uvicorn_calls == []
    assert any(
        r.levelno == logging.ERROR and "ssl_certfile and ssl_keyfile" in r.getMessage()
        for r in caplog.records
    )

    # 3. Ambiguous/non-truthy NOSTROMO_HQ_ALLOW_INSECURE_BIND values must stay fail-closed.
    for raw_override in ("", "0", "false", "no", "off", "2", "enabled"):
        monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", raw_override)
        caplog.clear()
        with pytest.raises(SystemExit) as override_exc:
            main(["--host", "0.0.0.0"])
        assert override_exc.value.code == 2
        assert uvicorn_calls == []


def test_godel_compound_violations_and_from_env_create_app_enforcement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Compound short-token+no-TLS warnings, padded placeholder rejection, and env create_app()."""
    _clear_hq_env(monkeypatch)
    caplog.set_level(logging.WARNING)
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"

    # 1a. Short token on non-loopback fails closed even with allow_insecure_bind=True (TKT-0359).
    caplog.clear()
    with pytest.raises(SystemExit) as short_exc:
        enforce_bind_security(
            DashboardSettings(
                host="0.0.0.0",
                auth_token=_SHORT_TOKEN,
                allow_insecure_bind=True,
            )
        )
    assert short_exc.value.code == 2
    assert all(_SHORT_TOKEN not in r.getMessage() for r in caplog.records)

    # 1b. Strong token + no TLS + allow_insecure_bind=True logs TLS SECURITY WARNING, no leak.
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host="0.0.0.0",
            auth_token=_STRONG_TOKEN,
            allow_insecure_bind=True,
        )
    )
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("plaintext HTTP" in msg and "SECURITY WARNING" in msg for msg in warnings)
    assert all(_STRONG_TOKEN not in r.getMessage() for r in caplog.records)

    # 2. Whitespace-padded, mixed-case placeholder token still exits 2 even with TLS + override.
    caplog.clear()
    with pytest.raises(SystemExit) as placeholder_exc:
        enforce_bind_security(
            DashboardSettings(
                host="0.0.0.0",
                auth_token="  ChAnGeMe  ",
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

    # 3. create_app(settings=None) reads env and fails closed on non-loopback HTTP.
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "0.0.0.0")
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _STRONG_TOKEN)
    caplog.clear()
    with pytest.raises(SystemExit) as env_exc:
        create_app()
    assert env_exc.value.code == 2
    assert any(
        r.levelno == logging.ERROR and "plaintext HTTP" in r.getMessage() for r in caplog.records
    )

    # 4. Adding both TLS env vars allows create_app(settings=None) to succeed cleanly.
    monkeypatch.setenv("NOSTROMO_HQ_SSL_CERTFILE", str(cert_path))
    monkeypatch.setenv("NOSTROMO_HQ_SSL_KEYFILE", str(key_path))
    caplog.clear()
    app = create_app()
    assert app.state.settings.tls_enabled is True
    assert caplog.records == []
