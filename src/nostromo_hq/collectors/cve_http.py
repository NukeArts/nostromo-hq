"""Bounded HTTPS client, citation sanitizer, and disk cache for CVE Researcher."""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

from nostromo_hq.collectors._file_io import atomic_write_bytes
from nostromo_hq.models.cve_researcher import CveSourceCitation

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap per HTTP response
MAX_RUN_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap per research run
MAX_CACHE_BYTES = 50 * 1024 * 1024  # 50 MiB hard disk cache cap
MAX_REPORT_BYTES = 256 * 1024  # 256 KiB hard persisted report JSON cap
HTTP_TIMEOUT_SECONDS = 15.0  # <= 15s connect/read HTTP timeout
DEFAULT_CACHE_TTL_SECONDS = 6 * 3600  # 6h vulnerability detail cache TTL

_STREAM_CHUNK_BYTES = 32 * 1024
_USER_AGENT = "nostromo-hq-cve-researcher/1.0 (+local-security-audit)"
_DISALLOWED_CT_PREFIXES = (
    "image/",
    "audio/",
    "video/",
    "font/",
    "multipart/",
)
_DISALLOWED_CT_EXACT = frozenset(
    {
        "application/octet-stream",
        "application/zip",
        "application/gzip",
        "application/x-gzip",
        "application/x-tar",
        "application/x-xz",
        "application/x-bzip2",
        "application/x-7z-compressed",
        "application/pdf",
        "application/vnd.ms-excel",
        "application/java-archive",
    }
)
_CTRL_OR_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")


class CveHttpError(RuntimeError):
    """Base error for bounded CVE HTTP operations."""


class OversizedResponseError(CveHttpError):
    """Raised when a single HTTP response exceeds the per-response byte cap."""


class DownloadBudgetError(CveHttpError):
    """Raised when cumulative bytes in a research run exceed the run download budget."""


class DisallowedContentTypeError(CveHttpError):
    """Raised when an upstream response serves binary/archive media instead of JSON/text."""


@dataclass
class RunDownloadBudget:
    """Tracks cumulative bytes downloaded across one CVE research run."""

    max_run_bytes: int = MAX_RUN_DOWNLOAD_BYTES
    max_response_bytes: int = MAX_RESPONSE_BYTES
    bytes_downloaded: int = 0

    @property
    def remaining_bytes(self) -> int:
        return max(0, self.max_run_bytes - self.bytes_downloaded)

    def consume(self, count: int) -> None:
        if count < 0:
            return
        if self.bytes_downloaded + count > self.max_run_bytes:
            raise DownloadBudgetError(
                f"Run download budget exceeded ({self.max_run_bytes} bytes max)."
            )
        self.bytes_downloaded += count


def sanitize_https_url(raw_url: str | None) -> tuple[str, str] | None:
    """Validate and normalize a strict https:// URL, returning (url, domain) or None."""
    if not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > 1024 or _CTRL_OR_SPACE_RE.search(cleaned):
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() != "https":
        return None
    if not parsed.netloc or "@" in parsed.netloc:
        return None
    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host:
        return None
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        return None
    return cleaned, host


def sanitize_https_url_no_query(raw_url: str | None) -> tuple[str, str] | None:
    """Validate https:// URL and strip query/fragment so logs never expose query secrets."""
    sanitized = sanitize_https_url(raw_url)
    if sanitized is None:
        return None
    url, host = sanitized
    parsed = urlparse(url)
    port_suffix = f":{parsed.port}" if parsed.port is not None else ""
    clean_path = parsed.path or "/"
    return f"https://{host}{port_suffix}{clean_path}", host


def classify_citation(
    raw_url: str | None,
    *,
    ref_type: str = "",
    label_hint: str | None = None,
    fetched_at: str = "",
) -> CveSourceCitation | None:
    """Build a sanitized CveSourceCitation from a raw URL, or None if invalid/non-HTTPS."""
    sanitized = sanitize_https_url(raw_url)
    if sanitized is None:
        return None
    url, domain = sanitized
    low_url = url.lower()
    ref_upper = ref_type.strip().upper()

    kind = "web"
    source_type = "Web Reference"
    label = label_hint or domain

    if domain == "osv.dev" or domain.endswith(".osv.dev"):
        kind = "osv"
        source_type = "OSV.dev"
        label = label_hint or "OSV.dev"
    elif domain == "github.com" and "/advisories/" in low_url:
        kind = "ghsa"
        source_type = "GHSA"
        label = label_hint or "GHSA"
    elif domain == "nvd.nist.gov":
        kind = "nvd"
        source_type = "NVD"
        label = label_hint or "NVD"
    elif domain in {"www.cve.org", "cve.org", "cve.mitre.org"}:
        kind = "nvd"
        source_type = "CVE.org"
        label = label_hint or "CVE.org"
    elif domain in {
        "www.cisa.gov",
        "cisa.gov",
        "security.snyk.io",
        "thehackernews.com",
        "www.bleepingcomputer.com",
        "bleepingcomputer.com",
        "socket.dev",
    }:
        kind = "news"
        source_type = "Security News"
        label = label_hint or "Security News"
    elif ref_upper in {"ADVISORY", "FIX"} or domain == "github.com":
        kind = "advisory"
        source_type = "Vendor Advisory"
        label = label_hint or ("GitHub Advisory" if domain == "github.com" else "Vendor Advisory")
    elif ref_upper == "ARTICLE":
        kind = "news"
        source_type = "Security News"
        label = label_hint or "Security News"

    return CveSourceCitation(
        label=label,
        url=url,
        kind=kind,
        domain=domain,
        source_type=source_type,
        fetched_at=fetched_at,
    )


