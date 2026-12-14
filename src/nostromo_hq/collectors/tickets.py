"""Collector 6: Local nostromo-tickets overview & Boss-Author dialogue proxy."""

from __future__ import annotations

import gzip
import io
import json
import logging
import threading
import time
import zlib
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from pydantic import ValidationError

from nostromo_hq.collectors.ticket_estimator import (
    attach_estimate_to_ticket,
    attach_estimates_to_tickets,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    TicketContextEntry,
    TicketDetailProxy,
    TicketDialogueMessageCreate,
    TicketsOverviewPayload,
    TicketStatusUpdate,
    TicketSummary,
)

logger = logging.getLogger(__name__)

_CANONICAL_STATUSES = ("open", "in_progress", "in_review", "blocked", "done")
MAX_TICKETS_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB upstream JSON safety cap
MAX_TICKETS_ERROR_BYTES = 64 * 1024  # 64 KiB error body cap
_OVERVIEW_CACHE_TTL_SEC = 2.5

_OVERVIEW_CACHE_LOCK = threading.Lock()
_OVERVIEW_CACHE: dict[tuple[str, str, int], tuple[float, TicketsOverviewPayload]] = {}
_OVERVIEW_INFLIGHT: dict[tuple[str, str, int], threading.Event] = {}


def clear_tickets_overview_cache() -> None:
    """Clear all cached ticket overview snapshots (used for test isolation)."""
    with _OVERVIEW_CACHE_LOCK:
        _OVERVIEW_CACHE.clear()


def invalidate_tickets_overview_cache(base_url: str | None = None) -> None:
    """Invalidate cached ticket overview entries after a local ticket mutation."""
    normalized = base_url.rstrip("/") if base_url else None
    with _OVERVIEW_CACHE_LOCK:
        if normalized is None:
            _OVERVIEW_CACHE.clear()
            return
        for key in [k for k in _OVERVIEW_CACHE if k[0] == normalized]:
            _OVERVIEW_CACHE.pop(key, None)


