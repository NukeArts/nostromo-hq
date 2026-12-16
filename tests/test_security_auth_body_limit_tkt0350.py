"""Regression tests for TKT-0350: bounded request body read on POST /api/auth/session."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from nostromo_hq.app import create_app
from nostromo_hq.auth_routes import _MAX_AUTH_BODY_BYTES
from nostromo_hq.security import SESSION_COOKIE_NAME
from tests._test_helpers import make_settings

_TEST_TOKEN = "hq-bounded-body-token-7a6b5c4d"


def _make_auth_app(tmp_path: Path, *, token: str | None = _TEST_TOKEN) -> Any:
    return create_app(
        make_settings(
            tmp_path,
            projects=("demo-app",),
            auth_token=token,
        )
    )


async def _asgi_post_auth_session(
    app: Any,
    *,
    headers: list[tuple[bytes, bytes]],
    chunks: list[bytes],
) -> tuple[int, dict[str, str], bytes, int]:
    """Invoke the ASGI app directly on POST /api/auth/session and count receive() calls."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/session",
        "raw_path": b"/api/auth/session",
        "query_string": b"",
        "headers": [(b"host", b"localhost:8080"), *headers],
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8080),
    }
    receive_calls = 0
    chunk_iter = iter(chunks)
    exhausted = False

    async def receive() -> dict[str, Any]:
        nonlocal receive_calls, exhausted
        receive_calls += 1
        if exhausted:
            return {"type": "http.request", "body": b"", "more_body": False}
        try:
            chunk = next(chunk_iter)
        except StopIteration:
            exhausted = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.request", "body": chunk, "more_body": True}

    status_code = 0
    resp_headers: dict[str, str] = {}
    body_parts: list[bytes] = []

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
            for raw_k, raw_v in message.get("headers", []):
                resp_headers[raw_k.decode("latin-1").lower()] = raw_v.decode("latin-1")
        elif message["type"] == "http.response.body":
            body_parts.append(message.get("body", b""))

    await app(scope, receive, send)
    return status_code, resp_headers, b"".join(body_parts), receive_calls


def test_exact_8192_byte_json_and_form_payloads_succeed(tmp_path: Path) -> None:
    """AC 3 & AC 4a: Payloads up to and including 8192 bytes authenticate cleanly."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    base_json = json.dumps({"token": _TEST_TOKEN}).encode("utf-8")
    pad_len = _MAX_AUTH_BODY_BYTES - len(base_json)
    assert pad_len > 0
    exact_json_body = base_json + (b" " * pad_len)
    assert len(exact_json_body) == _MAX_AUTH_BODY_BYTES

    res_json = client.post(
        "/api/auth/session",
        content=exact_json_body,
        headers={"Content-Type": "application/json"},
    )
    assert res_json.status_code == 204
    assert res_json.headers.get("cache-control") == "no-store"
    assert f"{SESSION_COOKIE_NAME}=" in res_json.headers.get("set-cookie", "")

    base_form = f"token={_TEST_TOKEN}&pad=".encode("ascii")
    form_pad_len = _MAX_AUTH_BODY_BYTES - len(base_form)
    assert form_pad_len > 0
    exact_form_body = base_form + (b"a" * form_pad_len)
    assert len(exact_form_body) == _MAX_AUTH_BODY_BYTES

    res_form = client.post(
        "/api/auth/session",
        content=exact_form_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )
    assert res_form.status_code == 303
    assert res_form.headers.get("location") == "/"
    assert res_form.headers.get("cache-control") == "no-store"
    assert f"{SESSION_COOKIE_NAME}=" in res_form.headers.get("set-cookie", "")


def test_8193_byte_json_and_form_payloads_return_413_with_no_store(tmp_path: Path) -> None:
    """AC 1 & AC 4b/d: 8193-byte payloads return 413 with Cache-Control: no-store."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    base_json = json.dumps({"token": _TEST_TOKEN}).encode("utf-8")
    oversized_json = base_json + (b" " * (_MAX_AUTH_BODY_BYTES + 1 - len(base_json)))
    assert len(oversized_json) == _MAX_AUTH_BODY_BYTES + 1

    res_json = client.post(
        "/api/auth/session",
        content=oversized_json,
        headers={"Content-Type": "application/json"},
    )
    assert res_json.status_code == 413
    assert res_json.headers.get("cache-control") == "no-store"
    assert "set-cookie" not in res_json.headers

    base_form = f"token={_TEST_TOKEN}&pad=".encode("ascii")
    oversized_form = base_form + (b"a" * (_MAX_AUTH_BODY_BYTES + 1 - len(base_form)))
    assert len(oversized_form) == _MAX_AUTH_BODY_BYTES + 1

    res_form = client.post(
        "/api/auth/session",
        content=oversized_form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert res_form.status_code == 413
    assert res_form.headers.get("cache-control") == "no-store"
    assert "set-cookie" not in res_form.headers


@pytest.mark.parametrize(
    "cl_headers",
    [
        [(b"content-length", b"8193")],
        [(b"content-length", b"104857600")],
        [(b"content-length", b"9" * 5000)],
        [(b"content-length", b"10"), (b"content-length", b"9000")],
        [(b"content-length", b"10, 9000")],
    ],
)
def test_oversized_content_length_rejects_without_reading_body(
    tmp_path: Path,
    cl_headers: list[tuple[bytes, bytes]],
) -> None:
    """AC 1: Oversized Content-Length (including duplicates/huge values) never calls receive()."""
    app = _make_auth_app(tmp_path)
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json"), *cl_headers],
            chunks=[b"x" * 1024] * 100,
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert "set-cookie" not in headers
    assert receive_calls == 0


def test_chunked_stream_aborts_immediately_after_crossing_8192_bytes(tmp_path: Path) -> None:
    """AC 2 & AC 4c: Oversized chunked streams stop consuming chunks right after 8192 bytes."""
    app = _make_auth_app(tmp_path)

    # 100 x 1 KiB chunks without Content-Length: reads 8 KiB (8 calls), aborts on 9th chunk.
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json")],
            chunks=[b"a" * 1024] * 100,
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert receive_calls == 9


def test_single_huge_chunk_aborts_on_first_receive(tmp_path: Path) -> None:
    """GÖDEL edge case: Single chunk > 8192 bytes aborts on first receive without reading more."""
    app = _make_auth_app(tmp_path)
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json")],
            chunks=[b"z" * 16384, b"z" * 16384, b"z" * 16384],
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert receive_calls == 1


def test_many_tiny_chunks_abort_at_byte_8193(tmp_path: Path) -> None:
    """GÖDEL edge case: Many 1-byte chunks abort immediately on byte 8193."""
    app = _make_auth_app(tmp_path)
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json")],
            chunks=[b"a"] * 10000,
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert receive_calls == _MAX_AUTH_BODY_BYTES + 1


@pytest.mark.parametrize("raw_cl", [b"10", b"not-a-number", b"-5"])
def test_spoofed_or_malformed_content_length_still_enforces_bounded_stream(
    tmp_path: Path,
    raw_cl: bytes,
) -> None:
    """AC 2 & GÖDEL edge case: Spoofed/malformed Content-Length cannot bypass 8192-byte cap."""
    app = _make_auth_app(tmp_path)

    # Oversized actual stream -> 413 with early abort.
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", raw_cl),
            ],
            chunks=[b"b" * 1024] * 50,
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert receive_calls == 9

    # Valid small payload with malformed/negative Content-Length still authenticates safely.
    valid_body = json.dumps({"token": _TEST_TOKEN}).encode("utf-8")
    ok_status, ok_headers, _ok_body, _ok_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", raw_cl),
            ],
            chunks=[valid_body],
        )
    )
    assert ok_status == 204
    assert ok_headers.get("cache-control") == "no-store"
    assert f"{SESSION_COOKIE_NAME}=" in ok_headers.get("set-cookie", "")


