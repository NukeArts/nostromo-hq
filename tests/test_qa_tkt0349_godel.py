"""GÖDEL adversarial regression probes for TKT-0349 per-login expiring, revocable sessions."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq import security
from nostromo_hq.app import create_app
from nostromo_hq.security import (
    _MAX_SESSIONS,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    clear_sessions,
    is_valid_session,
    revoke_session,
)
from tests._test_helpers import make_settings

_TOKEN = "tkt0349-godel-secret-token"


@pytest.fixture(autouse=True)
def _isolate_session_store() -> Any:
    """Keep the in-memory session store clean before and after each probe."""
    clear_sessions()
    yield
    clear_sessions()


def _make_app(tmp_path: Path, *, token: str | None = _TOKEN) -> Any:
    return create_app(make_settings(tmp_path, projects=("demo-app",), auth_token=token))


def test_godel_pass_the_hash_session_fixation_and_padding_rejected(tmp_path: Path) -> None:
    """Probe 1: Stored SHA-256 digest replay, fixation cookies, and padded SIDs are rejected."""
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # Attacker-supplied cookie on login must never be adopted (session fixation resistance).
        fixed_sid = "attacker-chosen-session-id-1234567890"
        res_login = client.post(
            "/api/auth/session",
            json={"token": _TOKEN},
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={fixed_sid}"},
        )
        assert res_login.status_code == 204
        issued_sid = client.cookies.get(SESSION_COOKIE_NAME)
        assert issued_sid is not None
        assert issued_sid != fixed_sid

        # Attacker's pre-planted session ID must remain invalid.
        probe_client = TestClient(app)
        assert (
            probe_client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={fixed_sid}"},
            ).status_code
            == 401
        )

        # Pass-the-hash: replaying the stored SHA-256 digest as the cookie must fail with 401.
        stored_digest = hashlib.sha256(issued_sid.encode("utf-8")).hexdigest()
        assert stored_digest in security._SESSIONS
        assert (
            probe_client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={stored_digest}"},
            ).status_code
            == 401
        )

        # Padded or null-mutated variants of a valid session ID must never validate.
        for mutated in (f" {issued_sid}", f"{issued_sid} ", f"{issued_sid}\x00", issued_sid[:-1]):
            assert is_valid_session(mutated, _TOKEN) is False


def test_godel_failed_logins_cannot_evict_sessions_and_csrf_blocks_cross_origin_logout(
    tmp_path: Path,
) -> None:
    """Probe 2: Unauthenticated login floods cannot evict valid sessions; CSRF guards logout."""
    app = _make_app(tmp_path)
    with TestClient(app, base_url="https://testserver") as victim:
        assert victim.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        victim_sid = victim.cookies.get(SESSION_COOKIE_NAME)
        assert victim_sid is not None
        assert len(security._SESSIONS) == 1

        # Bombard POST /api/auth/session with > _MAX_SESSIONS bad/oversized requests.
        attacker = TestClient(app, base_url="https://testserver")
        for idx in range(_MAX_SESSIONS + 10):
            app.state.auth_rate_limiter.clear()
            app.state.session_login_rate_limiter.clear()
            if idx % 3 == 0:
                res = attacker.post("/api/auth/session", json={"token": f"wrong-{idx}"})
                assert res.status_code == 401
            elif idx % 3 == 1:
                res = attacker.post(
                    "/api/auth/session",
                    content=b"{not-json",
                    headers={"Content-Type": "application/json"},
                )
                assert res.status_code == 401
            else:
                res = attacker.post(
                    "/api/auth/session",
                    content=b"a" * 9000,
                    headers={"Content-Type": "application/json"},
                )
                assert res.status_code == 413

        # Legitimate session was neither evicted nor inflated by failed login attempts.
        assert len(security._SESSIONS) == 1
        assert victim.get("/api/uber-agent/state").status_code == 200

        # Cross-origin DELETE /api/auth/session must be blocked (403) before revoke_session runs.
        for bad_headers in (
            {"Origin": "https://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            res_csrf = victim.delete("/api/auth/session", headers=bad_headers)
            assert res_csrf.status_code == 403

        # Victim's server-side session remains active after blocked cross-origin logout attempts.
        assert is_valid_session(victim_sid, _TOKEN) is True
        assert victim.get("/api/uber-agent/state").status_code == 200


def test_godel_auth_header_precedence_unconfigured_token_and_idempotent_revocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe 3: Bad Authorization never falls back to cookie; unconfigured/double-logout safe."""
    clock = [2000.0]
    monkeypatch.setattr("nostromo_hq.security.time.monotonic", lambda: clock[0])

    # Unconfigured auth_token rejects login with 400 and never pollutes _SESSIONS.
    unauth_app = _make_app(tmp_path, token=None)
    with TestClient(unauth_app) as client:
        res_unauth = client.post("/api/auth/session", json={"token": _TOKEN})
        assert res_unauth.status_code == 400
        assert len(security._SESSIONS) == 0

    # Invalid Authorization header must NOT fall back to a valid session cookie.
    app = _make_app(tmp_path, token=f"  {_TOKEN}  ")
    with TestClient(app) as client:
        assert client.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        valid_sid = client.cookies.get(SESSION_COOKIE_NAME)
        assert valid_sid is not None

        for bad_auth in ("Bearer wrong-token", "Basic dXNlcjpwYXNz", "Token anything"):
            res = client.get(
                "/api/uber-agent/state",
                headers={
                    "Authorization": bad_auth,
                    "Cookie": f"{SESSION_COOKIE_NAME}={valid_sid}",
                },
            )
            assert res.status_code == 401

        # Double logout and revoking an already-expired session are safely idempotent.
        assert (
            client.delete(
                "/api/auth/session",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={valid_sid}"},
            ).status_code
            == 204
        )
        assert (
            client.delete(
                "/api/auth/session",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={valid_sid}"},
            ).status_code
            == 204
        )

        # Create another session, advance past TTL, and verify revoke_session is safe on expired ID.
        assert client.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        expiring_sid = client.cookies.get(SESSION_COOKIE_NAME)
        assert expiring_sid is not None
        assert expiring_sid != valid_sid
        clock[0] += SESSION_TTL_SECONDS + 1.0
        revoke_session(expiring_sid)
        assert is_valid_session(expiring_sid, _TOKEN) is False