class TicketsServiceError(RuntimeError):
    """Raised when a ticket detail or dialogue request fails against nostromo-tickets."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _extract_error_detail(raw_body: bytes, fallback: str) -> str:
    """Extract FastAPI `detail` string from an error response body when possible."""
    try:
        parsed = json.loads(raw_body.decode("utf-8", errors="replace"))
        if isinstance(parsed, dict):
            detail = parsed.get("detail")
            if isinstance(detail, str) and detail.strip():
                return detail
            if isinstance(detail, list) and detail:
                parts = []
                for item in detail[:3]:
                    if isinstance(item, dict):
                        loc = ".".join(str(x) for x in (item.get("loc") or []) if x != "body")
                        msg = str(item.get("msg") or "").strip()
                        parts.append(f"{loc}: {msg}" if loc and msg else msg or str(item))
                    else:
                        parts.append(str(item))
                joined = "; ".join(p for p in parts if p)
                if joined:
                    return f"{fallback} ({joined})"
    except json.JSONDecodeError:
        pass
    return fallback


def _request_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    timeout: float = 4.5,
) -> Any:
    """Execute a local JSON HTTP request using Python stdlib urllib."""
    headers = {"Accept": "application/json", "Accept-Encoding": "gzip"}
    data_bytes: bytes | None = None
    if body is not None:
        data_bytes = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            try:
                raw = resp.read(MAX_TICKETS_RESPONSE_BYTES + 1)
            except TypeError:
                raw = resp.read()
            if len(raw) > MAX_TICKETS_RESPONSE_BYTES:
                limit_mib = MAX_TICKETS_RESPONSE_BYTES // (1024 * 1024)
                raise TicketsServiceError(
                    502,
                    f"Tickets service response exceeded {limit_mib} MiB limit.",
                )
            resp_headers = getattr(resp, "headers", None)
            content_encoding = (
                str(resp_headers.get("Content-Encoding", "")).strip().lower()
                if resp_headers is not None and hasattr(resp_headers, "get")
                else ""
            )
            if content_encoding == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz_stream:
                        raw = gz_stream.read(MAX_TICKETS_RESPONSE_BYTES + 1)
                except (OSError, EOFError, zlib.error) as exc:
                    raise TicketsServiceError(
                        502,
                        f"Invalid gzip response from tickets service at {url}: {exc}",
                    ) from exc
                if len(raw) > MAX_TICKETS_RESPONSE_BYTES:
                    limit_mib = MAX_TICKETS_RESPONSE_BYTES // (1024 * 1024)
                    raise TicketsServiceError(
                        502,
                        f"Tickets service response exceeded {limit_mib} MiB limit.",
                    )
            return json.loads(raw.decode("utf-8"))
    except HTTPError as exc:
        try:
            err_body = exc.read(MAX_TICKETS_ERROR_BYTES)
        except TypeError:
            err_body = exc.read()
        detail = _extract_error_detail(err_body, f"Tickets service returned HTTP {exc.code}")
        raise TicketsServiceError(exc.code, detail) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise TicketsServiceError(
            503,
            f"Tickets service unreachable at {url}: {exc}",
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise TicketsServiceError(
            502,
            f"Invalid JSON returned by tickets service at {url}: {exc}",
        ) from exc


def _clone_overview(payload: TicketsOverviewPayload) -> TicketsOverviewPayload:
    return payload.model_copy(
        update={
            "by_status": dict(payload.by_status),
            "projects": list(payload.projects),
            "tickets": list(payload.tickets),
        }
    )


def collect_tickets_overview(
    settings: DashboardSettings,
    *,
    bypass_cache: bool = False,
) -> TicketsOverviewPayload:
    """Collect the live ticket overview from nostromo-tickets with short-TTL coalescing."""
    base_url = settings.tickets_api_url.rstrip("/")
    cache_key = (base_url, str(settings.telemetry_file), id(_request_json))

    inflight_event: threading.Event | None = None
    is_leader = False
    if not bypass_cache:
        while True:
            now = time.monotonic()
            with _OVERVIEW_CACHE_LOCK:
                cached = _OVERVIEW_CACHE.get(cache_key)
                if cached is not None and (now - cached[0]) < _OVERVIEW_CACHE_TTL_SEC:
                    return _clone_overview(cached[1])
                existing_ev = _OVERVIEW_INFLIGHT.get(cache_key)
                if existing_ev is None:
                    inflight_event = threading.Event()
                    _OVERVIEW_INFLIGHT[cache_key] = inflight_event
                    is_leader = True
                    break
            existing_ev.wait(timeout=max(0.5, float(settings.subprocess_timeout)))
            now_after = time.monotonic()
            with _OVERVIEW_CACHE_LOCK:
                cached = _OVERVIEW_CACHE.get(cache_key)
                if cached is not None and (now_after - cached[0]) < _OVERVIEW_CACHE_TTL_SEC:
                    return _clone_overview(cached[1])
            break

    url = f"{base_url}/api/tickets"
    try:
        try:
            data = _request_json(url, timeout=settings.subprocess_timeout)
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object from /api/tickets")
            raw_tickets = data.get("tickets")
            if not isinstance(raw_tickets, list):
                raise ValueError("Expected 'tickets' list in /api/tickets payload")
            tickets = [TicketSummary.model_validate(item) for item in raw_tickets]
            projects = [str(p) for p in data.get("projects") or [] if p]
        except (TicketsServiceError, ValidationError, ValueError) as exc:
            message = exc.detail if isinstance(exc, TicketsServiceError) else str(exc)
            logger.warning("Tickets overview unavailable: %s", message)
            return TicketsOverviewPayload(
                status="unavailable",
                error=message,
                source=base_url,
                by_status={status: 0 for status in _CANONICAL_STATUSES},
            )

        by_status: dict[str, int] = {status: 0 for status in _CANONICAL_STATUSES}
        for ticket in tickets:
            by_status[ticket.status] = by_status.get(ticket.status, 0) + 1

        attach_estimates_to_tickets(tickets, settings)

        payload = TicketsOverviewPayload(
            status="ok",
            error=None,
            source=base_url,
            total=len(tickets),
            by_status=by_status,
            projects=sorted(set(projects)),
            tickets=tickets,
        )
        with _OVERVIEW_CACHE_LOCK:
            _OVERVIEW_CACHE[cache_key] = (time.monotonic(), payload)
        return _clone_overview(payload)
    finally:
        if is_leader and inflight_event is not None:
            with _OVERVIEW_CACHE_LOCK:
                if _OVERVIEW_INFLIGHT.get(cache_key) is inflight_event:
                    _OVERVIEW_INFLIGHT.pop(cache_key, None)
            inflight_event.set()


def list_project_tickets(settings: DashboardSettings, project: str) -> list[TicketSummary]:
    """Fetch every visible ticket for deduplication, including tickets beyond the overview page."""
    url = f"{settings.tickets_api_url.rstrip('/')}/api/tickets?project={quote(project, safe='')}"
    tickets: list[TicketSummary] = []
    while True:
        page = _request_json(
            f"{url}&limit=100&offset={len(tickets)}", timeout=settings.subprocess_timeout
        )
        try:
            batch = [TicketSummary.model_validate(ticket) for ticket in page["tickets"]]
            total = int(page["total"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TicketsServiceError(502, "Invalid project ticket list.") from exc
        tickets.extend(batch)
        if len(tickets) >= total:
            return tickets
        if not batch:
            raise TicketsServiceError(502, "Incomplete project ticket list.")


def fetch_ticket_detail(settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
    """Fetch a single ticket with its chronological context & Boss-Author dialogue."""
    base_url = settings.tickets_api_url.rstrip("/")
    safe_id = _validate_ticket_id(ticket_id)
    url = f"{base_url}/api/tickets/{safe_id}"
    data = _request_json(url, timeout=settings.subprocess_timeout)
    try:
        detail = TicketDetailProxy.model_validate(data)
    except ValidationError as exc:
        raise TicketsServiceError(502, f"Invalid ticket detail payload: {exc}") from exc
    return attach_estimate_to_ticket(detail, settings)


def post_ticket_dialogue(
    settings: DashboardSettings,
    ticket_id: str,
    payload: TicketDialogueMessageCreate,
) -> TicketContextEntry:
    """Post a Boss or Author reasoning message to a ticket's context timeline."""
    base_url = settings.tickets_api_url.rstrip("/")
    safe_id = _validate_ticket_id(ticket_id)
    url = f"{base_url}/api/tickets/{safe_id}/context"
    data = _request_json(
        url,
        method="POST",
        body={
            "role": payload.role,
            "kind": "comment",
            "content": payload.content,
        },
        timeout=settings.subprocess_timeout,
    )
    try:
        entry = TicketContextEntry.model_validate(data)
    except ValidationError as exc:
        raise TicketsServiceError(502, f"Invalid context entry payload: {exc}") from exc
    invalidate_tickets_overview_cache(base_url)
    return entry