def test_unconfigured_auth_returns_400_before_reading_oversized_body(tmp_path: Path) -> None:
    """AC 3 & GÖDEL edge case: Unconfigured auth returns 400 without consuming body."""
    app = _make_auth_app(tmp_path, token=None)

    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", b"999999"),
            ],
            chunks=[b"x" * 16384] * 10,
        )
    )
    assert status_code == 400
    assert headers.get("cache-control") == "no-store"
    assert "set-cookie" not in headers
    assert receive_calls == 0


def test_invalid_token_within_limit_still_returns_401(tmp_path: Path) -> None:
    """AC 3: Invalid token within 8192 bytes preserves 401 + WWW-Authenticate + no-store."""
    app = _make_auth_app(tmp_path)
    client = TestClient(app)

    res = client.post("/api/auth/session", json={"token": "wrong-token"})
    assert res.status_code == 401
    assert res.headers.get("www-authenticate") == "Bearer"
    assert res.headers.get("cache-control") == "no-store"
    assert "set-cookie" not in res.headers


# ---------------------------------------------------------------------------
# QA GÖDEL Check: Adversarial boundary, encoding, and disconnect probes
# ---------------------------------------------------------------------------


def test_godel_multi_chunk_utf8_split_boundary_8192_vs_8193(tmp_path: Path) -> None:
    """GÖDEL probe 1: Multi-byte UTF-8 split mid-codepoint passes at 8192 B, aborts at 8193 B."""
    app = _make_auth_app(tmp_path)

    # Build a valid JSON payload containing multi-byte UTF-8 characters (4-byte emoji).
    prefix = json.dumps({"token": _TEST_TOKEN, "note": "🚀✨"}, ensure_ascii=False).encode("utf-8")
    pad_len = _MAX_AUTH_BODY_BYTES - len(prefix)
    assert pad_len > 0
    exact_payload = prefix + (b" " * pad_len)
    assert len(exact_payload) == _MAX_AUTH_BODY_BYTES

    # Split directly inside the 4-byte UTF-8 sequence for "🚀" so no single chunk is valid UTF-8.
    emoji_offset = exact_payload.index("🚀".encode())
    chunks_exact = [
        exact_payload[: emoji_offset + 2],
        exact_payload[emoji_offset + 2 : emoji_offset + 5],
        exact_payload[emoji_offset + 5 :],
    ]
    status_ok, headers_ok, _body_ok, _calls_ok = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json; charset=utf-8")],
            chunks=chunks_exact,
        )
    )
    assert status_ok == 204
    assert headers_ok.get("cache-control") == "no-store"
    assert f"{SESSION_COOKIE_NAME}=" in headers_ok.get("set-cookie", "")

    # Adding a 1-byte trailing chunk crosses 8192 -> immediate 413 without reading further chunks.
    status_over, headers_over, _body_over, calls_over = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json; charset=utf-8")],
            chunks=[*chunks_exact, b" ", b" " * 4096],
        )
    )
    assert status_over == 413
    assert headers_over.get("cache-control") == "no-store"
    assert "set-cookie" not in headers_over
    assert calls_over == len(chunks_exact) + 1