def _validate_content_type(content_type_header: str | None) -> None:
    if not content_type_header:
        return
    media_type = content_type_header.split(";", 1)[0].strip().lower()
    if not media_type:
        return
    if media_type in _DISALLOWED_CT_EXACT or media_type.startswith(_DISALLOWED_CT_PREFIXES):
        raise DisallowedContentTypeError(
            f"Rejected binary/archive content-type '{media_type}' from advisory endpoint."
        )
    if not (
        media_type == "application/json"
        or media_type.endswith("+json")
        or media_type.startswith("text/")
    ):
        raise DisallowedContentTypeError(
            f"Rejected unsupported content-type '{media_type}' (JSON/text advisory APIs only)."
        )


def _is_disallowed_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for loopback, private, link-local, multicast, reserved, or unspecified IPs."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_public_https_url(
    raw_url: str | None,
    *,
    resolve_dns: bool = True,
) -> tuple[str, str]:
    """Validate that raw_url is strict https:// targeting a public IP/host, or raise URLError."""
    sanitized = sanitize_https_url(raw_url)
    if sanitized is None:
        raise URLError(f"Refusing unsafe non-HTTPS redirect target: {raw_url!r}")
    url, host = sanitized
    bare_host = host.rstrip(".")
    if bare_host == "localhost" or bare_host.endswith((".localhost", ".local", ".internal")):
        raise URLError(f"Refusing redirect to local/internal host: {host!r}")

    ip_candidate = bare_host.strip("[]")
    try:
        ip_obj = ipaddress.ip_address(ip_candidate)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_disallowed_ip(ip_obj):
            raise URLError(f"Refusing redirect to non-public IP address: {host!r}")
        return url, host

    if resolve_dns:
        parsed = urlparse(url)
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(bare_host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise URLError(f"DNS resolution failed for redirect host {bare_host!r}: {exc}") from exc
        if not infos:
            raise URLError(f"No DNS records for redirect host {bare_host!r}")
        for _family, _socktype, _proto, _canonname, sockaddr in infos:
            ip_str = str(sockaddr[0]).split("%", 1)[0]
            resolved_ip = ipaddress.ip_address(ip_str)
            if _is_disallowed_ip(resolved_ip):
                raise URLError(
                    f"Refusing redirect host {bare_host!r} resolving to non-public IP {ip_str}"
                )
    return url, host


class SafeHttpsRedirectHandler(HTTPRedirectHandler):
    """HTTPRedirectHandler that blocks 3xx redirects to non-HTTPS or non-public targets."""

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        resolved_url = urljoin(req.full_url, newurl)
        validate_public_https_url(resolved_url)
        return super().redirect_request(req, fp, code, msg, headers, resolved_url)


def build_safe_https_opener() -> OpenerDirector:
    """Build a urllib OpenerDirector enforcing SafeHttpsRedirectHandler."""
    return build_opener(SafeHttpsRedirectHandler())


_SAFE_HTTPS_OPENER = build_safe_https_opener()


def safe_https_urlopen(req: Request, *, timeout: float = HTTP_TIMEOUT_SECONDS) -> Any:
    """Open an HTTPS request using the redirect-validating default opener."""
    return _SAFE_HTTPS_OPENER.open(req, timeout=timeout)


HttpOpener = Callable[..., Any]


def bounded_http_json_detailed(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    budget: RunDownloadBudget | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
    opener: HttpOpener | None = None,
) -> tuple[Any, int | None, int, int]:
    """Perform bounded HTTPS JSON request, returning (data, status, bytes_read, duration_ms)."""
    if sanitize_https_url(url) is None:
        raise CveHttpError(f"Refusing non-HTTPS advisory URL: {url!r}")

    active_budget = budget if budget is not None else RunDownloadBudget()
    clamped_timeout = min(max(float(timeout), 0.5), HTTP_TIMEOUT_SECONDS)

    headers = {
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }
    data_bytes: bytes | None = None
    if body is not None:
        data_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = Request(url, data=data_bytes, headers=headers, method=method)
    open_fn = opener or safe_https_urlopen
    started = time.monotonic()

    try:
        with open_fn(req, timeout=clamped_timeout) as resp:
            status_raw = getattr(resp, "status", None)
            if status_raw is None and hasattr(resp, "getcode"):
                status_raw = resp.getcode()
            status_code = int(status_raw) if isinstance(status_raw, int) else 200

            resp_headers = getattr(resp, "headers", None)
            content_type = resp_headers.get("Content-Type") if resp_headers is not None else None
            _validate_content_type(content_type)

            raw_cl = resp_headers.get("Content-Length") if resp_headers is not None else None
            if raw_cl is not None:
                try:
                    declared_len = int(str(raw_cl).strip())
                except ValueError:
                    declared_len = -1
                if declared_len > active_budget.max_response_bytes:
                    raise OversizedResponseError(
                        f"Response Content-Length ({declared_len} B) exceeds "
                        f"{active_budget.max_response_bytes} B per-response cap."
                    )
                if declared_len > active_budget.remaining_bytes:
                    raise DownloadBudgetError(
                        f"Response Content-Length ({declared_len} B) exceeds remaining "
                        f"run budget ({active_budget.remaining_bytes} B)."
                    )

            buf = bytearray()
            while True:
                chunk = resp.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8")
                if len(buf) + len(chunk) > active_budget.max_response_bytes:
                    raise OversizedResponseError(
                        f"Streamed response exceeded {active_budget.max_response_bytes} B cap."
                    )
                active_budget.consume(len(chunk))
                buf.extend(chunk)

            duration_ms = max(0, int(round((time.monotonic() - started) * 1000)))
            parsed = json.loads(buf.decode("utf-8")) if buf else {}
            return parsed, status_code, len(buf), duration_ms
    except (OversizedResponseError, DownloadBudgetError, DisallowedContentTypeError):
        raise
    except HTTPError as exc:
        raise CveHttpError(f"Advisory API returned HTTP {exc.code} for {url}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise CveHttpError(f"Advisory API network error for {url}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CveHttpError(f"Invalid JSON from advisory API {url}: {exc}") from exc


def bounded_http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    budget: RunDownloadBudget | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
    opener: HttpOpener | None = None,
) -> Any:
    """Perform a strict HTTPS JSON request enforcing streamed response & run byte caps."""
    parsed, _status, _bytes_read, _ms = bounded_http_json_detailed(
        url,
        method=method,
        body=body,
        budget=budget,
        timeout=timeout,
        opener=opener,
    )
    return parsed


class DiskCveCache:
    """Bounded, symlink-safe on-disk JSON cache for OSV vulnerability details."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_bytes: int = MAX_CACHE_BYTES,
        ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self._dir = cache_dir.expanduser()
        self._max_bytes = max(1024, int(max_bytes))
        self._ttl_seconds = max(0, int(ttl_seconds))

    @property
    def cache_dir(self) -> Path:
        return self._dir

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def _entry_path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return self._dir / f"vuln-{digest}.json"

    def _iter_entries(self) -> list[tuple[Path, int, int]]:
        """Return [(path, size_bytes, mtime_ns)] for regular non-symlink JSON files."""
        if not self._dir.is_dir() or self._dir.is_symlink():
            return []
        entries: list[tuple[Path, int, int]] = []
        try:
            root = self._dir.resolve(strict=True)
            for child in self._dir.iterdir():
                if child.is_symlink() or not child.is_file():
                    continue
                if child.suffix != ".json":
                    continue
                resolved = child.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    continue
                st = resolved.stat()
                entries.append((resolved, st.st_size, st.st_mtime_ns))
        except OSError:
            return []
        return entries

    def total_bytes(self) -> int:
        """Compute current disk usage in bytes across all cached vulnerability JSON files."""
        return sum(size for _path, size, _mtime in self._iter_entries())

    def prune(self) -> int:
        """Evict oldest cached files until total disk usage is within max_bytes."""
        entries = self._iter_entries()
        total = sum(size for _p, size, _m in entries)
        if total <= self._max_bytes:
            return total
        # Oldest mtime first (LRU/oldest-file pruning)
        entries.sort(key=lambda item: (item[2], item[0].name))
        for path, size, _mtime in entries:
            if total <= self._max_bytes:
                break
            with contextlib.suppress(OSError):
                path.unlink()
                total = max(0, total - size)
        return total

    def get(self, key: str, *, now: float | None = None) -> dict[str, Any] | None:
        """Read a cached vulnerability detail dict if present and within TTL."""
        path = self._entry_path(key)
        try:
            if path.is_symlink() or not path.is_file():
                return None
            st = path.stat()
            if st.st_size > MAX_RESPONSE_BYTES:
                return None
            current = time.time() if now is None else now
            if self._ttl_seconds > 0 and (current - st.st_mtime) > self._ttl_seconds:
                return None
            parsed = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                # Touch mtime for LRU freshness
                with contextlib.suppress(OSError):
                    os.utime(path, None)
                return parsed
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        return None

    def put(self, key: str, value: dict[str, Any]) -> bool:
        """Atomically persist a vulnerability detail dict and enforce max_bytes cap."""
        try:
            encoded = json.dumps(value, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            return False
        if len(encoded) > min(self._max_bytes, MAX_RESPONSE_BYTES):
            return False
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            if self._dir.is_symlink():
                return False
            target = self._entry_path(key)
            atomic_write_bytes(target, encoded)
        except OSError as exc:
            logger.debug("Failed to write CVE cache entry %s: %s", key, exc)
            return False
        self.prune()
        return True
