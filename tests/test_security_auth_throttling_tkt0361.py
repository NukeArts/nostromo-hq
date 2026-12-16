"""Regression tests for TKT-0361: atomic login throttling and session preservation."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nostromo_hq import auth_routes
from nostromo_hq.app import create_app
from nostromo_hq.security import (
    SESSION_COOKIE_NAME,
    AuthRateLimiter,
    clear_sessions,
)
from tests._test_helpers import make_settings

_STRONG_TOKEN = "hq-strong-secret-token-0123456789"


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_auth_app(
    tmp_path: Path,
    *,
    max_failures: int = 5,
    window_seconds: float = 60.0,
    clock: _FakeClock | None = None,
) -> Any:
    app = create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=_STRONG_TOKEN,
        )
    )
    resolved_clock = clock or _FakeClock()
    app.state.auth_rate_limiter = AuthRateLimiter(
        max_failures=max_failures,
        window_seconds=window_seconds,
        clock=resolved_clock,
    )
    app.state.session_login_rate_limiter = AuthRateLimiter(
        max_failures=max_failures,
        window_seconds=window_seconds,
        clock=resolved_clock,
    )
    return app


def test_check_attempt_atomicity_and_edge_cases() -> None:
    """check_attempt enforces bounds, skips verify when limited, and avoids double-counting."""
    clock = _FakeClock(100.0)
    limiter = AuthRateLimiter(max_failures=3, window_seconds=60.0, clock=clock)
    verify_calls = 0

    def _fail() -> bool:
        nonlocal verify_calls
        verify_calls += 1
        return False

    def _succeed() -> bool:
        nonlocal verify_calls
        verify_calls += 1
        return True

    # Valid verification succeeds without recording a failure.
    assert limiter.check_attempt("10.30.0.1", _succeed) == (True, None)
    assert verify_calls == 1
    assert limiter.tracked_ip_count == 0

    # Exactly 3 failures are permitted before rate limiting engages.
    for _ in range(3):
        assert limiter.check_attempt("10.30.0.1", _fail) == (False, None)
    assert verify_calls == 4
    assert limiter.retry_after_seconds("10.30.0.1") == 60

    # Once rate-limited, verify() must NOT be called (even if it would return True).
    authorized, retry_after = limiter.check_attempt("10.30.0.1", _succeed)
    assert authorized is False
    assert retry_after == 60
    assert verify_calls == 4

    # Advancing past the window clears the bucket and allows verification again.
    clock.advance(60.0)
    assert limiter.check_attempt("10.30.0.1", _succeed) == (True, None)
    assert verify_calls == 5


def test_check_attempt_concurrent_threads_strictly_bound_verifications() -> None:
    """Concurrent threads calling check_attempt cannot exceed max_failures verifications."""
    max_failures = 4
    total_threads = 16
    clock = _FakeClock(500.0)
    limiter = AuthRateLimiter(max_failures=max_failures, window_seconds=60.0, clock=clock)
    barrier = threading.Barrier(total_threads)
    results: list[tuple[bool, int | None]] = []
    results_lock = threading.Lock()
    verify_count = 0
    errors: list[Exception] = []

    def _verify_false() -> bool:
        nonlocal verify_count
        verify_count += 1
        return False

    def _worker() -> None:
        try:
            barrier.wait(timeout=5.0)
            outcome = limiter.check_attempt("10.30.0.5", _verify_false)
            with results_lock:
                results.append(outcome)
        except Exception as exc:  # pragma: no cover - defensive
            with results_lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(total_threads)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)

    assert errors == []
    assert len(results) == total_threads
    assert verify_count == max_failures
    failed_attempts = [r for r in results if r == (False, None)]
    limited_attempts = [r for r in results if r[0] is False and r[1] is not None]
    assert len(failed_attempts) == max_failures
    assert len(limited_attempts) == total_threads - max_failures
    assert all(retry >= 1 for _, retry in limited_attempts if retry is not None)


def test_concurrent_auth_session_requests_respect_max_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent POST /api/auth/session requests passing pre-body check stay <= max_failures."""
    max_failures = 3
    total_requests = 9
    clock = _FakeClock(2000.0)
    app = _make_auth_app(tmp_path, max_failures=max_failures, clock=clock)

    real_read_bounded_body = auth_routes._read_bounded_body
    real_tokens_match = auth_routes.tokens_match
    verify_calls = 0

    def _counting_tokens_match(candidate: str | None, expected_token: str | None) -> bool:
        nonlocal verify_calls
        verify_calls += 1
        return real_tokens_match(candidate, expected_token)

    monkeypatch.setattr(auth_routes, "tokens_match", _counting_tokens_match)

    async def _run_burst() -> list[httpx.Response]:
        # Force all requests past the pre-body fast-reject check simultaneously.
        arrived = 0
        release = asyncio.Event()

        async def _synchronized_read_body(request: Any, max_bytes: int) -> bytes:
            nonlocal arrived
            raw = await real_read_bounded_body(request, max_bytes)
            arrived += 1
            if arrived >= total_requests:
                release.set()
            await asyncio.wait_for(release.wait(), timeout=5.0)
            return raw

        monkeypatch.setattr(auth_routes, "_read_bounded_body", _synchronized_read_body)

        transport = httpx.ASGITransport(app=app, client=("10.30.0.20", 54000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            tasks = [
                client.post(
                    "/api/auth/session",
                    json={"token": f"wrong-token-{idx}"},
                )
                for idx in range(total_requests)
            ]
            return list(await asyncio.gather(*tasks))

    responses = asyncio.run(_run_burst())
    statuses = [res.status_code for res in responses]

    assert verify_calls == max_failures
    assert statuses.count(401) == max_failures
    assert statuses.count(429) == total_requests - max_failures
    for res in responses:
        assert res.headers.get("Cache-Control") == "no-store"
        if res.status_code == 429:
            assert int(res.headers["Retry-After"]) >= 1
            assert "set-cookie" not in res.headers


def test_rate_limited_ip_blocks_valid_session_and_bearer_until_window_expires(
    tmp_path: Path,
) -> None:
    """Rate-limited IP blocks Bearer/stale cookies while preserving valid sessions & login."""
    clear_sessions()
    clock = _FakeClock(3000.0)
    app = _make_auth_app(tmp_path, max_failures=4, clock=clock)
    shared_ip = ("10.30.0.50", 55000)

    authed_client = TestClient(app, client=shared_ip)
    attacker_client = TestClient(app, client=shared_ip)

    # Legitimate user signs in and obtains a valid session cookie.
    login_res = authed_client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_res.status_code == 204
    assert SESSION_COOKIE_NAME in authed_client.cookies

    # Normal authenticated requests do not accumulate failures or trigger lockouts.
    for _ in range(10):
        assert authed_client.get("/api/uber-agent/state").status_code == 200

    # Attacker from the same shared IP exhausts the middleware failure bucket.
    for _ in range(4):
        res = attacker_client.get(
            "/api/uber-agent/state",
            headers={"Authorization": "Bearer wrong-bearer-secret"},
        )
        assert res.status_code == 401

    # Bare credential-less request returns 401 without tripping 429 (TKT-0372).
    bare_unauth = attacker_client.get("/api/uber-agent/state")
    assert bare_unauth.status_code == 401
    assert bare_unauth.headers.get("WWW-Authenticate") == "Bearer"

    # Bad cookie and Bearer token from the rate-limited IP get 429.
    blocked_bad_cookie = attacker_client.get(
        "/api/uber-agent/state",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}=bogus-session-id"},
    )
    assert blocked_bad_cookie.status_code == 429
    assert int(blocked_bad_cookie.headers["Retry-After"]) >= 1
    assert blocked_bad_cookie.headers.get("Cache-Control") == "no-store"

    bearer_res = attacker_client.get(
        "/api/uber-agent/state",
        headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
    )
    assert bearer_res.status_code == 429
    assert int(bearer_res.headers["Retry-After"]) >= 1
    assert bearer_res.headers.get("Cache-Control") == "no-store"

    # Valid session cookie (without Authorization header) continues to succeed (TKT-0372).
    assert authed_client.get("/api/uber-agent/state").status_code == 200

    # POST /api/auth/session uses its own dedicated limiter and still rate-limits independently.
    for _ in range(4):
        res = attacker_client.post("/api/auth/session", json={"token": "bad-login-secret"})
        assert res.status_code == 401
    blocked_login = attacker_client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert blocked_login.status_code == 429
    assert int(blocked_login.headers["Retry-After"]) >= 1
    assert blocked_login.headers.get("Cache-Control") == "no-store"

    # Once the lockout window expires, both Bearer token and login succeed again.
    clock.advance(60.0)
    assert authed_client.get("/api/uber-agent/state").status_code == 200
    assert (
        attacker_client.get(
            "/api/uber-agent/state",
            headers={"Authorization": f"Bearer {_STRONG_TOKEN}"},
        ).status_code
        == 200
    )
    login_after = attacker_client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
    assert login_after.status_code == 204


def test_protected_route_unauthorized_requests_count_once_then_rate_limit(
    tmp_path: Path,
) -> None:
    """Unauthorized protected-route requests return 401 up to max_failures, then 429."""
    clock = _FakeClock(4000.0)
    app = _make_auth_app(tmp_path, max_failures=3, clock=clock)
    client = TestClient(app, client=("10.30.0.60", 56000))

    # Exactly 3 bad-credential requests return 401 (no double-counting).
    bad_headers = {"Authorization": "Bearer wrong-token"}
    for _ in range(3):
        res = client.get("/api/uber-agent/state", headers=bad_headers)
        assert res.status_code == 401

    # 4th and 5th bad-credential requests return 429 with Retry-After and Cache-Control: no-store.
    for _ in range(2):
        res = client.get("/api/uber-agent/state", headers=bad_headers)
        assert res.status_code == 429
        assert int(res.headers["Retry-After"]) == 60
        assert res.headers.get("Cache-Control") == "no-store"

    # Advancing past the window restores normal 401 behavior.
    clock.advance(60.0)
    assert client.get("/api/uber-agent/state", headers=bad_headers).status_code == 401


def test_godel_check_attempt_reentrancy_exception_safety_and_ip_normalization() -> None:
    """GÖDEL: check_attempt handles re-entrant reads, verify exceptions, and IP normalization."""
    clock = _FakeClock(5000.0)
    limiter = AuthRateLimiter(max_failures=2, window_seconds=60.0, clock=clock)

    # 1. Re-entrant limiter reads inside verify() must not deadlock (RLock invariant).
    reentrant_observations: list[tuple[int | None, int]] = []

    def _reentrant_verify() -> bool:
        reentrant_observations.append(
            (limiter.retry_after_seconds("10.30.0.99"), limiter.tracked_ip_count)
        )
        return True

    assert limiter.check_attempt("10.30.0.99", _reentrant_verify) == (True, None)
    assert reentrant_observations == [(None, 0)]

    # 2. If verify() raises, the lock must be released cleanly without recording a failure.
    def _exploding_verify() -> bool:
        raise RuntimeError("transient verifier failure")

    with pytest.raises(RuntimeError, match="transient verifier failure"):
        limiter.check_attempt("10.30.0.99", _exploding_verify)
    assert limiter.tracked_ip_count == 0

    # 3. Whitespace-padded IPs must share the same bucket as the canonical IP.
    assert limiter.check_attempt(" 10.30.0.99 ", lambda: False) == (False, None)
    assert limiter.check_attempt("10.30.0.99", lambda: False) == (False, None)
    verify_called = False

    def _should_not_run() -> bool:
        nonlocal verify_called
        verify_called = True
        return True

    assert limiter.check_attempt("  10.30.0.99\t", _should_not_run) == (False, 60)
    assert verify_called is False

    # 4. Empty and whitespace-only IPs share the canonical "unknown" bucket.
    assert limiter.check_attempt("", lambda: False) == (False, None)
    assert limiter.check_attempt("   ", lambda: False) == (False, None)
    assert limiter.check_attempt("unknown", _should_not_run) == (False, 60)
    assert verify_called is False


def test_godel_concurrent_mixed_login_burst_and_prebody_oversized_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL: Valid login arriving after concurrent failures gets 429; oversized body fast-429s."""
    clear_sessions()
    max_failures = 2
    clock = _FakeClock(6000.0)
    app = _make_auth_app(tmp_path, max_failures=max_failures, clock=clock)

    real_read_bounded_body = auth_routes._read_bounded_body
    real_tokens_match = auth_routes.tokens_match
    verify_calls = 0

    def _counting_tokens_match(candidate: str | None, expected_token: str | None) -> bool:
        nonlocal verify_calls
        verify_calls += 1
        return real_tokens_match(candidate, expected_token)

    monkeypatch.setattr(auth_routes, "tokens_match", _counting_tokens_match)

    async def _run_mixed_burst() -> list[httpx.Response]:
        all_past_precheck = asyncio.Event()
        bad_done = asyncio.Event()
        arrived = 0

        async def _staged_read_body(request: Any, max_bytes: int) -> bytes:
            nonlocal arrived
            raw = await real_read_bounded_body(request, max_bytes)
            arrived += 1
            if arrived >= max_failures + 1:
                all_past_precheck.set()
            await asyncio.wait_for(all_past_precheck.wait(), timeout=5.0)
            if _STRONG_TOKEN.encode("utf-8") in raw:
                await asyncio.wait_for(bad_done.wait(), timeout=5.0)
            return raw

        monkeypatch.setattr(auth_routes, "_read_bounded_body", _staged_read_body)

        transport = httpx.ASGITransport(app=app, client=("10.30.0.70", 57000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:

            async def _bad_login(idx: int) -> httpx.Response:
                return await client.post(
                    "/api/auth/session",
                    json={"token": f"wrong-token-{idx}"},
                )

            async def _run_bad_group() -> list[httpx.Response]:
                res = list(await asyncio.gather(*(_bad_login(i) for i in range(max_failures))))
                bad_done.set()
                return res

            valid_task = asyncio.create_task(
                client.post("/api/auth/session", json={"token": _STRONG_TOKEN})
            )
            bad_responses = await _run_bad_group()
            valid_response = await valid_task
            return [*bad_responses, valid_response]

    responses = asyncio.run(_run_mixed_burst())
    bad_responses = responses[:max_failures]
    valid_response = responses[-1]

    assert [r.status_code for r in bad_responses] == [401, 401]
    assert valid_response.status_code == 429
    assert verify_calls == max_failures
    assert int(valid_response.headers["Retry-After"]) >= 1
    assert valid_response.headers.get("Cache-Control") == "no-store"
    assert "set-cookie" not in valid_response.headers

    # Once rate-limited, an oversized payload (>8 KiB) must fast-reject with 429, not 413.
    client = TestClient(app, client=("10.30.0.70", 57000))
    oversized = client.post(
        "/api/auth/session",
        content=b"x" * 10000,
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 429
    assert oversized.headers.get("Cache-Control") == "no-store"
    assert int(oversized.headers["Retry-After"]) >= 1


def test_godel_protected_route_root_429_headers_logout_transition_and_concurrent_burst(
    tmp_path: Path,
) -> None:
    """GÖDEL: '/' preserves no-store on 429; logout works when limited; concurrent burst bounds."""
    clear_sessions()
    max_failures = 3
    clock = _FakeClock(7000.0)
    app = _make_auth_app(tmp_path, max_failures=max_failures, clock=clock)
    shared_ip = ("10.30.0.80", 58000)

    # Sign in a legitimate user before triggering rate limits.
    authed_client = TestClient(app, client=shared_ip)
    assert authed_client.post("/api/auth/session", json={"token": _STRONG_TOKEN}).status_code == 204

    # Concurrent invalid-credential burst against a protected route yields exact 401/429 split.
    total_requests = 8
    bad_headers = {"Authorization": "Bearer wrong-burst-token"}

    async def _run_protected_burst() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app, client=shared_ip)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            tasks = [
                client.get("/api/uber-agent/state", headers=bad_headers)
                for _ in range(total_requests)
            ]
            return list(await asyncio.gather(*tasks))

    burst_responses = asyncio.run(_run_protected_burst())
    burst_statuses = [res.status_code for res in burst_responses]
    assert burst_statuses.count(401) == max_failures
    assert burst_statuses.count(429) == total_requests - max_failures

    # GET / (normally Cache-Control: no-cache) must preserve Cache-Control: no-store on 429.
    attacker_client = TestClient(app, client=shared_ip)
    root_429 = attacker_client.get("/", headers=bad_headers)
    assert root_429.status_code == 429
    assert root_429.headers.get("Cache-Control") == "no-store"
    assert int(root_429.headers["Retry-After"]) == 60
    assert root_429.headers.get("X-Content-Type-Options") == "nosniff"
    assert root_429.headers.get("X-Frame-Options") == "DENY"

    # Valid session cookie still succeeds while IP is rate-limited (TKT-0372), and logout works.
    assert authed_client.get("/api/uber-agent/state").status_code == 200
    stale_cookie_val = authed_client.cookies.get(SESSION_COOKIE_NAME)
    logout_res = authed_client.delete("/api/auth/session")
    assert logout_res.status_code == 204
    # Replaying the revoked session cookie from the rate-limited IP returns 429.
    after_logout = attacker_client.get(
        "/api/uber-agent/state",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={stale_cookie_val}"},
    )
    assert after_logout.status_code == 429
    assert after_logout.headers.get("Cache-Control") == "no-store"
    assert int(after_logout.headers["Retry-After"]) == 60
    # After window expires, the revoked session cookie is rejected with 401.
    clock.advance(60.0)
    assert (
        attacker_client.get(
            "/api/uber-agent/state",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={stale_cookie_val}"},
        ).status_code
        == 401
    )
