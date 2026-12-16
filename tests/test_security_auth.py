"""Regression tests for TKT-0309: Bearer/cookie auth, bind guard, and agy flag opt-in."""

from __future__ import annotations

import hmac
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from nostromo_hq import main
from nostromo_hq.app import create_app, enforce_bind_security
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.uber_agent_io import DEFAULT_PRINT_TIMEOUT
from nostromo_hq.collectors.uber_agent_stream import build_argv
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session,
    is_authorized_request,
    is_loopback_host,
    is_placeholder_token,
    normalize_auth_token,
    tokens_match,
)
from tests._test_helpers import make_settings

_TEST_TOKEN = "hq-secret-token-9f8e7d6c5b4a"


def _make_auth_app(tmp_path: Path, *, token: str | None = _TEST_TOKEN, **overrides: Any) -> Any:
    return create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=token,
            **overrides,
        )
    )


def test_privileged_routes_require_auth_and_never_invoke_handlers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC 1: Unauthenticated or wrongly authenticated requests return 401 before handler runs."""
    app = _make_auth_app(tmp_path)

    spies = {
        "dashboard_metrics": MagicMock(side_effect=AssertionError("dashboard handler ran")),
        "git_diff": MagicMock(side_effect=AssertionError("git diff handler ran")),
        "git_action": MagicMock(side_effect=AssertionError("git discard handler ran")),
        "archive": MagicMock(side_effect=AssertionError("archive handler ran")),
        "delete_archive": MagicMock(side_effect=AssertionError("delete archive handler ran")),
        "control_service": MagicMock(side_effect=AssertionError("service control handler ran")),
        "uber_state": MagicMock(side_effect=AssertionError("uber state handler ran")),
        "uber_message": MagicMock(side_effect=AssertionError("uber message handler ran")),
        "uber_handoff": MagicMock(side_effect=AssertionError("uber handoff handler ran")),
    }
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", spies["dashboard_metrics"])
    monkeypatch.setattr("nostromo_hq.routes.project_git.get_project_git_diff", spies["git_diff"])
    monkeypatch.setattr(
        "nostromo_hq.routes.project_git.run_project_git_action", spies["git_action"]
    )
    monkeypatch.setattr("nostromo_hq.routes.workspaces.archive_project", spies["archive"])
    monkeypatch.setattr(
        "nostromo_hq.routes.workspaces.permanently_delete_archived_project",
        spies["delete_archive"],
    )
    monkeypatch.setattr(
        "nostromo_hq.routes.crew_and_timeline.control_local_service",
        spies["control_service"],
    )
    monkeypatch.setattr(app.state.uber_agent_manager, "get_state", spies["uber_state"])
    monkeypatch.setattr(app.state.uber_agent_manager, "start_turn", spies["uber_message"])
    monkeypatch.setattr(app.state.uber_agent_manager, "build_handoff_to_ide", spies["uber_handoff"])

    client = TestClient(app)
    cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", "/api/dashboard", None),
        ("POST", "/api/uber-agent/message", {"message": "id"}),
        ("POST", "/api/projects/demo-app/git/discard", None),
        ("POST", "/api/projects/demo-app/archive", None),
        ("DELETE", "/api/projects/demo-app/archive", None),
        ("POST", "/api/services/nostromo-hq/restart", None),
        ("GET", "/api/uber-agent/state", None),
        ("GET", "/api/uber-agent/handoff-to-ide", None),
        ("GET", "/api/projects/demo-app/git/diff", None),
        ("GET", "/", None),
    ]

    for method, path, body in cases:
        for headers in (
            {},
            {"Authorization": "Bearer wrong-token"},
            {"Cookie": f"{SESSION_COOKIE_NAME}=wrong-cookie"},
        ):
            app.state.auth_rate_limiter.clear()
            res = client.request(method, path, json=body, headers=headers)
            assert res.status_code == 401, f"{method} {path} with {headers!r} -> {res.status_code}"
            assert res.headers.get("WWW-Authenticate") == "Bearer"
            assert res.headers.get("X-Content-Type-Options") == "nosniff"
            assert res.headers.get("X-Frame-Options") == "DENY"
            assert _TEST_TOKEN not in res.text

    for name, spy in spies.items():
        assert spy.call_count == 0, f"Handler spy {name} was invoked despite 401!"


def test_docs_routes_also_require_auth_when_enabled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", "1")
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    for path in ("/api/docs", "/openapi.json"):
        unauth = client.get(path)
        assert unauth.status_code == 401
        assert unauth.headers.get("WWW-Authenticate") == "Bearer"

        authed = client.get(path, headers={"Authorization": f"Bearer {_TEST_TOKEN}"})
        assert authed.status_code == 200


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "BeArEr"])
def test_valid_bearer_header_passes_case_insensitively(tmp_path: Path, scheme: str) -> None:
    """AC 2: Valid Authorization Bearer header (case-insensitive scheme) passes."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    res = client.get("/api/uber-agent/state", headers={"Authorization": f"{scheme} {_TEST_TOKEN}"})
    assert res.status_code == 200
    assert "status" in res.json()

    # Valid Bearer also succeeds when a stale/wrong cookie is present.
    res_stale = client.get(
        "/api/uber-agent/state",
        headers={
            "Authorization": f"{scheme} {_TEST_TOKEN}",
            "Cookie": f"{SESSION_COOKIE_NAME}=stale-old-token",
        },
    )
    assert res_stale.status_code == 200