@pytest.mark.parametrize(
    ("raw_cl", "expect_zero_receive"),
    [
        (b"0" * 20 + b"8193", True),
        # Exceeds Python's 4300-digit int() limit with leading zeros or '+' sign:
        # falls back to bounded streaming without crashing (500) or unbounded buffering.
        (b"0" * 5000 + b"9000", False),
        (b"+" + b"9" * 5000, False),
    ],
)
def test_godel_extreme_leading_zero_and_signed_content_length_bounds_memory(
    tmp_path: Path,
    raw_cl: bytes,
    expect_zero_receive: bool,
) -> None:
    """GÖDEL probe 2: Pathological Content-Length headers never 500 or bypass the 8 KiB cap."""
    app = _make_auth_app(tmp_path)
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", raw_cl),
            ],
            chunks=[b"x" * 1024] * 30,
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert "set-cookie" not in headers
    if expect_zero_receive:
        assert receive_calls == 0
    else:
        assert receive_calls == 9


def test_godel_spoofed_exact_8192_cl_with_8193_stream_and_empty_headers(tmp_path: Path) -> None:
    """GÖDEL probe 3: Spoofed Content-Length: 8192 with 8193 B stream aborts; empty headers 401."""
    app = _make_auth_app(tmp_path)

    # Off-by-one spoofed Content-Length: declares 8192, actually streams 8192 + 1 + 4096 bytes.
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[
                (b"content-type", b"application/json"),
                (b"content-length", str(_MAX_AUTH_BODY_BYTES).encode("ascii")),
            ],
            chunks=[b"a" * 4096, b"b" * 4096, b"c", b"d" * 4096],
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert receive_calls == 3

    # Empty body with zero or comma/whitespace-only Content-Length returns 401 cleanly.
    for empty_cl in (b"0", b" , , "):
        st, hdrs, _b, _calls = asyncio.run(
            _asgi_post_auth_session(
                app,
                headers=[
                    (b"content-type", b"application/json"),
                    (b"content-length", empty_cl),
                ],
                chunks=[],
            )
        )
        assert st == 401
        assert hdrs.get("www-authenticate") == "Bearer"
        assert hdrs.get("cache-control") == "no-store"


def test_godel_invalid_utf8_binary_at_8192_vs_8193_and_client_disconnect(tmp_path: Path) -> None:
    """GÖDEL probe 4: Invalid UTF-8 returns 401 at 8192 B / 413 at 8193 B; disconnect exits."""
    app = _make_auth_app(tmp_path)

    # Exact 8192 bytes of invalid UTF-8 -> 401 (never 500).
    st_8192, hdrs_8192, _b1, _c1 = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json")],
            chunks=[b"\xff\xfe" * (_MAX_AUTH_BODY_BYTES // 2)],
        )
    )
    assert st_8192 == 401
    assert hdrs_8192.get("cache-control") == "no-store"

    # 8193 bytes of invalid UTF-8 -> 413 before decoding.
    st_8193, hdrs_8193, _b2, calls_8193 = asyncio.run(
        _asgi_post_auth_session(
            app,
            headers=[(b"content-type", b"application/json")],
            chunks=[b"\xff\xfe" * (_MAX_AUTH_BODY_BYTES // 2), b"\xff", b"\xfe" * 1024],
        )
    )
    assert st_8193 == 413
    assert hdrs_8193.get("cache-control") == "no-store"
    assert calls_8193 == 2

    # Mid-stream client disconnect raises ClientDisconnect cleanly without hanging.
    async def _run_disconnect() -> None:
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/auth/session",
            "raw_path": b"/api/auth/session",
            "query_string": b"",
            "headers": [
                (b"host", b"localhost:8080"),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 54321),
            "server": ("127.0.0.1", 8080),
        }
        messages = iter(
            [
                {"type": "http.request", "body": b'{"token": "', "more_body": True},
                {"type": "http.disconnect"},
            ]
        )

        async def receive() -> dict[str, Any]:
            return next(messages)

        async def send(_message: dict[str, Any]) -> None:
            return None

        await app(scope, receive, send)

    with pytest.raises(ClientDisconnect):
        asyncio.run(_run_disconnect())
