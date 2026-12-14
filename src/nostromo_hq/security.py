"""HTTP Host-header DNS-rebinding and same-origin CSRF guards for nostromo-hq."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from collections.abc import Iterable
from urllib.parse import urlsplit

from fastapi import Request

UNSAFE_HTTP_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SAFE_FETCH_SITES: frozenset[str] = frozenset({"same-origin", "none"})
_LOCAL_HOSTNAME: str = socket.gethostname().strip().lower().rstrip(".")
_TAILSCALE_CGNAT_NETWORK: ipaddress.IPv4Network = ipaddress.IPv4Network("100.64.0.0/10")
_FORBIDDEN_HOST_CHARS_RE = re.compile(r"[\x00-\x20\x7f@/?#\\]")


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
