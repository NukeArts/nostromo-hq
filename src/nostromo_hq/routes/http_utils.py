"""Bounded JSON body parsing and safe HTTP header helpers for nostromo-hq routes."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.routing import APIRoute

from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES

MAX_JSON_BODY_BYTES = 64 * 1024  # 64 KiB cap for control/audit JSON payloads
MAX_LARGE_JSON_BODY_BYTES = 1024 * 1024  # 1 MiB cap for chat/design/dialogue JSON payloads
_MULTIPART_OVERHEAD_BYTES = 256 * 1024

# Routes that enforce their own bounded streaming readers (_read_bounded_body or
# read_bounded_upload_bytes) and must preserve custom 413/400 responses and headers.
CUSTOM_STREAMING_BODY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/auth/session"),
        ("POST", "/api/uber-agent/upload"),
        ("POST", "/api/projects/{project_name}/design/refs"),
    }
)


class BoundedAPIRoute(APIRoute):
    """APIRoute subclass enforcing a default request-body cap on all routes.

    FastAPI's app-level ``max_body_size`` cannot be disabled per route via
    ``max_body_size=None`` because ``AppBodyLimitMiddleware`` wraps the entire
    app before routing and replaces custom 413/400 responses. Applying the
    default cap at route registration time bounds every route by default while
    preserving custom streaming handlers on auth and image-upload routes.
    """

    def __init__(
        self,
        path: str,
        endpoint: Callable[..., Any],
        **kwargs: Any,
    ) -> None:
        methods = {str(method).upper() for method in (kwargs.get("methods") or ())}
        is_custom_streaming = bool(methods) and all(
            (method, path) in CUSTOM_STREAMING_BODY_ROUTES for method in methods
        )
        if kwargs.get("max_body_size") is None and not is_custom_streaming:
            kwargs["max_body_size"] = MAX_JSON_BODY_BYTES
        super().__init__(path, endpoint, **kwargs)


_UNSAFE_FILENAME_RE = re.compile(r'[\x00-\x1f\x7f"\\/]+')


async def read_bounded_upload_bytes(
    request: Request,
    *,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
) -> tuple[bytes, str, str | None]:
    """Stream an uploaded image body with size limits; return (bytes, content_type, filename)."""
    content_type = request.headers.get("content-type", "")
    is_multipart = content_type.lower().startswith("multipart/form-data")
    max_raw_bytes = max_upload_bytes + (_MULTIPART_OVERHEAD_BYTES if is_multipart else 0)
    limit_mib = max_upload_bytes // (1024 * 1024)
    too_large_detail = f"Uploaded image exceeds maximum size of {limit_mib} MiB."

    content_length_raw = request.headers.get("content-length")
    if content_length_raw:
        try:
            if int(content_length_raw) > max_raw_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=too_large_detail,
                )
        except ValueError:
            pass

    chunks = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        chunks.extend(chunk)
        if len(chunks) > max_raw_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=too_large_detail,
            )

    filename_header = request.headers.get("x-upload-filename")
    return bytes(chunks), content_type, filename_header


def sanitize_download_filename(filename: str) -> str:
    """Return a Content-Disposition safe filename without CR/LF, quotes, or path separators."""
    cleaned = _UNSAFE_FILENAME_RE.sub("_", str(filename or "")).strip(" ._")
    return cleaned or "download"


async def read_bounded_json_object(
    request: Request,
    *,
    max_bytes: int = MAX_JSON_BODY_BYTES,
    invalid_object_detail: str = "Request payload must be a JSON object.",
    allow_invalid_json: bool = False,
) -> dict[str, Any]:
    """Read an optional JSON object body via bounded streaming (413 if oversized)."""
    content_length_raw = request.headers.get("content-length")
    if content_length_raw:
        try:
            if int(content_length_raw) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Request payload exceeds maximum size of {max_bytes // 1024} KiB.",
                )
        except ValueError:
            pass

    chunks = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        chunks.extend(chunk)
        if len(chunks) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Request payload exceeds maximum size of {max_bytes // 1024} KiB.",
            )

    raw = bytes(chunks)
    if not raw or not raw.strip():
        return {}

    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" and not content_type.endswith("+json"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Content-Type must be application/json.",
        )

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        if allow_invalid_json:
            return {}
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid JSON payload: {exc}",
        ) from exc

    if not isinstance(parsed, dict):
        if allow_invalid_json:
            return {}
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=invalid_object_detail,
        )
    return parsed
