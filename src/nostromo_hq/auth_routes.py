"""Authentication session routes and minimal server-rendered login form."""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse

from nostromo_hq.config import DashboardSettings
from nostromo_hq.security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    AuthRateLimiter,
    create_session,
    get_client_ip,
    is_https_request,
    normalize_auth_token,
    rate_limited_response,
    revoke_session,
    tokens_match,
)

logger = logging.getLogger(__name__)

_MAX_AUTH_BODY_BYTES = 8192
_MAX_CONTENT_LENGTH_DIGITS = 10


class _PayloadTooLargeError(Exception):
    """Raised when an auth request body exceeds ``_MAX_AUTH_BODY_BYTES``."""


def _content_length_exceeds_limit(request: Request, max_bytes: int) -> bool:
    """Return True if any Content-Length header value exceeds ``max_bytes``."""
    for header_value in request.headers.getlist("content-length"):
        for raw_part in header_value.split(","):
            part = raw_part.strip()
            if not part:
                continue
            if (
                part.isascii()
                and part.isdigit()
                and len(part.lstrip("0")) > _MAX_CONTENT_LENGTH_DIGITS
            ):
                return True
            try:
                declared = int(part)
            except ValueError:
                continue
            if declared > max_bytes:
                return True
    return False


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Stream at most ``max_bytes`` from ``request`` without unbounded buffering."""
    if _content_length_exceeds_limit(request, max_bytes):
        raise _PayloadTooLargeError

    buffer = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buffer) + len(chunk) > max_bytes:
            raise _PayloadTooLargeError
        buffer.extend(chunk)
    return bytes(buffer)


_LOGIN_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>nostromo-hq — Sign In</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; background: #0f1115; color: #e6edf3;
           display: grid; place-items: center; min-height: 100vh; margin: 0; padding: 1rem; }
    main { width: 100%; max-width: 360px; background: #161b22; border: 1px solid #30363d;
           border-radius: 10px; padding: 1.5rem; box-sizing: border-box; }
    h1 { font-size: 1.15rem; margin: 0 0 0.75rem; }
    p { font-size: 0.9rem; color: #8b949e; margin: 0 0 1rem; }
    label { display: block; font-size: 0.85rem; margin-bottom: 0.35rem; }
    input[type="password"] { width: 100%; box-sizing: border-box; padding: 0.55rem 0.7rem;
           border-radius: 6px; border: 1px solid #30363d; background: #0d1117; color: #e6edf3;
           margin-bottom: 1rem; font-size: 0.95rem; }
    button { width: 100%; padding: 0.6rem 0.9rem; border-radius: 6px; border: 0;
             background: #238636; color: #ffffff; font-weight: 600; cursor: pointer; }
  </style>
</head>
<body>
  <main>
    <h1>nostromo-hq</h1>
    <p>Enter the configured access token to start a browser session.</p>
    <form method="post" action="/api/auth/session">
      <label for="token">Access token</label>
      <input id="token" name="token" type="password"
             autocomplete="current-password" required autofocus>
      <button type="submit">Sign in</button>
    </form>
  </main>
</body>
</html>
"""


def _extract_submitted_token(raw_body: bytes, content_type: str) -> tuple[str | None, bool]:
    """Parse a submitted token from JSON or form-encoded payload.

    Returns ``(token, is_form_submission)`` without ever raising on malformed input.
    """
    media_type = content_type.split(";", 1)[0].strip().lower()
    is_form = media_type == "application/x-www-form-urlencoded"
    if not raw_body:
        return (None, is_form)
    try:
        decoded = raw_body.decode("utf-8")
    except UnicodeDecodeError:
        return (None, is_form)

    if is_form:
        parsed = parse_qs(decoded, keep_blank_values=True)
        values = parsed.get("token")
        return (values[0] if values else None, True)

    try:
        payload = json.loads(decoded)
    except json.JSONDecodeError:
        return (None, False)
    if not isinstance(payload, dict):
        return (None, False)
    token = payload.get("token")
    return (token if isinstance(token, str) else None, False)


