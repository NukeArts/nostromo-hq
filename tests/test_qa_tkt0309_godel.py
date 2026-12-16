"""GÖDEL Check adversarial regression tests for TKT-0309 (post-rebase Cycle 1)."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Route

from nostromo_hq import main
from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOADS_FILES,
    MAX_UPLOADS_TOTAL_BYTES,
    UberAgentManager,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    SESSION_COOKIE_NAME,
    create_session,
    is_authorized_request,
    is_loopback_host,
)
from tests._test_helpers import make_settings

_TOKEN = "godel-audit-token-7a6b5c4d"
_PARAM_RE = re.compile(r"\{[^/}]+\}")

_PUBLIC_EXEMPT_ROUTE_METHODS: dict[str, frozenset[str]] = {
    "/api/health": frozenset({"GET", "HEAD"}),
    "/favicon.ico": frozenset({"GET", "HEAD"}),
    "/login": frozenset({"GET", "HEAD"}),
    "/static/app.js": frozenset({"GET", "HEAD"}),
    "/static/styles.css": frozenset({"GET", "HEAD"}),
    "/api/auth/session": frozenset({"POST", "DELETE"}),
}


def _concrete_path(route_path: str) -> str:
    """Substitute deterministic dummy values for Starlette path parameters."""
    return _PARAM_RE.sub("demo-item", route_path)


def test_godel_every_registered_route_enforces_auth_unless_explicitly_exempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Introspect the full route table (including main routes & docs) for auth gaps."""
    monkeypatch.setenv("NOSTROMO_HQ_ENABLE_DOCS", "1")
    app = create_app(make_settings(tmp_path, projects=("demo-item",), auth_token=_TOKEN))

    checked_protected = 0
    with TestClient(app) as client:
        for route in app.routes:
            if not isinstance(route, (APIRoute, Route)):
                continue
            path_template = route.path
            methods = sorted(m for m in (route.methods or set()) if m != "OPTIONS")
            exempt_methods = _PUBLIC_EXEMPT_ROUTE_METHODS.get(path_template, frozenset())
            concrete_path = _concrete_path(path_template)

            for method in methods:
                if method in exempt_methods:
                    continue
                app.state.auth_rate_limiter.clear()
                res = client.request(method, concrete_path)
                assert res.status_code == 401, (
                    f"Unauthenticated {method} {concrete_path} (from {path_template}) "
                    f"returned {res.status_code} instead of 401"
                )
                assert res.headers.get("WWW-Authenticate") == "Bearer"
                assert _TOKEN not in res.text
                checked_protected += 1

    # Ensure we actually audited the complete route surface (well beyond manual samples).
    assert checked_protected >= 50


