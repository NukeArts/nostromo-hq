"""Regression tests for TKT-0349: per-login expiring, revocable session cookies."""

from __future__ import annotations

import hashlib
import hmac
import threading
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
    create_session,
    is_valid_session,
    revoke_session,
)
from tests._test_helpers import make_settings

_TOKEN = "tkt0349-session-secret-token"


@pytest.fixture(autouse=True)
def _isolate_session_store() -> Any:
    """Ensure every test starts and ends with a clean in-memory session store."""
    clear_sessions()
    yield
    clear_sessions()


def _make_app(tmp_path: Path, *, token: str | None = _TOKEN) -> Any:
    return create_app(make_settings(tmp_path, projects=("demo-app",), auth_token=token))


def test_per_login_csprng_sessions_are_unique_and_hashed_at_rest(tmp_path: Path) -> None:
    """AC 1: Two logins with the same token yield distinct CSPRNG cookies stored as SHA-256."""
    app = _make_app(tmp_path)
    legacy_hmac = hmac.digest(_TOKEN.encode("utf-8"), b"nostromo_hq_session:v1", "sha256").hex()

    with TestClient(app) as client_a, TestClient(app) as client_b:
        res_a = client_a.post("/api/auth/session", json={"token": _TOKEN})
        res_b = client_b.post("/api/auth/session", json={"token": _TOKEN})
        assert res_a.status_code == 204
        assert res_b.status_code == 204

        sid_a = client_a.cookies.get(SESSION_COOKIE_NAME)
        sid_b = client_b.cookies.get(SESSION_COOKIE_NAME)
        assert sid_a and sid_b
        assert sid_a != sid_b
        assert sid_a not in {_TOKEN, legacy_hmac}
        assert sid_b not in {_TOKEN, legacy_hmac}
        assert sid_a.isascii() and sid_b.isascii()

        # Both distinct sessions are concurrently valid.
        assert client_a.get("/api/uber-agent/state").status_code == 200
        assert client_b.get("/api/uber-agent/state").status_code == 200

        # Store keeps SHA-256 digests only, never raw session IDs or raw auth tokens.
        expected_hash_a = hashlib.sha256(sid_a.encode("utf-8")).hexdigest()
        expected_hash_b = hashlib.sha256(sid_b.encode("utf-8")).hexdigest()
        assert expected_hash_a in security._SESSIONS
        assert expected_hash_b in security._SESSIONS
        assert sid_a not in security._SESSIONS
        assert sid_b not in security._SESSIONS
        assert _TOKEN not in security._SESSIONS


