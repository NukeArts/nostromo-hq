"""Regression tests for TKT-0374: bounded request body sizes on typed JSON endpoints."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES
from nostromo_hq.routes.http_utils import (
    CUSTOM_STREAMING_BODY_ROUTES,
    MAX_JSON_BODY_BYTES,
    MAX_LARGE_JSON_BODY_BYTES,
)
from tests._test_helpers import make_settings

_VALID_PNG_HEADER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_AUTH_TOKEN = "hq-tkt0374-test-token-9f8e7d6c5b"

_EXPECTED_LARGE_JSON_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/uber-agent/message"),
        ("POST", "/api/projects/{project_name}/design/chat"),
        ("POST", "/api/projects/{project_name}/design/generate-concept"),
        ("PUT", "/api/projects/{project_name}/design/brand"),
        ("POST", "/api/tickets/{ticket_id}/dialogue"),
    }
)


async def _asgi_send_chunked(
    app: Any,
    *,
    method: str,
    path: str,
    chunks: list[bytes],
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, dict[str, str], bytes, int]:
    """Invoke the ASGI app with chunked body (no Content-Length) and count receive() calls."""
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [
            (b"host", b"localhost:8080"),
            (b"content-type", b"application/json"),
            *(headers or []),
        ],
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


def test_every_mutating_api_route_has_explicit_body_bound_policy(tmp_path: Path) -> None:
    """GÖDEL check: zero typed JSON POST/PUT/PATCH routes remain unbounded."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    seen_custom: set[tuple[str, str]] = set()
    seen_large: set[tuple[str, str]] = set()

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        mutating_methods = route.methods & {"POST", "PUT", "PATCH"}
        if not mutating_methods:
            continue
        for method in mutating_methods:
            key = (method, route.path)
            if key in CUSTOM_STREAMING_BODY_ROUTES:
                assert route.max_body_size is None, f"{key} must preserve custom streaming handler"
                seen_custom.add(key)
            elif key in _EXPECTED_LARGE_JSON_ROUTES:
                assert route.max_body_size == MAX_LARGE_JSON_BODY_BYTES, (
                    f"{key} expected 1 MiB limit, got {route.max_body_size}"
                )
                seen_large.add(key)
            else:
                assert route.max_body_size == MAX_JSON_BODY_BYTES, (
                    f"{key} expected 64 KiB default limit, got {route.max_body_size}"
                )

    assert seen_custom == CUSTOM_STREAMING_BODY_ROUTES
    assert seen_large == _EXPECTED_LARGE_JSON_ROUTES


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/dependencies/cve-scan"),
        ("POST", "/api/power-profile"),
        ("POST", "/api/autopilot"),
        ("PATCH", "/api/tickets/TKT-0001/status"),
    ],
)
def test_default_64k_json_routes_reject_oversized_content_length_before_handler(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
) -> None:
    """Standard control routes reject > 64 KiB JSON payloads with 413 before handler runs."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))

    called = False

    def _fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Route handler must not execute for oversized body")

    monkeypatch.setattr(app.state.cve_researcher_manager, "start_scan", _fail_if_called)

    client = TestClient(app)
    oversized = b'{"pad":"' + (b"x" * (MAX_JSON_BODY_BYTES + 128)) + b'"}'
    res = client.request(
        method,
        path,
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 413
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert not called


def test_default_64k_json_route_rejects_oversized_chunked_stream_early(tmp_path: Path) -> None:
    """Chunked stream without Content-Length aborts with 413 as soon as 64 KiB is crossed."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))

    # 30 x 8 KiB chunks = 240 KiB total; crossing 64 KiB happens on chunk 9.
    chunks = [b'{"pad":"' + (b"a" * (8192 - 8))] + [b"a" * 8192] * 29
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_send_chunked(
            app,
            method="POST",
            path="/api/dependencies/cve-scan",
            chunks=chunks,
        )
    )
    assert status_code == 413
    assert headers.get("x-content-type-options") == "nosniff"
    assert receive_calls == 9


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/uber-agent/message"),
        ("POST", "/api/projects/demo-app/design/chat"),
        ("POST", "/api/projects/demo-app/design/generate-concept"),
        ("PUT", "/api/projects/demo-app/design/brand"),
        ("POST", "/api/tickets/TKT-0001/dialogue"),
    ],
)
def test_large_1mib_json_routes_reject_oversized_payloads_with_413(
    tmp_path: Path,
    method: str,
    path: str,
) -> None:
    """Large-text JSON routes reject > 1 MiB payloads with 413 before handler executes."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    oversized = b'{"message":"' + (b"m" * (MAX_LARGE_JSON_BODY_BYTES + 256)) + b'"}'
    res = client.request(
        method,
        path,
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 413
    assert res.headers.get("x-content-type-options") == "nosniff"


def test_large_1mib_json_route_rejects_oversized_chunked_stream_early(tmp_path: Path) -> None:
    """Chunked stream > 1 MiB on /api/uber-agent/message aborts with 413 without reading all."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))

    # 30 x 64 KiB chunks = 1.875 MiB; crossing 1 MiB (16 chunks) happens on chunk 17.
    chunks = [b'{"text":"' + (b"b" * (65536 - 9))] + [b"b" * 65536] * 29
    status_code, _headers, _body, receive_calls = asyncio.run(
        _asgi_send_chunked(
            app,
            method="POST",
            path="/api/uber-agent/message",
            chunks=chunks,
        )
    )
    assert status_code == 413
    assert receive_calls == 17