def test_godel_exempt_prefix_traversal_case_and_missing_raw_path_probes(
    tmp_path: Path,
) -> None:
    """Uppercase percent-encoding, backslash, double-encoding, case, and missing raw_path."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",), auth_token=_TOKEN))

    # 1. HTTP-level probes on exempt prefixes, method confusion, and case variants.
    with TestClient(app) as client:
        must_reject_401: list[tuple[str, str]] = [
            ("GET", "/static/%2E%2E/api/metrics/history"),
            ("GET", "/static/.%2E/api/metrics/llm-correlation"),
            ("GET", "/static/%2e./api/dashboard"),
            ("GET", "/static/..%5Capi/dashboard"),
            ("GET", "/static/..%2Fapi/dashboard"),
            ("GET", "/static/."),
            ("GET", "/static/.."),
            ("GET", "/api/health%2F..%2Fmetrics/history"),
            ("GET", "/API/HEALTH"),
            ("GET", "/Login"),
            ("GET", "/login/"),
            ("GET", "/favicon.ico/"),
            ("GET", "/STATIC/app.js"),
            ("POST", "/login"),
            ("HEAD", "/api/auth/session"),
            ("PUT", "/api/auth/session"),
            ("PATCH", "/api/auth/session"),
            ("OPTIONS", "/api/health"),
            ("OPTIONS", "/api/auth/session"),
            ("POST", "/api/auth/session/"),
            ("DELETE", "//api/auth/session"),
        ]
        for method, path in must_reject_401:
            app.state.auth_rate_limiter.clear()
            res = client.request(method, path)
            assert res.status_code == 401, f"{method} {path!r} returned {res.status_code}"
            assert res.headers.get("WWW-Authenticate") == "Bearer"

        # Double-encoded traversal under /static/ must never route to or leak protected APIs.
        double_enc = client.get("/static/%252e%252e/api/metrics/history")
        assert double_enc.status_code in {401, 404}
        assert "samples" not in double_enc.text

    # 2. Direct ASGI Request with omitted/empty raw_path (e.g., proxy/server omitting raw_path).
    for path, raw_path in (
        ("/static/../api/metrics/history", b""),
        ("/static/./app.js", b""),
        ("/static\\app.js", b""),
        ("//api/health", b""),
        ("/static/%2E%2E/api/dashboard", b"/static/%2E%2E/api/dashboard"),
        ("/static/foo%5Cbar", b"/static/foo%5Cbar"),
        ("/static/foo%2Fbar", b"/static/foo%2Fbar"),
    ):
        scope: dict[str, Any] = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [],
            "query_string": b"",
            "scheme": "http",
            "server": ("127.0.0.1", 8080),
        }
        if raw_path:
            scope["raw_path"] = raw_path
        req = Request(scope)
        assert is_authorized_request(req, _TOKEN) is False, f"{path!r} bypassed auth"


def test_godel_unicode_token_edge_cases_payload_bounds_and_cookie_non_replay(
    tmp_path: Path,
) -> None:
    """Probe NFC/NFD mismatch, derived-cookie Bearer replay, 413 cap, bad UTF-8, & form quirks."""
    nfc_token = "caf\u00e9-東京-🔐"
    nfd_token = "cafe\u0301-東京-🔐"
    assert nfc_token != nfd_token

    app = create_app(make_settings(tmp_path, auth_token=f"  {nfc_token}  "))
    issued_cookie = create_session(nfc_token)

    with TestClient(app, base_url="https://testserver") as client:
        # 1. Issued session ID must NEVER be accepted as a Bearer token (even with valid cookie).
        res_replay = client.get(
            "/api/metrics/history?window=1h",
            headers={"Authorization": f"Bearer {issued_cookie}"},
        )
        assert res_replay.status_code == 401

        res_replay_with_cookie = client.get(
            "/api/metrics/history?window=1h",
            headers={
                "Authorization": f"Bearer {issued_cookie}",
                "Cookie": f"{SESSION_COOKIE_NAME}={issued_cookie}",
            },
        )
        assert res_replay_with_cookie.status_code == 401

        # 2. Oversized login body (> 8192 bytes) returns 413 with Cache-Control: no-store.
        res_413 = client.post(
            "/api/auth/session",
            content=b"x" * 8193,
            headers={"Content-Type": "application/json"},
        )
        assert res_413.status_code == 413
        assert res_413.headers.get("Cache-Control") == "no-store"
        assert "set-cookie" not in res_413.headers

        # 3. Malformed UTF-8, non-dict JSON, whitespace-padded token, NFD mismatch, duplicate form.
        bad_bodies: list[tuple[bytes, str]] = [
            (b"\xff\xfe\xfd", "application/json"),
            (b"\xff\xfe\xfd", "application/x-www-form-urlencoded"),
            (b"null", "application/json"),
            (b"[]", "application/json"),
            (b'"just-a-string"', "application/json"),
            (f'{{"token": " {nfc_token} "}}'.encode(), "application/json"),
            (f'{{"token": "{nfd_token}"}}'.encode(), "application/json"),
            (f"token=wrong&token={nfc_token}".encode(), "application/x-www-form-urlencoded"),
        ]
        for body, ctype in bad_bodies:
            app.state.auth_rate_limiter.clear()
            res_bad = client.post(
                "/api/auth/session",
                content=body,
                headers={"Content-Type": ctype},
            )
            assert res_bad.status_code == 401, f"Body {body!r} ({ctype}) -> {res_bad.status_code}"
            assert "set-cookie" not in res_bad.headers

        # 4. Form login with charset parameter succeeds and sets Secure+HttpOnly+SameSite=Strict.
        app.state.auth_rate_limiter.clear()
        res_form = client.post(
            "/api/auth/session",
            data={"token": nfc_token},
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
            follow_redirects=False,
        )
        assert res_form.status_code == 303
        assert res_form.headers.get("location") == "/"
        cookie_hdr = res_form.headers.get("set-cookie", "").lower()
        assert "httponly" in cookie_hdr
        assert "samesite=strict" in cookie_hdr
        assert "secure" in cookie_hdr

        # 5. Cross-site logout CSRF on DELETE /api/auth/session is blocked with 403 before auth.
        res_logout_csrf = client.delete(
            "/api/auth/session",
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        )
        assert res_logout_csrf.status_code == 403
        assert "set-cookie" not in res_logout_csrf.headers
        # Session remains valid because cross-site logout was blocked.
        assert client.get("/api/metrics/llm-correlation?window=1h").status_code == 200

    # 6. Rotating from NFC to NFD immediately invalidates the NFC-bound session cookie.
    app_nfd = create_app(make_settings(tmp_path, auth_token=nfd_token))
    with TestClient(app_nfd, base_url="https://testserver") as client_nfd:
        assert (
            client_nfd.get(
                "/api/metrics/llm-correlation?window=1h",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={issued_cookie}"},
            ).status_code
            == 401
        )


def test_godel_independent_env_flags_and_cli_bind_guard_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Env flags stay strictly decoupled and CLI --host / whitespace tokens fail closed."""
    caplog.set_level(logging.WARNING)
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

    # 1. Enabling SKIP_PERMISSIONS alone must NEVER bypass the non-loopback bind guard.
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "0.0.0.0")
    monkeypatch.setenv("NOSTROMO_HQ_AUTH_TOKEN", "   \t\n  ")
    monkeypatch.delenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", raising=False)
    monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", "1")
    with pytest.raises(SystemExit) as exc_info:
        main(["--port", "8094"])
    assert exc_info.value.code == 2
    assert uvicorn_calls == []

    # 2. CLI --host 127.0.0.1 without token or local-dev override fails closed (TKT-0359);
    #    with explicit local-dev allow_insecure_bind=1 it overrides non-loopback NOSTROMO_HQ_HOST.
    with pytest.raises(SystemExit) as exc_loop:
        main(["--host", "127.0.0.1", "--port", "8095"])
    assert exc_loop.value.code == 2
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    main(["--host", "127.0.0.1", "--port", "8095"])
    assert uvicorn_calls[-1] == ("127.0.0.1", 8095)
    monkeypatch.delenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", raising=False)

    # 3. CLI --host 0.0.0.0 overrides loopback NOSTROMO_HQ_HOST and fails closed without token.
    monkeypatch.setenv("NOSTROMO_HQ_HOST", "127.0.0.1")
    with pytest.raises(SystemExit) as exc_info:
        main(["--host", "0.0.0.0", "--port", "8096"])
    assert exc_info.value.code == 2

    # 4. Enabling ALLOW_INSECURE_BIND alone must NEVER turn on SKIP_PERMISSIONS.
    monkeypatch.setenv("NOSTROMO_HQ_ALLOW_INSECURE_BIND", "1")
    monkeypatch.delenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", raising=False)
    settings = DashboardSettings.from_env(host="0.0.0.0")
    assert settings.allow_insecure_bind is True
    assert settings.uber_agent_skip_permissions is False

    async def _noop_runner(_argv: list[str], _stop: object) -> AsyncIterator[str]:
        if False:
            yield ""

    mgr = UberAgentManager(
        make_settings(
            tmp_path,
            agy_bin="/custom/agy",
            allow_insecure_bind=settings.allow_insecure_bind,
            uber_agent_skip_permissions=settings.uber_agent_skip_permissions,
        ),
        runner=_noop_runner,
    )
    assert "--dangerously-skip-permissions" not in mgr._build_argv("status", None)

    # 5. Exotic non-loopback hosts fail closed; IPv4-mapped loopback stays loopback.
    assert is_loopback_host("::ffff:127.0.0.1") is True
    for tricky_host in (
        "::ffff:0.0.0.0",
        "[::ffff:192.168.1.5]",
        "100.100.100.100",
        "169.254.1.1",
        "0177.0.0.1",
        "127.1",
    ):
        assert is_loopback_host(tricky_host) is False, f"{tricky_host!r} treated as loopback!"


