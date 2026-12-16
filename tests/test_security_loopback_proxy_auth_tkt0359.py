"""Regression tests for TKT-0359: require auth token on loopback and reverse-proxy binds."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import MIN_AUTH_TOKEN_LEN
from tests._test_helpers import REPO_ROOT, make_settings

_STRONG_TOKEN = "tkt0359-strong-secret-token-9a8b7c6d"
_SHORT_TOKEN = "too-short-secret-123"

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
    ["127.0.0.1", "::1", "[::1]", "localhost", "LOCALHOST", "localhost.", "127.0.0.2"],
)
@pytest.mark.parametrize(
    "bad_token",
    [
        None,
        "",
        "   ",
        " " * 30,
        "\t\n  ",
        _SHORT_TOKEN,
        "x" * (MIN_AUTH_TOKEN_LEN - 1),
        f"  {'y' * (MIN_AUTH_TOKEN_LEN - 1)}  ",
        "\u00a0" + ("z" * (MIN_AUTH_TOKEN_LEN - 1)) + "\u2003",
        "🔐" * 12,
    ],
)
def test_loopback_without_valid_token_and_without_override_fails_closed(
    caplog: pytest.LogCaptureFixture,
    host: str,
    bad_token: str | None,
) -> None:
    """AC 1 & GÖDEL: Loopback binds fail closed without a >=24-char token unless local_dev."""
    caplog.set_level(logging.DEBUG)
    settings = DashboardSettings(
        host=host,
        auth_token=bad_token,
        allow_insecure_bind=False,
        proxy_headers=False,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any(
        r.levelno >= logging.ERROR and str(MIN_AUTH_TOKEN_LEN) in r.getMessage()
        for r in caplog.records
    )
    if bad_token and bad_token.strip():
        assert all(bad_token.strip() not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "[::1]", "localhost", "127.0.0.2"])
@pytest.mark.parametrize("bad_token", [None, "   ", _SHORT_TOKEN, "🔐" * 12])
@pytest.mark.parametrize("allow_insecure_bind", [False, True])
def test_loopback_with_proxy_headers_always_requires_valid_token(
    caplog: pytest.LogCaptureFixture,
    host: str,
    bad_token: str | None,
    allow_insecure_bind: bool,
) -> None:
    """AC 2: Loopback + proxy_headers=True rejects missing/short token even with insecure flag."""
    caplog.set_level(logging.DEBUG)
    settings = DashboardSettings(
        host=host,
        auth_token=bad_token,
        allow_insecure_bind=allow_insecure_bind,
        proxy_headers=True,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.42", "100.64.0.1"])
@pytest.mark.parametrize("bad_token", [None, "   ", _SHORT_TOKEN])
@pytest.mark.parametrize("proxy_headers", [False, True])
@pytest.mark.parametrize("allow_insecure_bind", [False, True])
def test_non_loopback_always_requires_valid_token_even_with_insecure_override(
    caplog: pytest.LogCaptureFixture,
    host: str,
    bad_token: str | None,
    proxy_headers: bool,
    allow_insecure_bind: bool,
) -> None:
    """AC 3: Non-loopback hosts fail closed without a >=24-char token even with insecure flag."""
    caplog.set_level(logging.DEBUG)
    settings = DashboardSettings(
        host=host,
        auth_token=bad_token,
        allow_insecure_bind=allow_insecure_bind,
        proxy_headers=proxy_headers,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "::1", "[::1]", "localhost", "LOCALHOST", "127.0.0.2"]
)
@pytest.mark.parametrize("dev_token", [None, "   ", _SHORT_TOKEN])
def test_local_dev_loopback_override_permits_startup_with_warning_and_no_tls_warning(
    caplog: pytest.LogCaptureFixture,
    host: str,
    dev_token: str | None,
) -> None:
    """AC 4: Loopback + allow_insecure_bind=True + proxy_headers=False warns and starts."""
    caplog.set_level(logging.WARNING)
    enforce_bind_security(
        DashboardSettings(
            host=host,
            auth_token=dev_token,
            allow_insecure_bind=True,
            proxy_headers=False,
        )
    )
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "SECURITY WARNING" in msg and "NOSTROMO_HQ_ALLOW_INSECURE_BIND" in msg for msg in messages
    )
    assert not any("plaintext HTTP" in msg for msg in messages)
    if dev_token and dev_token.strip():
        assert all(dev_token.strip() not in msg for msg in messages)


@pytest.mark.parametrize(
    "placeholder",
    [
        "__REPLACE_ME__",
        "  __RePlAcE_Me__  ",
        "\u00a0changeme\u2003",
        "replace_me",
        "your-token-here",
    ],
)
@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "LOCALHOST", "127.0.0.2"])
def test_placeholder_tokens_rejected_even_in_local_dev_mode(
    caplog: pytest.LogCaptureFixture,
    placeholder: str,
    host: str,
) -> None:
    """AC 4 & GÖDEL: Placeholder tokens always fail closed before any local_dev check."""
    caplog.set_level(logging.ERROR)
    settings = DashboardSettings(
        host=host,
        auth_token=placeholder,
        allow_insecure_bind=True,
        proxy_headers=False,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any("placeholder" in r.getMessage().lower() for r in caplog.records)
    assert all(placeholder.strip() not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("host", "is_loopback"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.1.50", False),
    ],
)
@pytest.mark.parametrize("proxy_headers", [False, True])
@pytest.mark.parametrize("token", ["a" * MIN_AUTH_TOKEN_LEN, _STRONG_TOKEN, "🔐" * 24])
def test_valid_strong_token_permits_all_binds_and_scopes_tls_warning_to_non_loopback(
    caplog: pytest.LogCaptureFixture,
    host: str,
    is_loopback: bool,
    proxy_headers: bool,
    token: str,
) -> None:
    """AC 5: >=24-char token allows loopback & TLS non-loopback; plaintext non-loopback fails."""
    caplog.set_level(logging.WARNING)
    if is_loopback:
        enforce_bind_security(
            DashboardSettings(
                host=host,
                auth_token=token,
                proxy_headers=proxy_headers,
                allow_insecure_bind=False,
            )
        )
        assert caplog.records == []
        return

    # Non-loopback without TLS fails closed per TKT-0360 without leaking the token.
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(
            DashboardSettings(
                host=host,
                auth_token=token,
                proxy_headers=proxy_headers,
                allow_insecure_bind=False,
            )
        )
    assert exc_info.value.code == 2
    messages = [r.getMessage() for r in caplog.records]
    assert any("plaintext HTTP" in msg for msg in messages)
    assert all(token not in msg for msg in messages)

    # Non-loopback with strong token AND TLS succeeds silently.
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host=host,
            auth_token=token,
            proxy_headers=proxy_headers,
            allow_insecure_bind=False,
            ssl_certfile=Path("/tmp/cert.pem"),
            ssl_keyfile=Path("/tmp/key.pem"),
        )
    )
    assert caplog.records == []


def test_cli_proxy_headers_flag_and_env_both_block_tokenless_loopback_before_uvicorn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Both --proxy-headers CLI flag and NOSTROMO_HQ_PROXY_HEADERS=1 block uvicorn."""
    _clear_hq_env(monkeypatch)
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        uvicorn_calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")

    # 1. CLI --proxy-headers with allow_insecure_bind=1 and no token -> SystemExit(2).
    with pytest.raises(SystemExit) as exc_cli:
        main(["--host", "127.0.0.1", "--port", "8080", "--proxy-headers"])
    assert exc_cli.value.code == 2
    assert uvicorn_calls == []

    # 2. Env NOSTROMO_HQ_PROXY_HEADERS=1 with allow_insecure_bind=1 and no token -> SystemExit(2).
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "1")
    with pytest.raises(SystemExit) as exc_env:
        main(["--host", "127.0.0.1", "--port", "8080"])
    assert exc_env.value.code == 2
    assert uvicorn_calls == []

    # 3. Same proxy-headers mode WITH a valid >=24-char token succeeds cleanly.
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _STRONG_TOKEN)
    main(["--host", "127.0.0.1", "--port", "8080"])
    assert len(uvicorn_calls) == 1
    assert uvicorn_calls[0]["host"] == "127.0.0.1"
    assert uvicorn_calls[0]["proxy_headers"] is True


