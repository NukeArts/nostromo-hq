"""Deterministic backend, static contract, and Node DOM tests for TKT-0028 (Reopen Ticket)."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from nostromo_hq.app import create_app
from nostromo_hq.collectors import update_ticket_status as reexported_update_ticket_status
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    fetch_ticket_detail,
    update_ticket_status,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketStatusUpdate
from tests._test_helpers import contrast_ratio as _contrast_ratio


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _sample_ticket_detail(
    ticket_id: int = 28,
    status: str = "open",
    updated_at: str = "2026-12-10T04:30:00Z",
) -> dict[str, Any]:
    return {
        "id": ticket_id,
        "ticket_key": f"TKT-{ticket_id:04d}",
        "project": "nostromo-hq",
        "type": "feature",
        "title": "Add one-click Reopen Ticket button for Blocked and Done tickets",
        "description": "Allow reopening directly from Boss tab.",
        "status": status,
        "branch": f"feat/TKT-{ticket_id:04d}-reopen",
        "commit_hash": None,
        "created_at": "2026-12-10T03:00:00Z",
        "updated_at": updated_at,
        "context": [
            {
                "id": 99,
                "ticket_id": ticket_id,
                "role": "system",
                "kind": "status_change",
                "content": "Status changed from blocked to open",
                "artifact_path": None,
                "created_at": updated_at,
            }
        ],
    }


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


def _extract_css_block(css: str, selector_pattern: str) -> str:
    match = re.search(rf"{selector_pattern}\s*\{{", css)
    assert match is not None, f"CSS rule matching {selector_pattern!r} not found"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[match.start() : pos + 1]
    raise AssertionError(f"Unclosed CSS block for {selector_pattern!r}")


# ---------------------------------------------------------------------------
# AC-1: Backend Model, Collector & PATCH /api/tickets/{ticket_id}/status
# ---------------------------------------------------------------------------


def test_ticket_status_update_model_validation() -> None:
    """AC-1.1: Accept canonical statuses; reject invalid, missing, wrong-type, and extra fields."""
    for valid in ("open", "in_progress", "in_review", "blocked", "done"):
        parsed = TicketStatusUpdate(status=valid)
        assert parsed.status == valid

    for bad_payload in (
        {},
        {"status": ""},
        {"status": "paused"},
        {"status": "reopen"},
        {"status": "OPEN"},
        {"status": 123},
        {"status": None},
        {"status": True},
        {"status": "open", "extra": "nope"},
    ):
        with pytest.raises(ValidationError):
            TicketStatusUpdate.model_validate(bad_payload)


def test_update_ticket_status_collector_success_and_url_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.2: Collector trims/encodes ticket_id, sends PATCH JSON, and validates detail."""
    assert reexported_update_ticket_status is update_ticket_status
    captured: list[tuple[str, str, dict[str, Any] | None, float]] = []

    def fake_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        captured.append((method, url, body, timeout))
        return _sample_ticket_detail(28, status="open")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fake_request_json)
    settings = DashboardSettings(
        tickets_api_url="http://127.0.0.1:8081/",
        subprocess_timeout=4.0,
        allow_insecure_bind=True,
    )

    detail = update_ticket_status(settings, "  TKT-0028  ", TicketStatusUpdate(status="open"))
    assert detail.id == 28
    assert detail.ticket_key == "TKT-0028"
    assert detail.status == "open"
    assert len(detail.context) == 1
    assert detail.context[0].kind == "status_change"
    assert captured == [
        ("PATCH", "http://127.0.0.1:8081/api/tickets/TKT-0028", {"status": "open"}, 4.0)
    ]


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "   ",
        ".",
        "..",
        "../28",
        "28/status",
        "28\\status",
        "TKT..28",
        "TKT\x0028",
        "TKT\n28",
        "TKT\x7f28",
        "28\n",
        "\r\n28",
        "28\t",
        "\x0b28",
    ],
)
def test_update_ticket_status_rejects_blank_and_malformed_ids(
    bad_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.2: Blank, traversal, and control-char ticket IDs fail with 422 before network I/O."""
    called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Should not invoke upstream request for invalid ticket ID")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_if_called)
    with pytest.raises(TicketsServiceError) as exc_info:
        update_ticket_status(DashboardSettings(), bad_id, TicketStatusUpdate(status="open"))

    assert exc_info.value.status_code == 422
    assert not called


def test_update_ticket_status_error_mapping_and_existing_callers_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.2 & AC-1.4: Map 404/400/422 cleanly; map unreachable/5xx/bad-JSON/schema to 502."""
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081", allow_insecure_bind=True)

    # 404, 400, 422 preserved verbatim
    for status_code, detail_msg in (
        (404, "Ticket TKT-9999 not found"),
        (400, "Invalid transition"),
        (422, "Unprocessable ticket ID"),
    ):

        def _raise_client_err(
            _url: str,
            *,
            _code: int = status_code,
            _msg: str = detail_msg,
            **_kw: Any,
        ) -> Any:
            raise TicketsServiceError(_code, _msg)

        monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", _raise_client_err)
        with pytest.raises(TicketsServiceError) as exc_info:
            update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
        assert exc_info.value.status_code == status_code
        assert exc_info.value.detail == detail_msg

    # Upstream 500 / 502 / 503 -> 502 Bad Gateway
    for upstream_5xx in (500, 502, 503):

        def _raise_5xx(_url: str, *, _code: int = upstream_5xx, **_kw: Any) -> Any:
            raise TicketsServiceError(_code, f"Upstream HTTP {_code}")

        monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", _raise_5xx)
        with pytest.raises(TicketsServiceError) as exc_info:
            update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
        assert exc_info.value.status_code == 502
        assert str(upstream_5xx) in exc_info.value.detail

    # Invalid TicketDetailProxy schema -> 502
    monkeypatch.setattr(
        "nostromo_hq.collectors.tickets._request_json",
        lambda _url, **_kw: {"unexpected": "shape"},
    )
    with pytest.raises(TicketsServiceError) as schema_exc:
        update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
    assert schema_exc.value.status_code == 502
    assert "Invalid ticket detail payload" in schema_exc.value.detail


def test_update_ticket_status_urlopen_connectivity_and_json_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.2 & AC-1.4: Map URLError/TimeoutError/bad JSON to 502 on PATCH, keeping GET 503."""
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081", allow_insecure_bind=True)

    for exc_obj in (URLError("connection refused"), TimeoutError("timed out"), OSError("reset")):

        def _fail_urlopen(_req: Any, timeout: float = 4.5, *, _err: Exception = exc_obj) -> Any:
            raise _err

        monkeypatch.setattr("nostromo_hq.collectors.tickets.urlopen", _fail_urlopen)

        # PATCH status proxy maps connectivity failures to 502
        with pytest.raises(TicketsServiceError) as patch_exc:
            update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
        assert patch_exc.value.status_code == 502
        assert "unreachable" in patch_exc.value.detail.lower()

        # Existing GET detail caller preserves 503 behavior unchanged
        with pytest.raises(TicketsServiceError) as get_exc:
            fetch_ticket_detail(settings, "28")
        assert get_exc.value.status_code == 503

    # Upstream HTTP 500 via real HTTPError -> 502
    def _http_500(req: Any, timeout: float = 4.5) -> Any:
        raise HTTPError(
            req.full_url,
            500,
            "Internal Server Error",
            hdrs=None,  # type: ignore[arg-type]
            fp=BytesIO(b'{"detail": "sqlite locked"}'),
        )

    monkeypatch.setattr("nostromo_hq.collectors.tickets.urlopen", _http_500)
    with pytest.raises(TicketsServiceError) as http500_exc:
        update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
    assert http500_exc.value.status_code == 502
    assert "sqlite locked" in http500_exc.value.detail

    # Upstream invalid JSON via real urlopen -> 502
    class _BadJsonResp:
        def __enter__(self) -> _BadJsonResp:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def read(self) -> bytes:
            return b"<html>not json</html>"

    monkeypatch.setattr(
        "nostromo_hq.collectors.tickets.urlopen",
        lambda _req, timeout=4.5: _BadJsonResp(),
    )
    with pytest.raises(TicketsServiceError) as bad_json_exc:
        update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
    assert bad_json_exc.value.status_code == 502
    assert "Invalid JSON" in bad_json_exc.value.detail


def test_patch_ticket_status_api_endpoint_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1.3: FastAPI PATCH /api/tickets/{ticket_id}/status handles 200, 422, 404, and 502."""
    client = _make_client(tmp_path)

    # 200 OK happy path
    def ok_request_json(
        url: str,
        *,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 4.5,
    ) -> dict[str, Any]:
        assert method == "PATCH"
        assert url == "http://127.0.0.1:8081/api/tickets/28"
        assert body == {"status": "open"}
        return _sample_ticket_detail(28, status="open")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", ok_request_json)
    resp = client.patch("/api/tickets/28/status", json={"status": "open"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == 28
    assert data["status"] == "open"
    assert data["context"][0]["kind"] == "status_change"

    # 422 invalid body payloads
    for bad_body in (
        {"status": "bogus"},
        {"status": ""},
        {},
        {"status": "open", "unknown": 1},
        {"status": 123},
        {"status": True},
    ):
        bad_resp = client.patch("/api/tickets/28/status", json=bad_body)
        assert bad_resp.status_code == 422

    # 422 blank / traversal / control-char ticket IDs
    assert client.patch("/api/tickets/%20%20/status", json={"status": "open"}).status_code == 422
    assert client.patch("/api/tickets/TKT..28/status", json={"status": "open"}).status_code == 422
    assert client.patch("/api/tickets/TKT%0A28/status", json={"status": "open"}).status_code == 422

    # 404 passthrough
    monkeypatch.setattr(
        "nostromo_hq.collectors.tickets._request_json",
        lambda _url, **_kw: (_ for _ in ()).throw(TicketsServiceError(404, "Ticket not found")),
    )
    not_found = client.patch("/api/tickets/999/status", json={"status": "open"})
    assert not_found.status_code == 404
    assert not_found.json()["detail"] == "Ticket not found"

    # 502 upstream failure
    monkeypatch.setattr(
        "nostromo_hq.collectors.tickets._request_json",
        lambda _url, **_kw: (_ for _ in ()).throw(
            TicketsServiceError(503, "Tickets service unreachable")
        ),
    )
    bad_gw = client.patch("/api/tickets/28/status", json={"status": "open"})
    assert bad_gw.status_code == 502
    assert "unreachable" in bad_gw.json()["detail"].lower()


# ---------------------------------------------------------------------------
# AC-2 & AC-4: Static HTML, CSS, WCAG AA Contrast, Security & Content-Hash Parity
# ---------------------------------------------------------------------------


class _ReopenHtmlParser(HTMLParser):
    """Inspect #boss-reopen-ticket-btn placement, accent budget, title attrs, and asset pins."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.primary_buttons: list[str | None] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_title_elements: list[str] = []
        self.crew_controls_children: list[str] = []
        self._in_crew_controls_depth = 0
        self._in_reopen_btn = False
        self.reopen_btn_text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        amap = dict(attrs)
        elem_id = amap.get("id")
        cls_list = (amap.get("class") or "").split()

        if elem_id:
            self.all_ids.append(elem_id)
            self.elements_by_id[elem_id] = (lower, amap)
        if "title" in amap:
            self.native_title_elements.append(elem_id or lower)
        if lower == "button" and "btn-primary" in cls_list:
            self.primary_buttons.append(elem_id)
        if lower == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        if lower == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))

        if self._in_crew_controls_depth > 0:
            if self._in_crew_controls_depth == 1:
                self.crew_controls_children.append(elem_id or f"{lower}.{' '.join(cls_list)}")
            if lower not in {"input", "br", "hr", "img", "meta", "link"}:
                self._in_crew_controls_depth += 1
        elif "boss-crew-controls" in cls_list:
            self._in_crew_controls_depth = 1

        if elem_id == "boss-reopen-ticket-btn":
            self._in_reopen_btn = True

    def handle_data(self, data: str) -> None:
        if self._in_reopen_btn:
            self.reopen_btn_text += data

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "button" and self._in_reopen_btn:
            self._in_reopen_btn = False
        if self._in_crew_controls_depth > 0:
            self._in_crew_controls_depth -= 1


def test_static_html_css_reopen_button_contract_contrast_and_v17_parity(tmp_path: Path) -> None:
    """AC-2, AC-4, DES-1..DES-8: HTML markup, accent budget, WCAG AA tokens, security & hashes."""
    client = _make_client(tmp_path)
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    parser = _ReopenHtmlParser()
    parser.feed(html)

    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate element IDs in index.html"
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_title_elements == [], (
        f"Native title attrs found: {parser.native_title_elements}"
    )
    assert parser.primary_buttons == ["boss-start-crew-btn", "boss-dialogue-submit-btn"]

    # #boss-reopen-ticket-btn placement and quiet btn-secondary attributes
    reopen_tag, reopen_attrs = parser.elements_by_id["boss-reopen-ticket-btn"]
    assert reopen_tag == "button"
    assert reopen_attrs.get("type") == "button"
    reopen_classes = set((reopen_attrs.get("class") or "").split())
    assert "btn-secondary" in reopen_classes
    assert "hidden" in reopen_classes
    assert "btn-primary" not in reopen_classes
    assert parser.reopen_btn_text.strip() == "Reopen Ticket"

    assert parser.crew_controls_children == [
        "boss-start-crew-btn",
        "boss-reopen-ticket-btn",
        "boss-rerun-done-wrap",
    ]

    # Cache-Control: no-cache and byte parity for content-hashed static assets
    css_resp = client.get(parser.stylesheets[0])
    js_resp = client.get(parser.scripts[0])
    css_raw = client.get("/static/styles.css")
    js_raw = client.get("/static/app.js")
    assert css_resp.status_code == 200
    assert js_resp.status_code == 200
    assert css_resp.headers.get("cache-control") == "no-cache"
    assert js_resp.headers.get("cache-control") == "no-cache"
    assert css_raw.headers.get("cache-control") == "no-cache"
    assert js_raw.headers.get("cache-control") == "no-cache"
    assert css_resp.text == css_raw.text
    assert js_resp.text == js_raw.text
    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_raw.content).hexdigest()[:8]}"
    )
    assert parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_raw.content).hexdigest()[:8]}"

    # Security: zero innerHTML/outerHTML/insertAdjacentHTML and zero native title assignments in JS
    js = js_resp.text
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        '.setAttribute("title"',
        ".title =",
    ):
        assert forbidden not in js, f"Forbidden DOM pattern {forbidden!r} found in app.js"

    # CSS structural rules & balanced braces
    css = css_resp.text
    assert css.count("{") == css.count("}")

    alert_ok_block = _extract_css_block(css, r"\.alert-banner\.alert-ok")
    assert "var(--ok-bg)" in alert_ok_block
    assert "var(--ok-text)" in alert_ok_block
    assert "var(--ok-border)" in alert_ok_block

    detail_alert_block = _extract_css_block(css, r"\.boss-dialogue-detail\s*>\s*\.alert-banner")
    assert "margin-bottom: 0;" in detail_alert_block

    reopen_css_block = _extract_css_block(css, r"#boss-reopen-ticket-btn")
    assert "white-space: nowrap;" in reopen_css_block

    reopen_busy_block = _extract_css_block(css, r'#boss-reopen-ticket-btn\[aria-busy="true"\]')
    assert "cursor: wait;" in reopen_busy_block

    mobile_reopen_block = _extract_css_block(
        css,
        r"\.toggle-control,\s*\.toggle-control\.boss-crew-skip-toggle,\s*#boss-reopen-ticket-btn",
    )
    assert "min-height: 36px;" in mobile_reopen_block

    # WCAG AA (>= 4.5:1) contrast checks for all reopen button & notice surfaces
    tokens = _parse_css_tokens(css)
    contrast_pairs = [
        ("btn-secondary default", tokens["--text-primary"], tokens["--bg-card"]),
        ("btn-secondary hover", tokens["--text-primary"], tokens["--bg-hover"]),
        ("btn-secondary disabled", tokens["--text-secondary"], tokens["--bg-panel"]),
        ("alert-ok", tokens["--ok-text"], tokens["--ok-bg"]),
        ("alert-danger", tokens["--danger-text"], tokens["--danger-bg"]),
        ("nostromo-tooltip", tokens["--text-primary"], tokens["--bg-panel"]),
    ]
    for label, fg, bg in contrast_pairs:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"{label} contrast {ratio:.2f}:1 is below WCAG AA 4.5:1 ({fg} on {bg})"