def register_auth_routes(app: FastAPI, *, settings: DashboardSettings) -> None:
    """Register browser session cookie endpoints and the minimal /login form."""

    @app.get("/login", include_in_schema=False)
    def get_login_form() -> HTMLResponse:
        # Use same-origin (not no-referrer) so Chromium sends the real Origin header
        # instead of Origin: null when submitting the HTML <form method="post">.
        return HTMLResponse(
            content=_LOGIN_PAGE_HTML,
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "same-origin",
            },
        )

    # Enforce the 8 KiB body ceiling via _read_bounded_body() rather than
    # FastAPI's max_body_size route middleware, which replaces 413/400 responses
    # with Starlette's bare PlainTextResponse without Cache-Control: no-store.
    @app.post(
        "/api/auth/session",
        status_code=status.HTTP_204_NO_CONTENT,
        max_body_size=None,
    )
    async def create_auth_session(request: Request) -> Response:
        expected = normalize_auth_token(settings.auth_token)
        if expected is None:
            return Response(
                status_code=status.HTTP_400_BAD_REQUEST,
                content="Authentication is not configured.",
                headers={"Cache-Control": "no-store"},
            )

        limiter: AuthRateLimiter | None = getattr(app.state, "session_login_rate_limiter", None)
        if limiter is None:
            limiter = getattr(app.state, "auth_rate_limiter", None)
        client_ip = get_client_ip(request)
        if limiter is not None:
            retry_after = limiter.retry_after_seconds(client_ip)
            if retry_after is not None:
                logger.warning(
                    "Rate-limited authentication request from %s to %s "
                    "(status=%d, retry_after=%ds)",
                    client_ip,
                    request.url.path,
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    retry_after,
                )
                return rate_limited_response(retry_after)

        try:
            raw_body = await _read_bounded_body(request, _MAX_AUTH_BODY_BYTES)
        except _PayloadTooLargeError:
            return Response(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content="Authentication payload too large.",
                headers={"Cache-Control": "no-store"},
            )

        candidate, is_form = _extract_submitted_token(
            raw_body,
            request.headers.get("content-type", ""),
        )
        if limiter is not None:
            authorized, retry_after = limiter.check_attempt(
                client_ip,
                lambda: tokens_match(candidate, expected),
            )
            if retry_after is not None:
                logger.warning(
                    "Rate-limited authentication request from %s to %s "
                    "(status=%d, retry_after=%ds)",
                    client_ip,
                    request.url.path,
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    retry_after,
                )
                return rate_limited_response(retry_after)
        else:
            authorized = tokens_match(candidate, expected)

        if not authorized:
            logger.warning(
                "Authentication failed from %s to %s (status=%d)",
                client_ip,
                request.url.path,
                status.HTTP_401_UNAUTHORIZED,
            )
            return Response(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content="Invalid authentication token.",
                headers={
                    "WWW-Authenticate": "Bearer",
                    "Cache-Control": "no-store",
                },
            )

        response: Response
        if is_form:
            response = RedirectResponse(
                url="/",
                status_code=status.HTTP_303_SEE_OTHER,
                headers={"Cache-Control": "no-store"},
            )
        else:
            response = Response(
                status_code=status.HTTP_204_NO_CONTENT,
                headers={"Cache-Control": "no-store"},
            )

        session_id = create_session(expected)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_id,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="strict",
            secure=is_https_request(request),
            path="/",
        )
        return response

    @app.delete("/api/auth/session", status_code=status.HTTP_204_NO_CONTENT)
    def delete_auth_session(request: Request) -> Response:
        revoke_session(request.cookies.get(SESSION_COOKIE_NAME))
        response = Response(
            status_code=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="strict",
            secure=is_https_request(request),
        )
        return response
