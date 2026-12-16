"""QA GÖDEL Check adversarial regression tests for TKT-0359."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    MIN_AUTH_TOKEN_LEN,
    SESSION_COOKIE_NAME,
    clear_sessions,
)
from tests._test_helpers import REPO_ROOT, make_settings

_STRONG_TOKEN = "qa-godel-tkt0359-strong-token-9876543210"
_SHORT_TOKEN = "short-dev-tok"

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
    "non_loopback_edge",
    [
        "::ffff:0.0.0.0",
        "::ffff:192.168.1.50",
        "",
        "   ",
        "localhost.evil.com",
        "127.0.0.1.nip.io",
        "0.0.0.0",
    ],
)
def test_godel_ipv4_mapped_nonloopback_empty_and_spoofed_hosts_fail_closed(
    non_loopback_edge: str,
) -> None:
    """GÖDEL Probe 1a: Non-loopback IPv4-mapped, empty, and lookalike hosts fail closed."""
    settings = DashboardSettings(
        host=non_loopback_edge,
        auth_token=None,
        allow_insecure_bind=True,
        proxy_headers=False,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2


@pytest.mark.parametrize(
    "noncanonical_loopback",
    [
        "0:0:0:0:0:0:0:1",
        "[0:0:0:0:0:0:0:1]",
        "::ffff:127.0.0.1",
        "[::ffff:127.0.0.1]",
        "  127.0.0.1  ",
        "127.255.255.254",
    ],
)
def test_godel_noncanonical_loopback_enforces_token_and_proxy_headers_boundaries(
    caplog: pytest.LogCaptureFixture,
    noncanonical_loopback: str,
) -> None:
    """GÖDEL Probe 1b: Expanded IPv6, padded, and high 127/8 loopback obey all auth gates."""
    # Default (no override) fails closed without token.
    with pytest.raises(SystemExit) as exc_default:
        enforce_bind_security(DashboardSettings(host=noncanonical_loopback, auth_token=None))
    assert exc_default.value.code == 2

    # proxy_headers=True + allow_insecure_bind=True still fails closed without token.
    with pytest.raises(SystemExit) as exc_proxy:
        enforce_bind_security(
            DashboardSettings(
                host=noncanonical_loopback,
                auth_token=None,
                allow_insecure_bind=True,
                proxy_headers=True,
            )
        )
    assert exc_proxy.value.code == 2

    # Valid >=24-char token + allow_insecure_bind=True on loopback is completely silent.
    caplog.set_level(logging.WARNING)
    caplog.clear()
    enforce_bind_security(
        DashboardSettings(
            host=noncanonical_loopback,
            auth_token=_STRONG_TOKEN,
            allow_insecure_bind=True,
            proxy_headers=False,
        )
    )
    assert caplog.records == []


def test_godel_env_cli_proxy_precedence_truthy_variants_and_whitespace_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 2: CLI/env cross-overrides and truthy proxy flags always fail closed."""
    uvicorn_calls: list[dict[str, Any]] = []

    def fake_uvicorn_run(app: Any, **kwargs: Any) -> None:
        del app
        uvicorn_calls.append(kwargs)

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    # 1. CLI --proxy-headers overrides NOSTROMO_HQ_PROXY_HEADERS=0 and defeats insecure override.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "0")
    with pytest.raises(SystemExit) as exc_cli_override:
        main(["--host", "127.0.0.1", "--port", "8080", "--proxy-headers"])
    assert exc_cli_override.value.code == 2
    assert uvicorn_calls == []

    # 2. All truthy NOSTROMO_HQ_PROXY_HEADERS spellings defeat NOSTROMO_HQ_ALLOW_INSECURE_BIND=1.
    for truthy_val in ("true", "TRUE", "  Yes  ", "on"):
        _clear_hq_env(monkeypatch)
        monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
        monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", truthy_val)
        with pytest.raises(SystemExit) as exc_truthy:
            main(["--host", "127.0.0.1", "--port", "8080"])
        assert exc_truthy.value.code == 2
        assert uvicorn_calls == []

    # 3. CLI --host 0.0.0.0 overrides loopback NOSTROMO_HQ_HOST and rejects insecure override.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "127.0.0.1")
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    with pytest.raises(SystemExit) as exc_host_override:
        main(["--host", "0.0.0.0", "--port", "8080"])
    assert exc_host_override.value.code == 2
    assert uvicorn_calls == []

    # 4. Control/whitespace-padded placeholder token fails closed even in local_dev=True.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", "\t__REPLACE_ME__\n")
    with pytest.raises(SystemExit) as exc_placeholder:
        main(["--host", "127.0.0.1", "--port", "8080"])
    assert exc_placeholder.value.code == 2
    assert uvicorn_calls == []

    # 5. Whitespace-padded 23-char token stripped below MIN_AUTH_TOKEN_LEN fails closed in proxy.
    _clear_hq_env(monkeypatch)
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    monkeypatch.setenv("NOSTROMO_HQ_PROXY_HEADERS", "1")
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", f"\n{'k' * (MIN_AUTH_TOKEN_LEN - 1)}\t")
    with pytest.raises(SystemExit) as exc_padded_short:
        main(["--host", "127.0.0.1", "--port", "8080"])
    assert exc_padded_short.value.code == 2
    assert uvicorn_calls == []