def test_valid_session_cookie_passes_gate(tmp_path: Path) -> None:
    """AC 2: Valid server-issued nostromo_hq_session cookie passes; raw token cookie is rejected."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    # Legacy raw-token cookie fallback is removed and must be rejected.
    res_raw = client.get(
        "/api/uber-agent/state",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={_TEST_TOKEN}"},
    )
    assert res_raw.status_code == 401

    session_id = create_session(_TEST_TOKEN)
    res = client.get(
        "/api/uber-agent/state",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={session_id}"},
    )
    assert res.status_code == 200

    res_root = client.get(
        "/",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={session_id}"},
    )
    assert res_root.status_code == 200


def test_exempt_routes_and_middleware_precedence(tmp_path: Path) -> None:
    """AC 3: /api/health, /favicon.ico, /static/* stay public; Host 421 & CSRF 403 stay intact."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200
    assert client.get("/favicon.ico").status_code == 204
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/index.html").status_code == 200
    assert client.get("/login").status_code == 200

    # Host check fires FIRST (421), even on unauthenticated protected routes and /api/health.
    for path in ("/api/health", "/api/dashboard", "/api/auth/session"):
        res_bad_host = client.get(path, headers={"Host": "attacker.example:8080"})
        assert res_bad_host.status_code == 421

    # Cross-origin mutation guard fires (403) before auth or session creation.
    res_csrf_protected = client.post(
        "/api/power-profile",
        json={"profile": "balanced"},
        headers={"Host": "localhost:8080", "Origin": "https://evil.example"},
    )
    assert res_csrf_protected.status_code == 403

    res_csrf_login = client.post(
        "/api/auth/session",
        json={"token": _TEST_TOKEN},
        headers={"Host": "localhost:8080", "Sec-Fetch-Site": "cross-site"},
    )
    assert res_csrf_login.status_code == 403


@pytest.mark.parametrize("empty_token", [None, "", "   ", "\t\n"])
def test_no_token_or_whitespace_token_is_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    empty_token: str | None,
) -> None:
    """AC 4 & AC 8: Empty or whitespace-only token is treated as unset (no-op)."""
    if empty_token is None:
        monkeypatch.delenv("NOSTROMO_HQ_AUTH_TOKEN", raising=False)
    else:
        monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", empty_token)

    env_settings = DashboardSettings.from_env()
    assert env_settings.auth_token is None

    app = _make_auth_app(tmp_path, token=empty_token)
    assert app.state.settings.auth_token is None
    client = TestClient(app)
    assert client.get("/api/uber-agent/state").status_code == 200
    assert client.get("/").status_code == 200


def test_unicode_form_session_uses_ascii_cookie_bound_to_token(tmp_path: Path) -> None:
    token = "demo-東京-🔑"
    with TestClient(_make_auth_app(tmp_path, token=token), base_url="https://testserver") as client:
        login = client.post("/api/auth/session", data={"token": token})
        assert [response.status_code for response in login.history] == [303]
        assert login.status_code == 200
        cookie = client.cookies[SESSION_COOKIE_NAME]
        assert cookie.isascii()
        assert login.history[0].headers["set-cookie"].isascii()

    rotated = _make_auth_app(tmp_path, token="demo-大阪-🔑")
    with TestClient(
        rotated, base_url="https://testserver", cookies={SESSION_COOKIE_NAME: cookie}
    ) as client:
        assert client.get("/").status_code == 401


def test_session_cookie_login_logout_and_no_secret_leak(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 5: POST /api/auth/session sets HttpOnly/SameSite=Strict cookie; DELETE clears it."""
    caplog.set_level(logging.DEBUG)
    app = _make_auth_app(tmp_path)
    assert _TEST_TOKEN not in repr(app.state.settings)

    client = TestClient(app)

    # Wrong token -> 401, no Set-Cookie, secret never echoed.
    bad_attempt = "wrong-submitted-secret-123"
    res_bad = client.post("/api/auth/session", json={"token": bad_attempt})
    assert res_bad.status_code == 401
    assert res_bad.headers.get("WWW-Authenticate") == "Bearer"
    assert "set-cookie" not in res_bad.headers
    assert bad_attempt not in res_bad.text
    assert _TEST_TOKEN not in res_bad.text

    # Malformed / empty JSON -> 401 without cookie.
    assert client.post("/api/auth/session", content=b"not-json").status_code == 401
    assert client.post("/api/auth/session", json={"token": ""}).status_code == 401
    assert client.post("/api/auth/session", json={"token": 12345}).status_code == 401

    # Valid JSON login over HTTP -> 204 + HttpOnly, SameSite=strict, Path=/ (no Secure on HTTP).
    res_ok = client.post("/api/auth/session", json={"token": _TEST_TOKEN})
    assert res_ok.status_code == 204
    assert res_ok.text == ""
    set_cookie = res_ok.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert _TEST_TOKEN not in set_cookie
    assert f"max-age={SESSION_TTL_SECONDS}" in set_cookie.lower()
    assert "httponly" in set_cookie.lower()
    assert "samesite=strict" in set_cookie.lower()
    assert "path=/" in set_cookie.lower()
    assert "; secure" not in set_cookie.lower()

    # Subsequent request using client cookie jar succeeds.
    captured_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert captured_cookie is not None
    assert client.get("/api/uber-agent/state").status_code == 200

    # DELETE /api/auth/session revokes server-side and clears cookie; replay returns 401.
    res_del = client.delete("/api/auth/session")
    assert res_del.status_code == 204
    del_cookie = res_del.headers.get("set-cookie", "").lower()
    assert SESSION_COOKIE_NAME in del_cookie
    assert "max-age=0" in del_cookie or "expires=" in del_cookie
    assert client.get("/api/uber-agent/state").status_code == 401
    assert (
        client.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={captured_cookie}"},
        ).status_code
        == 401
    )

    # HTTPS sets Secure attribute only for https:// scheme (raw X-Forwarded-Proto ignored).
    https_client = TestClient(app, base_url="https://testserver")
    res_https = https_client.post("/api/auth/session", json={"token": _TEST_TOKEN})
    assert res_https.status_code == 204
    assert "secure" in res_https.headers.get("set-cookie", "").lower()

    res_xfp = client.post(
        "/api/auth/session",
        json={"token": _TEST_TOKEN},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert res_xfp.status_code == 204
    assert "; secure" not in res_xfp.headers.get("set-cookie", "").lower()

    # Form submission from /login -> 303 redirect to / with session cookie.
    form_client = TestClient(app)
    res_form = form_client.post(
        "/api/auth/session",
        data={"token": _TEST_TOKEN},
        follow_redirects=False,
    )
    assert res_form.status_code == 303
    assert res_form.headers.get("location") == "/"
    assert "httponly" in res_form.headers.get("set-cookie", "").lower()
    assert "samesite=strict" in res_form.headers.get("set-cookie", "").lower()

    # Browser HTML navigation to / redirects to /login instead of bare 401.
    browser_client = TestClient(_make_auth_app(tmp_path, token=_TEST_TOKEN))
    res_html = browser_client.get(
        "/", headers={"Accept": "text/html,application/xhtml+xml"}, follow_redirects=False
    )
    assert res_html.status_code == 303
    assert res_html.headers.get("location") == "/login"
    # API calls with Accept: text/html still fail closed with 401.
    res_api_html = browser_client.get(
        "/api/dashboard", headers={"Accept": "text/html"}, follow_redirects=False
    )
    assert res_api_html.status_code == 401

    # Auth disabled -> POST /api/auth/session returns 400 and never sets a cookie.
    no_auth_client = TestClient(_make_auth_app(tmp_path, token=None))
    res_unconfigured = no_auth_client.post("/api/auth/session", json={"token": "anything"})
    assert res_unconfigured.status_code == 400
    assert "set-cookie" not in res_unconfigured.headers

    # Secret tokens must never appear in any log record.
    for record in caplog.records:
        msg = record.getMessage()
        assert _TEST_TOKEN not in msg
        assert bad_attempt not in msg


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("::1", True),
        ("[::1]", True),
        ("localhost", True),
        ("LOCALHOST.", True),
        ("0.0.0.0", False),
        ("::", False),
        ("[::]", False),
        ("192.168.1.50", False),
        ("10.0.0.5", False),
        ("100.64.0.1", False),
        ("nostromo.local", False),
        ("", False),
        ("   ", False),
    ],
)
def test_is_loopback_host(host: str, expected: bool) -> None:
    assert is_loopback_host(host) is expected


def test_startup_bind_guard_refuses_insecure_non_loopback_and_allows_safe_modes(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC 6: Non-loopback without token exits non-zero; token or dev override succeeds."""
    caplog.set_level(logging.INFO)
    monkeypatch.delenv("NOSTROMO_HQ_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", raising=False)
    monkeypatch.delenv("NOSTROMO_HQ_HOST", raising=False)

    uvicorn_calls: list[tuple[str, int]] = []

    def fake_uvicorn_run(
        app: Any,
        *,
        host: str,
        port: int,
        log_level: str,
        **_kwargs: Any,
    ) -> None:
        del app, log_level
        uvicorn_calls.append((host, port))

    monkeypatch.setattr("nostromo_hq.uvicorn.run", fake_uvicorn_run)

    # Non-loopback hosts without token or override must fail closed with SystemExit != 0.
    for bad_host in ("0.0.0.0", "::", "192.168.1.42"):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_info:
            main(["--host", bad_host, "--port", "8090"])
        assert exc_info.value.code not in (0, None)
        assert any(r.levelno >= logging.ERROR for r in caplog.records)
        assert uvicorn_calls == []

    # Direct create_app on non-loopback without token also fails closed.
    with pytest.raises(SystemExit) as exc_info:
        create_app(DashboardSettings(host="0.0.0.0"))
    assert exc_info.value.code not in (0, None)

    # Loopback hosts without token or local-dev override also fail closed (TKT-0359).
    for loop_host in ("127.0.0.1", "::1", "localhost"):
        caplog.clear()
        with pytest.raises(SystemExit) as exc_info:
            main(["--host", loop_host, "--port", "8091"])
        assert exc_info.value.code == 2
        assert uvicorn_calls == []

    # Loopback WITH allow_insecure_bind (and proxy_headers=False) succeeds with warning.
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    for loop_host in ("127.0.0.1", "::1", "localhost"):
        caplog.clear()
        main(["--host", loop_host, "--port", "8091"])
        assert uvicorn_calls[-1] == (loop_host, 8091)
        assert any(
            r.levelno >= logging.WARNING
            and "SECURITY WARNING" in r.getMessage()
            and "NOSTROMO_HQ_ALLOW_INSECURE_BIND" in r.getMessage()
            for r in caplog.records
        )

    # Non-loopback WITH allow_insecure_bind and NO token still fails closed (TKT-0359).
    caplog.clear()
    with pytest.raises(SystemExit) as exc_info:
        main(["--host", "0.0.0.0", "--port", "8093"])
    assert exc_info.value.code == 2

    # Non-loopback WITH strong token but WITHOUT TLS fails closed with SystemExit(2).
    caplog.clear()
    monkeypatch.delenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", raising=False)
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", _TEST_TOKEN)
    with pytest.raises(SystemExit) as exc_info:
        main(["--host", "0.0.0.0", "--port", "8092"])
    assert exc_info.value.code == 2
    assert any(
        r.levelno >= logging.ERROR and "plaintext HTTP" in r.getMessage() for r in caplog.records
    )
    assert not any(_TEST_TOKEN in r.getMessage() for r in caplog.records)

    # Non-loopback WITH token AND TLS succeeds and never logs the token.
    caplog.clear()
    main(
        [
            "--host",
            "0.0.0.0",
            "--port",
            "8092",
            "--ssl-certfile",
            "/tmp/cert.pem",
            "--ssl-keyfile",
            "/tmp/key.pem",
        ]
    )
    assert uvicorn_calls[-1] == ("0.0.0.0", 8092)
    assert not any(_TEST_TOKEN in r.getMessage() for r in caplog.records)
    assert not any("SECURITY WARNING" in r.getMessage() for r in caplog.records)


def test_build_argv_gates_dangerously_skip_permissions_behind_opt_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC 7: build_argv omits --dangerously-skip-permissions unless explicitly opted in."""
    default_argv = build_argv("agy", "check status", "conv-99")
    assert "--dangerously-skip-permissions" not in default_argv
    assert default_argv == [
        "agy",
        "-p",
        "check status",
        "--output-format",
        "stream-json",
        "--print-timeout",
        DEFAULT_PRINT_TIMEOUT,
        "--conversation",
        "conv-99",
    ]

    opted_in_argv = build_argv("agy", "check status", "conv-99", skip_permissions=True)
    assert opted_in_argv == [
        "agy",
        "-p",
        "check status",
        "--output-format",
        "stream-json",
        "--dangerously-skip-permissions",
        "--print-timeout",
        DEFAULT_PRINT_TIMEOUT,
        "--conversation",
        "conv-99",
    ]

    async def _noop_runner(_argv: list[str], _stop: object) -> AsyncIterator[str]:
        if False:
            yield ""

    # Default env -> flag omitted.
    monkeypatch.delenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", raising=False)
    env_default = DashboardSettings.from_env()
    assert env_default.uber_agent_skip_permissions is False
    mgr_default = UberAgentManager(
        make_settings(
            tmp_path,
            agy_bin="/custom/agy",
            uber_agent_skip_permissions=env_default.uber_agent_skip_permissions,
        ),
        runner=_noop_runner,
    )
    assert "--dangerously-skip-permissions" not in mgr_default._build_argv("hi", None)

    # Env opt-in -> flag included.
    monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", "true")
    env_opt_in = DashboardSettings.from_env()
    assert env_opt_in.uber_agent_skip_permissions is True
    mgr_opt_in = UberAgentManager(
        make_settings(
            tmp_path,
            agy_bin="/custom/agy",
            uber_agent_skip_permissions=env_opt_in.uber_agent_skip_permissions,
        ),
        runner=_noop_runner,
    )
    assert "--dangerously-skip-permissions" in mgr_opt_in._build_argv("hi", None)


def test_constant_time_comparison_and_unicode_or_length_robustness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC 8: Token comparison uses hmac.compare_digest and handles non-ASCII / unequal lengths."""
    calls: list[tuple[bytes, bytes]] = []
    real_compare = hmac.compare_digest

    def tracking_compare(a: Any, b: Any) -> bool:
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr("nostromo_hq.security.hmac.compare_digest", tracking_compare)

    assert normalize_auth_token("  secret  ") == "secret"
    assert normalize_auth_token("   ") is None
    assert normalize_auth_token("") is None
    assert normalize_auth_token(None) is None

    assert tokens_match("secret", "secret") is True
    assert tokens_match("café-🔑-秘密", "secret") is False
    assert tokens_match("secret", "café-🔑-秘密") is False
    assert tokens_match("café-🔑-秘密", "café-🔑-秘密") is True
    assert tokens_match("a" * 4096, "short") is False
    assert tokens_match("", "secret") is False
    assert tokens_match(None, "secret") is False
    assert len(calls) >= 5
    assert all(isinstance(a, bytes) and isinstance(b, bytes) for a, b in calls)


def test_godel_auth_bypass_probes_paths_methods_headers_and_cookies(tmp_path: Path) -> None:
    """Probe path tricks, method tricks, non-ASCII/empty/multi Authorization, bare cookie, XFF."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    # 1. Path normalization / traversal / prefix-confusion tricks must never bypass auth.
    for tricky_path in (
        "//api/dashboard",
        "//api/health",
        "/api/health/",
        "/static/../api/dashboard",
        "/static/%2e%2e/api/dashboard",
        "/api/health/../dashboard",
        "/staticx",
        "/static",
        "/static/",
    ):
        app.state.auth_rate_limiter.clear()
        res = client.get(tricky_path)
        assert res.status_code == 401, f"Path {tricky_path!r} bypassed auth with {res.status_code}"
        assert res.headers.get("WWW-Authenticate") == "Bearer"

    # 2. Method tricks (HEAD, OPTIONS, POST on public read paths, method-override headers).
    for method, path, headers in (
        ("HEAD", "/api/dashboard", {}),
        ("OPTIONS", "/api/dashboard", {}),
        ("POST", "/api/health", {}),
        ("DELETE", "/static/app.js", {}),
        ("GET", "/api/auth/session", {}),
        ("GET", "/api/dashboard", {"X-HTTP-Method-Override": "GET"}),
        ("POST", "/api/uber-agent/message", {"X-HTTP-Method-Override": "GET"}),
    ):
        app.state.auth_rate_limiter.clear()
        res = client.request(method, path, headers=headers)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"

    # 3. Empty Bearer, non-ASCII Bearer, wrong scheme, bare/empty cookie, X-Forwarded-* spoofing.
    for headers in (
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer   "},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer wrong", "Cookie": f"{SESSION_COOKIE_NAME}={_TEST_TOKEN}"},
        {"Cookie": SESSION_COOKIE_NAME},
        {"Cookie": f"{SESSION_COOKIE_NAME}="},
        {"Cookie": f"{SESSION_COOKIE_NAME}=   "},
        {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Host": "127.0.0.1:8080"},
        {"X-Forwarded-Host": "localhost:8080", "Host": "localhost:8080"},
    ):
        app.state.auth_rate_limiter.clear()
        res = client.get("/api/dashboard", headers=headers)
        assert res.status_code == 401, f"Headers {headers!r} returned {res.status_code}"

    # 4. Multiple Authorization headers (even if one contains the valid token) must be rejected.
    app.state.auth_rate_limiter.clear()
    res_multi = client.get(
        "/api/dashboard",
        headers=[
            ("Authorization", "Bearer wrong-first"),
            ("Authorization", f"Bearer {_TEST_TOKEN}"),
        ],
    )
    assert res_multi.status_code == 401

    res_multi_rev = client.get(
        "/api/dashboard",
        headers=[
            ("Authorization", f"Bearer {_TEST_TOKEN}"),
            ("Authorization", "Bearer wrong-second"),
        ],
    )
    assert res_multi_rev.status_code == 401

    # 5. Direct ASGI Request with non-ASCII / Latin-1 bytes or unnormalized paths never bypasses.
    for raw_headers in (
        [(b"authorization", "Bearer café-🔑".encode())],
        [(b"cookie", f"{SESSION_COOKIE_NAME}=café-🔑".encode())],
        [(b"authorization", b"Bearer " + b"x" * 4096)],
    ):
        req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/dashboard",
                "raw_path": b"/api/dashboard",
                "headers": raw_headers,
                "query_string": b"",
                "scheme": "http",
                "server": ("127.0.0.1", 8080),
            }
        )
        assert is_authorized_request(req, _TEST_TOKEN) is False

    for path, raw_path in (
        ("/static/../api/dashboard", b"/static/../api/dashboard"),
        ("/static/..%2fapi/dashboard", b"/static/..%2fapi/dashboard"),
        ("/static/%2e%2e/api/dashboard", b"/static/%2e%2e/api/dashboard"),
        ("/api/health/../dashboard", b"/api/health/../dashboard"),
        ("//api/health", b"//api/health"),
        ("/api/health/", b"/api/health/"),
        ("/staticx/app.js", b"/staticx/app.js"),
    ):
        req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": path,
                "raw_path": raw_path,
                "headers": [],
                "query_string": b"",
                "scheme": "http",
                "server": ("127.0.0.1", 8080),
            }
        )
        assert is_authorized_request(req, _TEST_TOKEN) is False, f"Unnormalized {path!r} bypassed!"


def test_main_routes_require_auth_and_allow_authenticated_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-rebase coverage: routes added/updated on main enforce auth before handler runs."""
    app = _make_auth_app(tmp_path)

    spies = {
        "llm_correlation": MagicMock(side_effect=AssertionError("llm correlation handler ran")),
        "design_chat": MagicMock(side_effect=AssertionError("design chat handler ran")),
        "run_overnight": MagicMock(side_effect=AssertionError("run overnight handler ran")),
    }
    monkeypatch.setattr(
        "nostromo_hq.routes.metrics.collect_metrics_llm_correlation", spies["llm_correlation"]
    )
    monkeypatch.setattr("nostromo_hq.routes.design_studio.run_design_chat", spies["design_chat"])
    monkeypatch.setattr(
        app.state.quality_chain_manager,
        "trigger_overnight_chains",
        spies["run_overnight"],
    )

    client = TestClient(app)
    protected_cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", "/api/metrics/history?window=1h", None),
        ("GET", "/api/metrics/llm-correlation?window=1h", None),
        ("POST", "/api/autopilot/overnight", {"queue_low_to_overnight_pool": True}),
        ("POST", "/api/quality-chains/run-overnight", {"target_severity": "low"}),
        ("POST", "/api/projects/demo-app/design/chat", {"message": "hello"}),
    ]
    for method, path, body in protected_cases:
        res = client.request(method, path, json=body)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"
        assert res.headers.get("WWW-Authenticate") == "Bearer"

    for name, spy in spies.items():
        assert spy.call_count == 0, f"Handler spy {name} ran despite missing auth!"

    # Valid Bearer token reaches read routes added on main.
    auth_headers = {"Authorization": f"Bearer {_TEST_TOKEN}"}
    assert client.get("/api/metrics/history?window=1h", headers=auth_headers).status_code == 200


def test_unicode_token_signin_and_rotation_invalidates_prior_session(tmp_path: Path) -> None:
    """Unicode/emoji tokens sign in via JSON & form; rotation invalidates prior cookies."""
    token_v1 = "秘密トークン-🔑-alpha"
    token_v2 = "新しいトークン-🚀-beta"

    app_v1 = _make_auth_app(tmp_path, token=token_v1)
    with TestClient(app_v1, base_url="https://testserver") as client_v1:
        form_login = client_v1.post("/api/auth/session", data={"token": token_v1})
        assert form_login.status_code == 200
        assert [r.status_code for r in form_login.history] == [303]
        old_cookie = client_v1.cookies.get(SESSION_COOKIE_NAME)
        assert old_cookie is not None
        assert old_cookie.isascii()
        assert client_v1.get("/api/metrics/history?window=1h").status_code == 200
        assert client_v1.get("/api/metrics/llm-correlation?window=1h").status_code == 200

    # Rotating the configured token immediately invalidates the previous HMAC-derived cookie.
    app_v2 = _make_auth_app(tmp_path, token=token_v2)
    with TestClient(app_v2, base_url="https://testserver") as client_v2:
        stale = client_v2.get(
            "/api/metrics/history?window=1h",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={old_cookie}"},
        )
        assert stale.status_code == 401
        assert stale.headers.get("WWW-Authenticate") == "Bearer"

        json_login = client_v2.post("/api/auth/session", json={"token": token_v2})
        assert json_login.status_code == 204
        assert client_v2.get("/api/metrics/history?window=1h").status_code == 200


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("__REPLACE_ME__", True),
        ("__replace_me__", True),
        ("  __RePlAcE_Me__  ", True),
        ("changeme", True),
        ("CHANGEME", True),
        ("\tChangeMe\n", True),
        ("replace_me", True),
        ("REPLACE_ME", True),
        ("your-token-here", True),
        ("  YOUR-TOKEN-HERE  ", True),
        (None, False),
        ("", False),
        ("   ", False),
        ("\t\n", False),
        (_TEST_TOKEN, False),
        ("not-a-placeholder-changeme-123", False),
        ("__REPLACE_ME__-real-suffix", False),
    ],
)
def test_is_placeholder_token(token: str | None, expected: bool) -> None:
    """TKT-0353: Detect known placeholder tokens case-insensitively while ignoring whitespace."""
    assert is_placeholder_token(token) is expected


@pytest.mark.parametrize(
    "placeholder",
    ["__REPLACE_ME__", "  __RePlAcE_Me__  ", "changeme", "replace_me", "your-token-here"],
)
@pytest.mark.parametrize(
    ("host", "allow_insecure_bind"),
    [
        ("127.0.0.1", False),
        ("::1", False),
        ("localhost", False),
        ("0.0.0.0", False),
        ("127.0.0.1", True),
        ("0.0.0.0", True),
    ],
)
def test_enforce_bind_security_rejects_placeholder_tokens(
    caplog: pytest.LogCaptureFixture,
    placeholder: str,
    host: str,
    allow_insecure_bind: bool,
) -> None:
    """TKT-0353: enforce_bind_security fails closed with SystemExit(2) on placeholder tokens."""
    caplog.set_level(logging.ERROR)
    settings = DashboardSettings(
        host=host,
        auth_token=placeholder,
        allow_insecure_bind=allow_insecure_bind,
    )
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert any(
        r.levelno >= logging.ERROR and "placeholder" in r.getMessage().lower()
        for r in caplog.records
    )


@pytest.mark.parametrize(
    ("host", "allow_insecure_bind", "placeholder"),
    [
        ("127.0.0.1", False, "__REPLACE_ME__"),
        ("::1", False, "  __RePlAcE_Me__  "),
        ("0.0.0.0", False, "changeme"),
        ("0.0.0.0", True, "your-token-here"),
        ("127.0.0.1", True, "replace_me"),
    ],
)
def test_create_app_rejects_placeholder_tokens(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    host: str,
    allow_insecure_bind: bool,
    placeholder: str,
) -> None:
    """TKT-0353: create_app fails closed with SystemExit(2) on placeholder tokens."""
    caplog.set_level(logging.ERROR)
    with pytest.raises(SystemExit) as exc_info:
        _make_auth_app(
            tmp_path,
            token=placeholder,
            host=host,
            allow_insecure_bind=allow_insecure_bind,
        )
    assert exc_info.value.code == 2
    assert any(
        r.levelno >= logging.ERROR and "placeholder" in r.getMessage().lower()
        for r in caplog.records
    )


def test_env_example_comments_out_auth_token() -> None:
    """TKT-0353: .env.example must never ship an uncommented NOSTROMO_HQ_AUTH_TOKEN assignment."""
    env_example = Path(__file__).resolve().parent.parent / ".env.example"
    lines = env_example.read_text(encoding="utf-8").splitlines()
    uncommented = [line for line in lines if line.strip().startswith("NOSTROMO_HQ_AUTH_TOKEN=")]
    assert uncommented == [], f"Found uncommented auth token in .env.example: {uncommented!r}"
    assert any(line.strip().startswith("#") and "NOSTROMO_HQ_AUTH_TOKEN=" in line for line in lines)


def test_goedel_cli_main_aborts_before_uvicorn_on_env_placeholder_token(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GÖDEL: CLI main() reading env placeholder must exit(2) before starting uvicorn."""
    raw_token = "  __RePlAcE_Me__  "
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", raw_token)
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "127.0.0.1")
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")

    uvicorn_called = False

    def _fail_uvicorn(*_args: object, **_kwargs: object) -> None:
        nonlocal uvicorn_called
        uvicorn_called = True

    monkeypatch.setattr("nostromo_hq.uvicorn.run", _fail_uvicorn)
    caplog.set_level(logging.ERROR)

    with pytest.raises(SystemExit) as exc_info:
        main(["--host", "127.0.0.1"])

    assert exc_info.value.code == 2
    assert uvicorn_called is False
    error_messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("placeholder" in msg.lower() for msg in error_messages)
    assert all(raw_token.strip() not in msg for msg in error_messages)


def test_goedel_env_example_loaded_as_environment_file_never_enables_placeholder_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Copying .env.example verbatim as an EnvironmentFile must leave auth_token unset."""
    for key in list(os.environ):
        if key.startswith("NOSTROMO_HQ_"):
            monkeypatch.delenv(key, raising=False)

    env_example = Path(__file__).resolve().parent.parent / ".env.example"
    for raw_line in env_example.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        monkeypatch.setenv(key.strip(), value.strip())

    settings = DashboardSettings.from_env()
    assert settings.auth_token is None
    assert settings.allow_insecure_bind is False
    with pytest.raises(SystemExit) as exc_loop:
        enforce_bind_security(settings)
    assert exc_loop.value.code == 2

    non_loopback = settings.model_copy(update={"host": "0.0.0.0"})
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(non_loopback)
    assert exc_info.value.code == 2


@pytest.mark.parametrize("host", ["[::1]", "localhost.", "LOCALHOST", "127.0.0.2"])
def test_goedel_placeholder_rejected_across_noncanonical_loopback_hosts_and_unicode_ws(
    caplog: pytest.LogCaptureFixture,
    host: str,
) -> None:
    """GÖDEL: Non-canonical loopback hosts and Unicode-padded placeholders still fail closed."""
    padded = "\u00a0__RePlAcE_Me__\u2003"
    caplog.set_level(logging.ERROR)
    settings = DashboardSettings(host=host, auth_token=padded, allow_insecure_bind=True)
    with pytest.raises(SystemExit) as exc_info:
        enforce_bind_security(settings)
    assert exc_info.value.code == 2
    assert all("__RePlAcE_Me__" not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("bad_input", [123, b"__REPLACE_ME__", ["changeme"], {"token": "changeme"}])
def test_goedel_is_placeholder_token_handles_non_string_inputs(bad_input: object) -> None:
    """GÖDEL: Non-string runtime inputs must return False safely without raising."""
    assert is_placeholder_token(bad_input) is False  # type: ignore[arg-type]


def test_unauthenticated_html_browser_redirects_to_login_while_api_returns_401(
    tmp_path: Path,
) -> None:
    """Browser GET / with Accept: text/html redirects to /login; API/CLI still gets 401."""
    client = TestClient(_make_auth_app(tmp_path, token=_TEST_TOKEN), follow_redirects=False)
    html_res = client.get("/", headers={"Accept": "text/html,application/xhtml+xml"})
    assert html_res.status_code == 303
    assert html_res.headers.get("location") == "/login"

    api_res = client.get("/api/dashboard", headers={"Accept": "text/html"})
    assert api_res.status_code == 401

    cli_res = client.get("/")
    assert cli_res.status_code == 401

    login_res = client.get("/login")
    assert login_res.status_code == 200
    assert login_res.headers.get("referrer-policy") == "same-origin"