def test_session_max_age_and_monotonic_expiration_prunes_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC 2: Cookie sets Max-Age=SESSION_TTL_SECONDS and expired sessions return 401 & prune."""
    clock = [1000.0]
    monkeypatch.setattr("nostromo_hq.security.time.monotonic", lambda: clock[0])

    app = _make_app(tmp_path)
    with TestClient(app) as client:
        res_json = client.post("/api/auth/session", json={"token": _TOKEN})
        assert res_json.status_code == 204
        assert f"max-age={SESSION_TTL_SECONDS}" in res_json.headers.get("set-cookie", "").lower()

        sid = client.cookies.get(SESSION_COOKIE_NAME)
        assert sid is not None
        sid_hash = hashlib.sha256(sid.encode("utf-8")).hexdigest()
        assert sid_hash in security._SESSIONS

        # Form login also sets Max-Age=SESSION_TTL_SECONDS.
        form_client = TestClient(app)
        res_form = form_client.post(
            "/api/auth/session",
            data={"token": _TOKEN},
            follow_redirects=False,
        )
        assert res_form.status_code == 303
        assert f"max-age={SESSION_TTL_SECONDS}" in res_form.headers.get("set-cookie", "").lower()

        # Still valid 1 second before TTL expires.
        clock[0] = 1000.0 + SESSION_TTL_SECONDS - 1.0
        assert client.get("/api/uber-agent/state").status_code == 200

        # At exact expiry boundary, request is rejected with 401 and entry is pruned.
        clock[0] = 1000.0 + SESSION_TTL_SECONDS
        expired_res = client.get("/api/uber-agent/state")
        assert expired_res.status_code == 401
        assert expired_res.headers.get("WWW-Authenticate") == "Bearer"
        assert sid_hash not in security._SESSIONS


def test_server_side_revocation_blocks_cookie_replay_and_preserves_siblings(tmp_path: Path) -> None:
    """AC 3: DELETE /api/auth/session revokes that session server-side so replay returns 401."""
    app = _make_app(tmp_path)
    with TestClient(app) as client_a, TestClient(app) as client_b:
        assert client_a.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        assert client_b.post("/api/auth/session", json={"token": _TOKEN}).status_code == 204
        captured_a = client_a.cookies.get(SESSION_COOKIE_NAME)
        assert captured_a is not None

        # Captured cookie works from another client before logout.
        replay_client = TestClient(app)
        assert (
            replay_client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={captured_a}"},
            ).status_code
            == 200
        )

        # Logout revokes session A server-side.
        assert client_a.delete("/api/auth/session").status_code == 204

        # Replaying captured cookie A immediately returns 401.
        assert (
            replay_client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={captured_a}"},
            ).status_code
            == 401
        )

        # Sibling session B remains unaffected.
        assert client_b.get("/api/uber-agent/state").status_code == 200

        # Logout without a cookie or with an unknown cookie succeeds idempotently.
        anon_client = TestClient(app)
        assert anon_client.delete("/api/auth/session").status_code == 204
        assert (
            anon_client.delete(
                "/api/auth/session",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}=unknown-session-id"},
            ).status_code
            == 204
        )
        assert client_b.get("/api/uber-agent/state").status_code == 200


def test_legacy_raw_token_and_static_hmac_cookies_are_rejected(tmp_path: Path) -> None:
    """AC 4: Raw auth token cookie, static HMAC cookie, and removed helper are rejected."""
    assert not hasattr(security, "session_cookie_value")

    app = _make_app(tmp_path)
    legacy_hmac = hmac.digest(_TOKEN.encode("utf-8"), b"nostromo_hq_session:v1", "sha256").hex()
    with TestClient(app) as client:
        for bad_cookie in (_TOKEN, legacy_hmac, "", "   "):
            res = client.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={bad_cookie}"},
            )
            assert res.status_code == 401
            assert res.headers.get("WWW-Authenticate") == "Bearer"


def test_token_rotation_invalidates_prior_sessions_and_store_is_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC 5: Token rotation invalidates old sessions; store evicts expired/oldest beyond cap."""
    clock = [5000.0]
    monkeypatch.setattr("nostromo_hq.security.time.monotonic", lambda: clock[0])

    # 1. Token rotation invalidates prior sessions.
    sid_v1 = create_session("token-alpha")
    assert is_valid_session(sid_v1, "token-alpha") is True
    assert is_valid_session(sid_v1, "token-beta") is False

    app_v2 = _make_app(tmp_path, token="token-beta")
    with TestClient(app_v2) as client_v2:
        assert (
            client_v2.get(
                "/api/uber-agent/state",
                headers={"Cookie": f"{SESSION_COOKIE_NAME}={sid_v1}"},
            ).status_code
            == 401
        )

    # 2. Bounded capacity evicts oldest entries when exceeding _MAX_SESSIONS.
    clear_sessions()
    issued: list[str] = []
    overflow = 20
    for _ in range(_MAX_SESSIONS + overflow):
        issued.append(create_session(_TOKEN))

    assert len(security._SESSIONS) == _MAX_SESSIONS
    for evicted_sid in issued[:overflow]:
        assert is_valid_session(evicted_sid, _TOKEN) is False
    for retained_sid in issued[overflow:]:
        assert is_valid_session(retained_sid, _TOKEN) is True

    # 3. Expired entries are pruned before evicting active ones.
    clear_sessions()
    old_sid = create_session(_TOKEN)
    clock[0] += SESSION_TTL_SECONDS + 10.0
    active_sids = [create_session(_TOKEN) for _ in range(_MAX_SESSIONS)]
    assert len(security._SESSIONS) == _MAX_SESSIONS
    assert is_valid_session(old_sid, _TOKEN) is False
    assert all(is_valid_session(s, _TOKEN) for s in active_sids)


def test_edge_cases_concurrency_and_bearer_auth_unaffected(tmp_path: Path) -> None:
    """AC 6: Malformed cookies, empty tokens, concurrent store access, and Bearer auth."""
    with pytest.raises(ValueError, match="auth token"):
        create_session("")
    with pytest.raises(ValueError, match="auth token"):
        create_session("   ")

    assert is_valid_session(None, _TOKEN) is False
    assert is_valid_session("", _TOKEN) is False
    assert is_valid_session("   ", _TOKEN) is False
    assert is_valid_session("café-🔑", _TOKEN) is False
    assert is_valid_session("x" * 4096, _TOKEN) is False
    assert is_valid_session("any", "") is False
    revoke_session(None)
    revoke_session("")

    # Concurrent session creation, validation, and revocation stays thread-safe and bounded.
    errors: list[BaseException] = []

    def _worker(worker_id: int) -> None:
        try:
            for idx in range(40):
                sid = create_session(_TOKEN)
                is_valid_session(sid, _TOKEN)
                if (worker_id + idx) % 3 == 0:
                    revoke_session(sid)
        except BaseException as exc:  # pragma: no cover - failure capture
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()

    assert errors == []
    assert len(security._SESSIONS) <= _MAX_SESSIONS

    # Bearer auth still works even alongside a revoked or malformed session cookie.
    app = _make_app(tmp_path)
    revoked = create_session(_TOKEN)
    revoke_session(revoked)
    with TestClient(app) as client:
        res = client.get(
            "/api/uber-agent/state",
            headers={
                "Authorization": f"Bearer {_TOKEN}",
                "Cookie": f"{SESSION_COOKIE_NAME}={revoked}",
            },
        )
        assert res.status_code == 200