def test_valid_payloads_within_64k_and_1mib_limits_succeed(tmp_path: Path) -> None:
    """Valid payloads within 64 KiB (default) and > 64 KiB <= 1 MiB (large) both succeed."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    # 1. Standard 64 KiB control route succeeds with normal payload.
    res_power = client.post(
        "/api/power-profile",
        json={"profile": "balanced"},
    )
    assert res_power.status_code == 200

    # 2. Large 1 MiB route accepts a > 64 KiB JSON payload (65 KiB brand_markdown + JSON envelope).
    large_brand_md = "# Brand Guidelines\n\n" + ("Color token guidance.\n" * 2900)
    assert len(large_brand_md) <= 65536
    brand_payload = json.dumps(
        {
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": large_brand_md,
        }
    ).encode("utf-8")
    assert len(brand_payload) > MAX_JSON_BODY_BYTES
    assert len(brand_payload) < MAX_LARGE_JSON_BODY_BYTES

    res_brand = client.put(
        "/api/projects/demo-app/design/brand",
        content=brand_payload,
        headers={"Content-Type": "application/json"},
    )
    assert res_brand.status_code == 200
    assert res_brand.json()["design"]["mode"] == "custom"


def test_auth_session_preserves_8k_limit_and_no_store_even_above_64k(tmp_path: Path) -> None:
    """POST /api/auth/session keeps 8 KiB cap and Cache-Control: no-store even for > 64 KiB."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",), auth_token=_AUTH_TOKEN))
    client = TestClient(app)

    for size in (9 * 1024, MAX_JSON_BODY_BYTES + 4096):
        payload = json.dumps({"token": _AUTH_TOKEN}).encode("utf-8")
        padded = payload + (b" " * (size - len(payload)))
        res = client.post(
            "/api/auth/session",
            content=padded,
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 413
        assert res.headers.get("cache-control") == "no-store"
        assert "set-cookie" not in res.headers

    # Chunked > 64 KiB stream also keeps Cache-Control: no-store and aborts on chunk 1.
    status_code, headers, _body, receive_calls = asyncio.run(
        _asgi_send_chunked(
            app,
            method="POST",
            path="/api/auth/session",
            chunks=[b"z" * (MAX_JSON_BODY_BYTES + 1024), b"z" * 16384],
        )
    )
    assert status_code == 413
    assert headers.get("cache-control") == "no-store"
    assert "set-cookie" not in headers
    assert receive_calls == 1


def test_image_upload_routes_accept_over_64k_and_preserve_400_on_oversized(tmp_path: Path) -> None:
    """Image uploads > 64 KiB succeed on both upload routes, and > MAX_UPLOAD_BYTES returns 400."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    # 80 KiB valid PNG (> 64 KiB app default, well within MAX_UPLOAD_BYTES).
    png_80k = _VALID_PNG_HEADER + (b"\x00" * (80 * 1024 - len(_VALID_PNG_HEADER)))
    assert len(png_80k) > MAX_JSON_BODY_BYTES

    res_uber = client.post(
        "/api/uber-agent/upload",
        content=png_80k,
        headers={"Content-Type": "image/png", "X-Upload-Filename": "large-shot.png"},
    )
    assert res_uber.status_code == 201
    assert res_uber.json()["size_bytes"] == len(png_80k)

    res_ref = client.post(
        "/api/projects/demo-app/design/refs",
        content=png_80k,
        headers={"Content-Type": "image/png", "X-Upload-Filename": "ref-shot.png"},
    )
    assert res_ref.status_code == 201
    assert res_ref.json()["size_bytes"] == len(png_80k)

    # Oversized upload (> MAX_UPLOAD_BYTES) still returns 400 from read_bounded_upload_bytes.
    oversized_png = _VALID_PNG_HEADER + (b"\x00" * (MAX_UPLOAD_BYTES + 64))
    res_uber_too_big = client.post(
        "/api/uber-agent/upload",
        content=oversized_png,
        headers={"Content-Type": "image/png"},
    )
    assert res_uber_too_big.status_code == 400

    res_ref_too_big = client.post(
        "/api/projects/demo-app/design/refs",
        content=oversized_png,
        headers={"Content-Type": "image/png"},
    )
    assert res_ref_too_big.status_code == 400


def test_godel_exact_byte_boundaries_64k_and_1mib(tmp_path: Path) -> None:
    """GÖDEL probe: exact N-byte bodies succeed while (N+1)-byte bodies return 413."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    client = TestClient(app)

    # 1. Exact 64 KiB boundary on default control route.
    base_power = b'{"profile":"balanced"}'
    exact_64k = base_power + (b" " * (MAX_JSON_BODY_BYTES - len(base_power)))
    assert len(exact_64k) == MAX_JSON_BODY_BYTES
    res_exact_64k = client.post(
        "/api/power-profile",
        content=exact_64k,
        headers={"Content-Type": "application/json"},
    )
    assert res_exact_64k.status_code == 200

    over_64k_by_one = exact_64k + b" "
    assert len(over_64k_by_one) == MAX_JSON_BODY_BYTES + 1
    res_over_64k = client.post(
        "/api/power-profile",
        content=over_64k_by_one,
        headers={"Content-Type": "application/json"},
    )
    assert res_over_64k.status_code == 413

    # 2. Exact 1 MiB boundary on large-text route.
    base_brand = json.dumps(
        {
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": "# Brand\n",
        }
    ).encode("utf-8")
    exact_1mib = base_brand + (b" " * (MAX_LARGE_JSON_BODY_BYTES - len(base_brand)))
    assert len(exact_1mib) == MAX_LARGE_JSON_BODY_BYTES
    res_exact_1mib = client.put(
        "/api/projects/demo-app/design/brand",
        content=exact_1mib,
        headers={"Content-Type": "application/json"},
    )
    assert res_exact_1mib.status_code == 200

    over_1mib_by_one = exact_1mib + b" "
    assert len(over_1mib_by_one) == MAX_LARGE_JSON_BODY_BYTES + 1
    res_over_1mib = client.put(
        "/api/projects/demo-app/design/brand",
        content=over_1mib_by_one,
        headers={"Content-Type": "application/json"},
    )
    assert res_over_1mib.status_code == 413


@pytest.mark.parametrize("spoofed_cl", [b"10", b"not-a-number", b"-1"])
def test_godel_spoofed_or_malformed_content_length_cannot_bypass_stream_cap(
    tmp_path: Path,
    spoofed_cl: bytes,
) -> None:
    """GÖDEL probe: lying/malformed Content-Length cannot bypass streaming byte counting."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))
    chunks = [b'{"pad":"' + (b"x" * (8192 - 8))] + [b"x" * 8192] * 19
    status_code, _headers, _body, receive_calls = asyncio.run(
        _asgi_send_chunked(
            app,
            method="POST",
            path="/api/dependencies/cve-scan",
            chunks=chunks,
            headers=[(b"content-length", spoofed_cl)],
        )
    )
    assert status_code == 413
    assert receive_calls == 9


def test_godel_unauthenticated_oversized_request_rejected_before_body_read(
    tmp_path: Path,
) -> None:
    """GÖDEL probe: AuthMiddleware rejects unauthenticated oversized requests with 0 body reads."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",), auth_token=_AUTH_TOKEN))

    for path in ("/api/dependencies/cve-scan", "/api/uber-agent/message"):
        chunks = [b"x" * 65536] * 20
        status_code, _headers, _body, receive_calls = asyncio.run(
            _asgi_send_chunked(
                app,
                method="POST",
                path=path,
                chunks=chunks,
            )
        )
        assert status_code == 401
        assert receive_calls == 0


