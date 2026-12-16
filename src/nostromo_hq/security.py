"""HTTP Host-header DNS-rebinding, same-origin CSRF, and token-auth guards for nostromo-hq."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import os
import re
import secrets
import socket
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from fastapi import Request, Response, status

MIN_AUTH_TOKEN_LEN: int = 24
DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES: int = 10
DEFAULT_AUTH_RATE_LIMIT_WINDOW_SECONDS: float = 60.0
DEFAULT_AUTH_RATE_LIMIT_MAX_TRACKED_IPS: int = 1024

UNSAFE_HTTP_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SAFE_FETCH_SITES: frozenset[str] = frozenset({"same-origin", "none"})
SESSION_COOKIE_NAME: str = "nostromo_hq_session"
SESSION_TTL_SECONDS: int = 7 * 24 * 60 * 60
_MAX_SESSIONS: int = 256
_SESSIONS_LOCK = threading.Lock()
# Maps SHA-256 hex digest of raw session ID -> (monotonic_expires_at, token_sha256_digest).
_SESSIONS: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
_AUTH_EXEMPT_READ_PATHS: frozenset[str] = frozenset({"/api/health", "/favicon.ico", "/login"})
_AUTH_EXEMPT_SESSION_PATHS: frozenset[str] = frozenset({"/api/auth/session"})
_SAFE_READ_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})
_SESSION_EXEMPT_METHODS: frozenset[str] = frozenset({"POST", "DELETE"})
_LOCAL_HOSTNAME: str = socket.gethostname().strip().lower().rstrip(".")
_TAILSCALE_CGNAT_NETWORK: ipaddress.IPv4Network = ipaddress.IPv4Network("100.64.0.0/10")
_FORBIDDEN_HOST_CHARS_RE = re.compile(r"[\x00-\x20\x7f@/?#\\]")
_FORBIDDEN_PLACEHOLDER_TOKENS: frozenset[str] = frozenset(
    {"__replace_me__", "changeme", "replace_me", "your-token-here"}
)


def _build_default_allowed_hostnames(local_hostname: str) -> frozenset[str]:
    """Build default allowed hostnames pinned to localhost and the local machine's mDNS name."""
    hosts: set[str] = {"localhost"}
    normalized = local_hostname.strip().lower().rstrip(".")
    if normalized and not normalized.startswith(".") and ".." not in normalized:
        hosts.add(normalized)
        if not normalized.endswith(".local"):
            hosts.add(f"{normalized}.local")
    return frozenset(hosts)


_DEFAULT_ALLOWED_HOSTNAMES: frozenset[str] = _build_default_allowed_hostnames(_LOCAL_HOSTNAME)


def _is_pytest_runtime() -> bool:
    """Return True only during active pytest test execution."""
    return bool((os.environ.get("PYTEST_CURRENT_TEST") or "").strip())


def parse_allowed_hosts(raw: str | None) -> tuple[str, ...]:
    """Parse comma-separated NOSTROMO_HQ_ALLOWED_HOSTS entries into normalized hostnames."""
    if not raw:
        return ()
    hosts: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip().lower().rstrip(".")
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        hosts.append(cleaned)
    return tuple(hosts)


def is_allowed_host(
    raw_host: str,
    extra_hosts: Iterable[str] = (),
) -> bool:
    """Return True if raw_host is localhost, pinned mDNS, LAN/Tailscale IP, or allowlisted."""
    host = (raw_host or "").strip().lower()
    if not host or _FORBIDDEN_HOST_CHARS_RE.search(host):
        return False

    try:
        parsed = urlsplit(f"http://{host}")
        _ = parsed.port
    except ValueError:
        return False

    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return False

    raw_hostname = parsed.hostname or ""
    if ".." in raw_hostname:
        return False

    hostname = raw_hostname.rstrip(".")
    if not hostname:
        return False

    extra_set = {item.strip().lower().rstrip(".") for item in extra_hosts if item and item.strip()}
    if (
        hostname in _DEFAULT_ALLOWED_HOSTNAMES
        or hostname in extra_set
        or (hostname == "testserver" and _is_pytest_runtime())
    ):
        return True

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return False

    target = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
    if target.is_unspecified or target.is_multicast:
        return False
    if isinstance(target, ipaddress.IPv4Address) and target in _TAILSCALE_CGNAT_NETWORK:
        return True
    return bool(target.is_loopback or target.is_private or target.is_link_local)