def test_godel_post_rebase_main_features_preserve_upload_bounds_and_guard_ordering(
    tmp_path: Path,
) -> None:
    """Confirm post-rebase main features (upload bounds, overnight, LLM) obey auth & guards."""
    assert MAX_UPLOADS_FILES == 200
    assert MAX_UPLOADS_TOTAL_BYTES == 100 * 1024 * 1024

    settings = make_settings(tmp_path, projects=("demo-app",), auth_token=_TOKEN)
    app = create_app(settings)
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    with TestClient(app) as client:
        # Unauthenticated upload must return 401 and leave uploads_dir untouched.
        res_unauth_upload = client.post(
            "/api/uber-agent/upload",
            files={"file": ("shot.png", png_bytes, "image/png")},
        )
        assert res_unauth_upload.status_code == 401
        assert not settings.uber_agent_uploads_dir.exists() or not list(
            settings.uber_agent_uploads_dir.iterdir()
        )

        # Host 421 fires before auth on newly added main routes and public auth routes.
        for method, path in (
            ("GET", "/api/metrics/llm-correlation?window=1h"),
            ("POST", "/api/quality-chains/run-overnight"),
            ("GET", "/login"),
            ("DELETE", "/api/auth/session"),
        ):
            res_host = client.request(method, path, headers={"Host": "evil.example:8080"})
            assert res_host.status_code == 421

        # Cross-origin 403 fires before auth on post-rebase mutation routes.
        for path, payload in (
            ("/api/autopilot/overnight", {"queue_low_to_overnight_pool": True}),
            ("/api/quality-chains/run-overnight", {"target_severity": "low"}),
            ("/api/projects/demo-app/design/chat", {"message": "hi"}),
        ):
            res_csrf = client.post(
                path,
                json=payload,
                headers={"Host": "localhost:8080", "Origin": "https://evil.example"},
            )
            assert res_csrf.status_code == 403

        # Authenticated session can upload and access post-rebase read routes cleanly.
        assert client.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        res_upload = client.post(
            "/api/uber-agent/upload",
            files={"file": ("shot.png", png_bytes, "image/png")},
        )
        assert res_upload.status_code == 201
        assert client.get("/api/autopilot/overnight").status_code == 200
        assert client.get("/api/metrics/llm-correlation?window=1h").status_code == 200