def _validate_ticket_id(ticket_id: str) -> str:
    """Trim, validate, and URL-encode a ticket identifier for upstream proxy calls."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in ticket_id):
        raise TicketsServiceError(422, "Ticket ID contains invalid path or control characters")
    trimmed = ticket_id.strip()
    if not trimmed:
        raise TicketsServiceError(422, "Ticket ID must not be empty")
    if trimmed in {".", ".."} or "/" in trimmed or "\\" in trimmed or ".." in trimmed:
        raise TicketsServiceError(422, "Ticket ID contains invalid path or control characters")
    return quote(trimmed, safe="")


def update_ticket_status(
    settings: DashboardSettings,
    ticket_id: str,
    payload: TicketStatusUpdate,
) -> TicketDetailProxy:
    """Proxy a ticket status update (e.g. reopen to open) to nostromo-tickets."""
    base_url = settings.tickets_api_url.rstrip("/")
    safe_id = _validate_ticket_id(ticket_id)
    url = f"{base_url}/api/tickets/{safe_id}"
    try:
        data = _request_json(
            url,
            method="PATCH",
            body={"status": payload.status},
            timeout=settings.subprocess_timeout,
        )
    except TicketsServiceError as exc:
        if exc.status_code in (400, 404, 422):
            raise
        logger.warning(
            "Upstream status update failed for ticket %s (%s): %s",
            safe_id,
            exc.status_code,
            exc.detail,
        )
        raise TicketsServiceError(502, exc.detail) from exc

    try:
        detail = TicketDetailProxy.model_validate(data)
    except ValidationError as exc:
        logger.warning("Invalid ticket detail payload returned for %s: %s", safe_id, exc)
        raise TicketsServiceError(502, f"Invalid ticket detail payload: {exc}") from exc
    invalidate_tickets_overview_cache(base_url)
    return attach_estimate_to_ticket(detail, settings)


def _mutate_ticket_priority(
    settings: DashboardSettings,
    ticket_id: str,
    action: str,
) -> TicketDetailProxy:
    """Proxy a ticket bump or unbump request to nostromo-tickets."""
    base_url = settings.tickets_api_url.rstrip("/")
    safe_id = _validate_ticket_id(ticket_id)
    url = f"{base_url}/api/tickets/{safe_id}/{action}"
    try:
        data = _request_json(
            url,
            method="POST",
            timeout=settings.subprocess_timeout,
        )
    except TicketsServiceError as exc:
        if exc.status_code in (400, 404, 422):
            raise
        logger.warning(
            "Upstream %s failed for ticket %s (%s): %s",
            action,
            safe_id,
            exc.status_code,
            exc.detail,
        )
        raise TicketsServiceError(502, exc.detail) from exc

    try:
        detail = TicketDetailProxy.model_validate(data)
    except ValidationError as exc:
        logger.warning("Invalid ticket detail payload returned for %s: %s", safe_id, exc)
        raise TicketsServiceError(502, f"Invalid ticket detail payload: {exc}") from exc
    invalidate_tickets_overview_cache(base_url)
    return attach_estimate_to_ticket(detail, settings)


def bump_ticket(settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
    """Bump a ticket to #1 priority in nostromo-tickets."""
    return _mutate_ticket_priority(settings, ticket_id, "bump")