def test_godel_custom_streaming_and_delete_route_completeness(tmp_path: Path) -> None:
    """GÖDEL probe: DELETE routes are bounded and no custom streaming Request route is broken."""
    app = create_app(make_settings(tmp_path, projects=("demo-app",)))

    discovered_custom_streaming: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if "DELETE" in route.methods:
            assert route.max_body_size == MAX_JSON_BODY_BYTES, (
                f"DELETE {route.path} expected 64 KiB cap, got {route.max_body_size}"
            )
        sig = inspect.signature(route.endpoint)
        takes_request = any(
            param.annotation is Request or param.annotation == "Request"
            for param in sig.parameters.values()
        )
        if not takes_request or not (route.methods & {"POST", "PUT", "PATCH"}):
            continue
        src = inspect.getsource(route.endpoint)
        if "read_bounded_upload_bytes" in src or "_read_bounded_body" in src:
            for method in route.methods & {"POST", "PUT", "PATCH"}:
                discovered_custom_streaming.add((method, route.path))
        else:
            assert route.max_body_size == MAX_JSON_BODY_BYTES, (
                f"Request-taking route {route.methods} {route.path} should keep 64 KiB cap"
            )

    assert discovered_custom_streaming == CUSTOM_STREAMING_BODY_ROUTES

    # Chunked oversized upload (> MAX_UPLOAD_BYTES, no Content-Length) aborts early with 400.
    chunk_size = 512 * 1024
    num_chunks = (MAX_UPLOAD_BYTES // chunk_size) + 4
    upload_chunks = [_VALID_PNG_HEADER + (b"\x00" * (chunk_size - len(_VALID_PNG_HEADER)))] + [
        b"\x00" * chunk_size
    ] * (num_chunks - 1)
    status_code, _headers, _body, receive_calls = asyncio.run(
        _asgi_send_chunked(
            app,
            method="POST",
            path="/api/uber-agent/upload",
            chunks=upload_chunks,
            headers=[(b"content-type", b"image/png")],
        )
    )
    assert status_code == 400
    assert receive_calls == (MAX_UPLOAD_BYTES // chunk_size) + 1