def _url_matches_request_host(source_url: str, raw_request_host: str) -> bool:
    """Return True if source_url's host and effective port match raw_request_host."""
    req_host = (raw_request_host or "").strip().lower()
    if not req_host or _FORBIDDEN_HOST_CHARS_RE.search(req_host):
        return False

    try:
        parsed_source = urlsplit(source_url)
        source_port = parsed_source.port
        parsed_req = urlsplit(f"http://{req_host}")
        req_port = parsed_req.port
    except ValueError:
        return False

    scheme = parsed_source.scheme.lower()
    if scheme not in {"http", "https"}:
        return False

    source_hostname = (parsed_source.hostname or "").lower().rstrip(".")
    req_hostname = (parsed_req.hostname or "").lower().rstrip(".")
    if not source_hostname or not req_hostname or source_hostname != req_hostname:
        return False

    default_port = 443 if scheme == "https" else 80
    effective_source_port = source_port if source_port is not None else default_port
    effective_req_port = req_port if req_port is not None else default_port
    return effective_source_port == effective_req_port


def is_same_origin_mutation(request: Request) -> bool:
    """Block cross-origin browser state-changing requests via Fetch Metadata, Origin, & Referer."""
    if request.method.upper() not in UNSAFE_HTTP_METHODS:
        return True

    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in _SAFE_FETCH_SITES:
        return False

    req_host = (request.headers.get("host") or "").strip()

    if "origin" in request.headers:
        origin = (request.headers.get("origin") or "").strip()
        if not origin or origin.lower() == "null":
            return False
        if not _url_matches_request_host(origin, req_host):
            return False

    referer = (request.headers.get("referer") or "").strip()
    return not referer or _url_matches_request_host(referer, req_host)


def normalize_auth_token(token: str | None) -> str | None:
    """Return a stripped non-empty auth token or None if unset/whitespace-only."""
    if not isinstance(token, str):
        return None
    cleaned = token.strip()
    return cleaned or None


def is_placeholder_token(token: str | None) -> bool:
    """Return True if token matches a known sample/placeholder credential."""
    normalized = normalize_auth_token(token)
    if normalized is None:
        return False
    return normalized.lower() in _FORBIDDEN_PLACEHOLDER_TOKENS


def tokens_match(candidate: str | None, expected_token: str | None) -> bool:
    """Compare a candidate token against expected_token in constant time (UTF-8 safe)."""
    expected = normalize_auth_token(expected_token)
    if expected is None or not isinstance(candidate, str) or not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _hash_session_id(raw_sid: str) -> str:
    """Return the SHA-256 hex digest of a raw session ID."""
    return hashlib.sha256(raw_sid.encode("utf-8")).hexdigest()