def unbump_ticket(settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
    """Clear a ticket's bumped priority in nostromo-tickets."""
    return _mutate_ticket_priority(settings, ticket_id, "unbump")


def set_ticket_overnight(settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
    """Move a ticket into the Autopilot Overnight Pool in nostromo-tickets."""
    return _mutate_ticket_priority(settings, ticket_id, "overnight")


def remove_ticket_overnight(settings: DashboardSettings, ticket_id: str) -> TicketDetailProxy:
    """Remove a ticket from the Autopilot Overnight Pool in nostromo-tickets."""
    return _mutate_ticket_priority(settings, ticket_id, "overnight/remove")


def create_ticket(
    settings: DashboardSettings,
    *,
    project: str,
    title: str,
    description: str = "",
    ticket_type: str = "task",
    overnight: bool = False,
) -> TicketSummary:
    """Create a new ticket in nostromo-tickets via POST /api/tickets."""
    base_url = settings.tickets_api_url.rstrip("/")
    url = f"{base_url}/api/tickets"
    clean_project = project.strip()
    clean_title = title.strip()
    if not clean_project or not clean_title:
        raise TicketsServiceError(422, "Ticket project and title must not be empty.")
    data = _request_json(
        url,
        method="POST",
        body={
            "project": clean_project,
            "type": ticket_type,
            "title": clean_title,
            "description": description.strip(),
            **({"overnight": True} if overnight else {}),
        },
        timeout=settings.subprocess_timeout,
    )
    try:
        summary = TicketSummary.model_validate(data)
    except ValidationError as exc:
        logger.warning("Invalid ticket creation payload returned for %s: %s", clean_project, exc)
        raise TicketsServiceError(502, f"Invalid ticket creation payload: {exc}") from exc
    invalidate_tickets_overview_cache(base_url)
    return attach_estimate_to_ticket(summary, settings)