def test_godel_zero_arg_create_app_and_real_subprocess_fail_closed_without_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 3: Zero-arg create_app and out-of-process CLI exit(2) before any wiring."""
    _clear_hq_env(monkeypatch)
    isolated_dir = tmp_path / "untouched-state"
    monkeypatch.setenv("NOSTROMO_HQ_SECURITY_LOOPS_DIR", str(isolated_dir / "sec-loops"))
    monkeypatch.setenv("NOSTROMO_HQ_METRICS_DB", str(isolated_dir / "metrics.db"))

    wire_spy = MagicMock()
    monkeypatch.setattr("nostromo_hq.app._wire_managers", wire_spy)

    with pytest.raises(SystemExit) as exc_info:
        create_app()
    assert exc_info.value.code == 2
    assert wire_spy.call_count == 0
    assert not isolated_dir.exists()

    # Out-of-process CLI invocation with clean env (no mocks) must fail closed with code 2.
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("NOSTROMO_HQ_")}
    proc_loopback = subprocess.run(
        [sys.executable, "-c", "from nostromo_hq import main; main(['--host', '127.0.0.1'])"],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc_loopback.returncode == 2
    assert "NOSTROMO_HQ_AUTH_TOKEN" in proc_loopback.stderr

    # Out-of-process proxy-headers + allow_insecure_bind=1 must also fail closed with code 2.
    proxy_env = {**clean_env, "NOSTROMO_HQ_ALLOW_INSECURE_BIND": "1"}
    proc_proxy = subprocess.run(
        [
            sys.executable,
            "-c",
            "from nostromo_hq import main; main(['--host', '127.0.0.1', '--proxy-headers'])",
        ],
        env=proxy_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc_proxy.returncode == 2
    assert "NOSTROMO_HQ_AUTH_TOKEN" in proc_proxy.stderr


def test_godel_local_dev_short_token_still_enforces_http_auth_and_reverse_proxy_privileged_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GÖDEL Probe 4: local_dev short token still enforces auth; proxy mode guards all mutations."""
    clear_sessions()
    try:
        # Part A: local_dev=True + short non-placeholder token warns but STILL enforces HTTP auth.
        caplog.set_level(logging.WARNING)
        caplog.clear()
        dev_app = create_app(
            make_settings(
                tmp_path / "dev",
                projects=("demo-app",),
                host="127.0.0.1",
                auth_token=_SHORT_TOKEN,
                allow_insecure_bind=True,
                proxy_headers=False,
            )
        )
        assert any("SECURITY WARNING" in r.getMessage() for r in caplog.records)
        assert all(_SHORT_TOKEN not in r.getMessage() for r in caplog.records)

        spy_git = MagicMock(
            return_value={
                "project": "demo-app",
                "action": "discard",
                "status": "ok",
                "message": "ok",
            }
        )
        monkeypatch.setattr("nostromo_hq.routes.project_git.run_project_git_action", spy_git)

        dev_client = TestClient(dev_app)
        assert dev_client.post("/api/projects/demo-app/git/discard").status_code == 401
        assert spy_git.call_count == 0
        assert (
            dev_client.post(
                "/api/projects/demo-app/git/discard",
                headers={"Authorization": f"Bearer {_SHORT_TOKEN}"},
            ).status_code
            == 200
        )
        assert spy_git.call_count == 1

        # Part B: Loopback + proxy_headers=True + strong token protects all privileged routes
        # and enforces session cookie issuance/revocation and forged-header rejection.
        spy_git.reset_mock()
        proxy_app = create_app(
            make_settings(
                tmp_path / "proxy",
                projects=("demo-app",),
                host="127.0.0.1",
                auth_token=_STRONG_TOKEN,
                allow_insecure_bind=False,
                proxy_headers=True,
            )
        )
        client = TestClient(proxy_app, base_url="https://127.0.0.1")

        # Public health check stays reachable; privileged endpoints require auth.
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/dashboard").status_code == 401
        assert client.post("/api/projects/demo-app/git/discard").status_code == 401
        assert (
            client.post(
                "/api/uber-agent/messages",
                json={"message": "ping"},
            ).status_code
            == 401
        )
        assert spy_git.call_count == 0

        # Forged credentials: Basic scheme and raw-token cookie are both rejected.
        assert (
            client.post(
                "/api/projects/demo-app/git/discard",
                headers={"Authorization": f"Basic {_STRONG_TOKEN}"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/projects/demo-app/git/discard",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={_STRONG_TOKEN}"},
            ).status_code
            == 401
        )
        assert spy_git.call_count == 0

        # Session login over HTTPS issues Secure + HttpOnly + SameSite=Strict cookie.
        login_res = client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
        assert login_res.status_code == 204
        set_cookie = login_res.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=strict" in set_cookie
        assert "secure" in set_cookie

        # Authenticated session cookie allows the privileged route, and DELETE revokes it.
        assert client.post("/api/projects/demo-app/git/discard").status_code == 200
        assert spy_git.call_count == 1
        assert client.delete("/api/auth/session").status_code == 204
        assert client.post("/api/projects/demo-app/git/discard").status_code == 401
        assert spy_git.call_count == 1
    finally:
        clear_sessions()


def test_godel_systemd_unit_mandatory_env_file_and_env_example_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Probe 5: Systemd unit uses mandatory EnvironmentFile; .env.example fails closed."""
    unit_text = (REPO_ROOT / "deploy" / "systemd" / "nostromo-hq.service").read_text(
        encoding="utf-8"
    )
    env_file_directives = [
        line.strip()
        for line in unit_text.splitlines()
        if line.strip()
        and not line.strip().startswith("#")
        and line.strip().startswith("EnvironmentFile=")
    ]
    assert env_file_directives == ["EnvironmentFile=%h/.config/nostromo/hq.env"]

    # Simulate systemd loading .env.example verbatim into process environment.
    _clear_hq_env(monkeypatch)
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for raw_line in env_example.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        monkeypatch.setenv(key.strip(), value.strip())

    settings = DashboardSettings.from_env()
    assert settings.host == "127.0.0.1"
    assert settings.auth_token is None
    assert settings.allow_insecure_bind is False
    with pytest.raises(SystemExit) as exc_info:
        create_app(settings)
    assert exc_info.value.code == 2