def _hash_token(token: str) -> bytes:
    """Return the SHA-256 digest of a normalized auth token for session binding."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def _prune_expired_sessions_locked(now: float) -> None:
    """Remove all expired entries from _SESSIONS. Caller must hold _SESSIONS_LOCK."""
    expired = [sid_hash for sid_hash, (expires_at, _) in _SESSIONS.items() if now >= expires_at]
    for sid_hash in expired:
        _SESSIONS.pop(sid_hash, None)


def create_session(expected_token: str) -> str:
    """Issue a fresh CSPRNG session ID bound to expected_token with a bounded TTL."""
    expected = normalize_auth_token(expected_token)
    if expected is None:
        raise ValueError("Cannot create session without a configured auth token.")
    raw_sid = secrets.token_urlsafe(32)
    sid_hash = _hash_session_id(raw_sid)
    token_hash = _hash_token(expected)
    now = time.monotonic()
    expires_at = now + SESSION_TTL_SECONDS
    with _SESSIONS_LOCK:
        _prune_expired_sessions_locked(now)
        while len(_SESSIONS) >= _MAX_SESSIONS:
            _SESSIONS.popitem(last=False)
        _SESSIONS[sid_hash] = (expires_at, token_hash)
    return raw_sid


def is_valid_session(raw_sid: str | None, expected_token: str) -> bool:
    """Return True if raw_sid is an active, unexpired session bound to expected_token."""
    expected = normalize_auth_token(expected_token)
    if expected is None or not isinstance(raw_sid, str) or not raw_sid:
        return False
    sid_hash = _hash_session_id(raw_sid)
    expected_token_hash = _hash_token(expected)
    now = time.monotonic()
    with _SESSIONS_LOCK:
        entry = _SESSIONS.get(sid_hash)
        if entry is None:
            return False
        expires_at, stored_token_hash = entry
        if now >= expires_at:
            _SESSIONS.pop(sid_hash, None)
            return False
    return hmac.compare_digest(stored_token_hash, expected_token_hash)


def revoke_session(raw_sid: str | None) -> None:
    """Revoke a single session server-side by its raw session ID."""
    if not isinstance(raw_sid, str) or not raw_sid:
        return
    sid_hash = _hash_session_id(raw_sid)
    with _SESSIONS_LOCK:
        _SESSIONS.pop(sid_hash, None)


def clear_sessions() -> None:
    """Clear all server-side sessions (primarily for deterministic test isolation)."""
    with _SESSIONS_LOCK:
        _SESSIONS.clear()


def _has_suspicious_path_encoding(request: Request) -> bool:
    """Detect path traversal, duplicate slashes, backslashes, or encoded separators."""
    path = request.url.path
    if "//" in path or "\\" in path:
        return True
    if any(seg in {".", ".."} for seg in path.split("/")):
        return True

    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes) and raw_path:
        raw_text = raw_path.decode("latin-1").lower()
        if (
            "//" in raw_text
            or "\\" in raw_text
            or "%2e" in raw_text
            or "%2f" in raw_text
            or "%5c" in raw_text
        ):
            return True
        if any(seg in {".", ".."} for seg in raw_text.split("/")):
            return True
    return False


def is_auth_exempt_request(request: Request) -> bool:
    """Return True if the request targets an explicitly public endpoint."""
    if _has_suspicious_path_encoding(request):
        return False
    path = request.url.path
    method = request.method.upper()
    if path in _AUTH_EXEMPT_READ_PATHS:
        return method in _SAFE_READ_METHODS
    if path.startswith("/static/") and len(path) > len("/static/"):
        return method in _SAFE_READ_METHODS
    if path in _AUTH_EXEMPT_SESSION_PATHS:
        return method in _SESSION_EXEMPT_METHODS
    return False


def is_authorized_request(request: Request, expected_token: str | None) -> bool:
    """Authorize requests via Bearer header or session cookie when expected_token is set."""
    expected = normalize_auth_token(expected_token)
    if expected is None:
        return True
    if is_auth_exempt_request(request):
        return True

    auth_headers = request.headers.getlist("authorization")
    if len(auth_headers) > 1:
        return False
    if len(auth_headers) == 1:
        parts = auth_headers[0].strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return tokens_match(parts[1].strip(), expected)
        return False

    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if not cookie:
        return False
    return is_valid_session(cookie, expected)


def is_https_request(request: Request) -> bool:
    """Return True if the ASGI request arrived over HTTPS.

    Relies solely on ``request.url.scheme`` (populated directly by TLS or by
    Uvicorn's trusted ``--proxy-headers`` / ``--forwarded-allow-ips`` handling)
    rather than trusting raw client-supplied ``X-Forwarded-Proto`` headers.
    """
    return request.url.scheme.lower() == "https"


def is_loopback_host(host: str) -> bool:
    """Return True if host is a loopback bind address (localhost, 127.0.0.0/8, or ::1)."""
    cleaned = (host or "").strip().lower()
    if not cleaned:
        return False
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned.rstrip(".") == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(ip.is_loopback)


def get_client_ip(request: Request) -> str:
    """Return the direct client IP from request.client without trusting X-Forwarded-For."""
    client = request.client
    host = (client.host if client is not None else "") or ""
    cleaned = host.strip()
    return cleaned or "unknown"


def rate_limited_response(retry_after: int) -> Response:
    """Build a 429 Too Many Requests response with Retry-After and Cache-Control: no-store."""
    return Response(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content="Too many failed authentication attempts. Try again later.",
        headers={
            "Retry-After": str(max(1, int(retry_after))),
            "Cache-Control": "no-store",
        },
    )


class AuthRateLimiter:
    """Bounded, thread-safe per-IP sliding-window tracker for failed authentication attempts."""

    def __init__(
        self,
        *,
        max_failures: int = DEFAULT_AUTH_RATE_LIMIT_MAX_FAILURES,
        window_seconds: float = DEFAULT_AUTH_RATE_LIMIT_WINDOW_SECONDS,
        max_tracked_ips: int = DEFAULT_AUTH_RATE_LIMIT_MAX_TRACKED_IPS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_failures < 1:
            raise ValueError("max_failures must be >= 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        if max_tracked_ips < 1:
            raise ValueError("max_tracked_ips must be >= 1")
        self._max_failures = max_failures
        self._window_seconds = float(window_seconds)
        self._max_tracked_ips = max_tracked_ips
        self._clock = clock
        self._lock = threading.RLock()
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()

    def _prune_bucket(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self._window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _evict_if_needed(self, now: float) -> None:
        cutoff = now - self._window_seconds
        expired_keys = [
            key for key, bucket in self._failures.items() if not bucket or bucket[-1] <= cutoff
        ]
        for key in expired_keys:
            del self._failures[key]
        while len(self._failures) >= self._max_tracked_ips:
            self._failures.popitem(last=False)

    def retry_after_seconds(self, client_ip: str) -> int | None:
        """Return positive integer Retry-After seconds if client_ip is rate-limited, else None."""
        key = client_ip.strip() or "unknown"
        with self._lock:
            bucket = self._failures.get(key)
            if bucket is None:
                return None
            now = self._clock()
            self._prune_bucket(bucket, now)
            if not bucket:
                del self._failures[key]
                return None
            if len(bucket) >= self._max_failures:
                remaining = self._window_seconds - (now - bucket[0])
                return max(1, math.ceil(remaining))
            return None

    def record_failure(self, client_ip: str) -> None:
        """Record a failed authentication attempt for client_ip within the sliding window."""
        key = client_ip.strip() or "unknown"
        with self._lock:
            now = self._clock()
            bucket = self._failures.get(key)
            if bucket is not None:
                self._prune_bucket(bucket, now)
                self._failures.move_to_end(key)
            else:
                if len(self._failures) >= self._max_tracked_ips:
                    self._evict_if_needed(now)
                bucket = deque()
                self._failures[key] = bucket
            bucket.append(now)

    def check_attempt(
        self,
        client_ip: str,
        verify: Callable[[], bool],
    ) -> tuple[bool, int | None]:
        """Atomically check rate limit, verify credentials, and record failure if invalid."""
        with self._lock:
            retry_after = self.retry_after_seconds(client_ip)
            if retry_after is not None:
                return (False, retry_after)
            if verify():
                return (True, None)
            self.record_failure(client_ip)
            return (False, None)

    def clear(self) -> None:
        """Remove all tracked failure windows."""
        with self._lock:
            self._failures.clear()

    @property
    def tracked_ip_count(self) -> int:
        """Return the number of currently tracked client IP buckets."""
        with self._lock:
            return len(self._failures)