def test_create_app_rejects_unauthenticated_git_discard_and_allows_authenticated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: End-to-end create_app blocks unauthenticated POST /api/projects/<name>/git/discard."""
    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            host="127.0.0.1",
            auth_token=_STRONG_TOKEN,
            allow_insecure_bind=False,
            proxy_headers=True,
        )
    )
    spy_git_action = MagicMock(
        return_value={
            "project": "demo-app",
            "action": "discard",
            "status": "ok",
            "message": "discarded",
        }
    )
    monkeypatch.setattr("nostromo_hq.routes.project_git.run_project_git_action", spy_git_action)

    client = TestClient(app)

    # 1. Unauthenticated request is rejected with 401 before the route handler runs.
    res_unauth = client.post("/api/projects/demo-app/git/discard")
    assert res_unauth.status_code == 401
    assert res_unauth.headers.get("WWW-Authenticate") == "Bearer"
    assert spy_git_action.call_count == 0

    # 2. Authenticated Bearer request reaches the handler cleanly.
    res_auth = client.post(
        "/api/projects/demo-app/git/discard",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert res_auth.status_code == 200
    assert spy_git_action.call_count == 1


def test_systemd_unit_env_example_and_readme_reflect_mandatory_auth_policy() -> None:
    """AC 6: Systemd unit uses mandatory EnvironmentFile=; docs match tightened policy."""
    unit_text = (REPO_ROOT / "deploy" / "systemd" / "nostromo-hq.service").read_text(
        encoding="utf-8"
    )
    unit_lines = [line.strip() for line in unit_text.splitlines()]
    assert "EnvironmentFile=%h/.config/nostromo/hq.env" in unit_lines
    assert "EnvironmentFile=-%h/.config/nostromo/hq.env" not in unit_lines
    assert "NOSTROMO_HQ_AUTH_TOKEN=__REPLACE_ME__" in unit_text
    assert "Required when binding to a non-loopback host" not in unit_text

    env_text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    env_lines = env_text.splitlines()
    assert not any(line.strip().startswith("NOSTROMO_HQ_AUTH_TOKEN=") for line in env_lines)
    assert any(line.strip() == "# NOSTROMO_HQ_AUTH_TOKEN=__REPLACE_ME__" for line in env_lines)
    assert "REQUIRED by default on all binds" in env_text
    assert "NOSTROMO_HQ_PROXY_HEADERS=1" in env_text

    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "EnvironmentFile=%h/.config/nostromo/hq.env" in readme_text
    assert "NOSTROMO_HQ_ALLOW_INSECURE_BIND=1" in readme_text
    assert "NOSTROMO_HQ_PROXY_HEADERS=1" in readme_text
