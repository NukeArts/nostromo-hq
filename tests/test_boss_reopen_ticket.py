"""Deterministic backend, static contract, and Node DOM tests for TKT-0028 (Reopen Ticket)."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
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


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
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


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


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
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081")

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
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081")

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
        "boss-crew-skip-toggle",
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


# ---------------------------------------------------------------------------
# AC-2 & AC-3: Node Runtime DOM Behavioral Tests (Probes 1..5)
# ---------------------------------------------------------------------------


def test_node_dom_reopen_ticket_visibility_races_cleanup_and_error_recovery(
    tmp_path: Path,
) -> None:
    """AC-2, AC-3, Probes 1..5: Full interactive reopen workflow in a deterministic Node DOM."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")

    client = _make_client(tmp_path)
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJs = fs.readFileSync(process.argv[2], "utf8");

class MockClassList {
  constructor(owner) {
    this._owner = owner;
    this._set = new Set();
  }
  _syncFromString(str) {
    this._set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncToOwner() {
    this._owner._className = Array.from(this._set).join(" ");
  }
  add(...names) {
    for (const n of names) if (n) this._set.add(n);
    this._syncToOwner();
  }
  remove(...names) {
    for (const n of names) this._set.delete(n);
    this._syncToOwner();
  }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) {
        this._set.delete(name);
        this._syncToOwner();
        return false;
      }
      this._set.add(name);
      this._syncToOwner();
      return true;
    }
    if (force) this._set.add(name);
    else this._set.delete(name);
    this._syncToOwner();
    return Boolean(force);
  }
  contains(name) {
    return this._set.has(name);
  }
}

class MockElement {
  constructor(tag, id = "") {
    this.tagName = String(tag || "div").toUpperCase();
    this.id = id;
    this._className = "";
    this.classList = new MockClassList(this);
    this.attrs = Object.create(null);
    this.dataset = Object.create(null);
    this.style = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.disabled = false;
    this.hidden = false;
    this.checked = false;
    this.open = false;
    this.value = "";
    this.type = "";
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this._textContent = "";
    this.focusedCount = 0;
  }
  get className() {
    return this._className;
  }
  set className(val) {
    this._className = String(val || "");
    this.classList._syncFromString(this._className);
  }
  get textContent() {
    if (this.children.length > 0 && !this._textContent) {
      return this.children.map((c) => c.textContent).join("");
    }
    return this._textContent;
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children = [];
  }
  get firstChild() {
    return this.children[0] || null;
  }
  appendChild(child) {
    if (!child) return child;
    if (child.tagName === "#FRAGMENT") {
      for (const grand of child.children) {
        grand.parentNode = this;
        this.children.push(grand);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
  }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }
  removeAttribute(k) {
    delete this.attrs[k];
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  click() {
    if (this.disabled) return;
    const fns = this.listeners.click || [];
    for (const fn of fns) fn({ type: "click", target: this, preventDefault() {} });
  }
  focus() {
    this.focusedCount += 1;
    documentMock.activeElement = this;
  }
  querySelector(selector) {
    const all = this.querySelectorAll(selector);
    return all[0] || null;
  }
  querySelectorAll(selector) {
    const results = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (selector === "button" && child.tagName === "BUTTON") results.push(child);
        else if (
          selector.startsWith(".") &&
          child.classList.contains(selector.slice(1))
        ) {
          results.push(child);
        }
        walk(child);
      }
    };
    walk(this);
    return results;
  }
  closest() {
    return null;
  }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
  }
}

const byId = Object.create(null);
function register(id, tag = "div", cls = "") {
  const node = new MockElement(tag, id);
  if (cls) node.className = cls;
  byId[id] = node;
  return node;
}

// Register required DOM nodes
[
  ["overall-health-badge", "span"],
  ["last-updated", "time"],
  ["live-refresh-pill", "div"],
  ["live-refresh-toggle", "button"],
  ["live-refresh-label", "span"],
  ["refresh-interval", "select"],
  ["refresh-btn", "button"],
  ["global-error-banner", "div", "alert-banner alert-danger hidden"],
  ["panel-tab-overview", "div"],
  ["panel-tab-boss", "section"],
  ["panel-tab-ui-designer", "section"],
  ["panel-tab-dev", "section"],
  ["panel-tab-qa", "section"],
  ["panel-tab-ui-grader", "section"],
  ["boss-agent-core", "div"],
  ["tab-status-boss", "span"],
  ["tab-status-ui-designer", "span"],
  ["tab-status-dev", "span"],
  ["tab-status-qa", "span"],
  ["tab-status-ui-grader", "span"],
  ["boss-active-crews", "section"],
  ["boss-tickets-panel", "section"],
  ["boss-tickets-summary", "span"],
  ["boss-tickets-status-badge", "span"],
  ["boss-tickets-notice", "div", "alert-banner hidden"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list", "div"],
  ["boss-ticket-list-disclosure", "div", "hidden"],
  ["boss-mobile-detail-bar", "div"],
  ["boss-mobile-back-btn", "button"],
  ["boss-mobile-detail-ticket-key", "span"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-detail", "div", "boss-dialogue-detail hidden"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div", "hidden"],
  ["boss-start-crew-btn", "button", "btn-primary"],
  ["boss-reopen-ticket-btn", "button", "btn-secondary hidden"],
  ["boss-crew-skip-ui", "input"],
  ["boss-crew-meta", "span", "hidden"],
  ["boss-crew-status-badge", "span"],
  ["boss-crew-stepper", "div", "crew-stepper hidden"],
  ["boss-crew-stepper-list", "ol"],
  ["boss-crew-friction", "div", "crew-friction hidden"],
  ["boss-crew-friction-label", "span"],
  ["boss-crew-friction-text", "span"],
  ["boss-crew-friction-actions", "div"],
  ["boss-crew-notice", "div", "alert-banner hidden"],
  ["boss-crew-log-box", "div", "hidden"],
  ["boss-crew-log-details", "details"],
  ["boss-crew-log-meta", "span"],
  ["boss-crew-log-tail", "pre"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-mode-chat", "button"],
  ["boss-dialogue-mode-all", "button"],
  ["boss-dialogue-heading", "h4"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-disclosure-bar", "div", "hidden"],
  ["boss-dialogue-thread", "ol"],
  ["boss-dialogue-error", "div", "alert-banner alert-danger hidden"],
  ["boss-dialogue-form", "form"],
  ["boss-dialogue-role", "select"],
  ["boss-ask-reasoning-btn", "button"],
  ["boss-dialogue-mode-write", "button"],
  ["boss-dialogue-mode-preview", "button"],
  ["boss-dialogue-input", "textarea"],
  ["boss-dialogue-preview", "div", "hidden"],
  ["boss-dialogue-submit-btn", "button", "btn-primary"],
  ["boss-agent-details", "details"],
  ["boss-agent-details-meta", "span"],
  ["metrics-source", "span"],
  ["metrics-status-badge", "span"],
  ["metrics-notice", "div", "hidden"],
  ["metrics-body", "div"],
  ["workspaces-summary", "span"],
  ["workspaces-status-badge", "span"],
  ["workspaces-notice", "div", "hidden"],
  ["workspaces-body", "div"],
  ["workloads-user", "span"],
  ["workloads-status-badge", "span"],
  ["workloads-notice", "div", "hidden"],
  ["workloads-list", "div"],
  ["count-pytest", "span"],
  ["count-chromium", "span"],
  ["count-podman", "span"],
  ["telemetry-summary", "span"],
  ["telemetry-status-badge", "span"],
  ["telemetry-notice", "div", "hidden"],
  ["kpi-total-runs", "span"],
  ["kpi-ok-pass", "span"],
  ["kpi-ok-pass-detail", "span"],
  ["kpi-fail-runs", "span"],
  ["kpi-fail-detail", "span"],
  ["kpi-pass-rate", "span"],
  ["kpi-success-rate", "span"],
  ["filter-project", "select"],
  ["filter-role", "select"],
  ["filter-crew", "select"],
  ["filter-status", "select"],
  ["filter-reset-btn", "button"],
  ["telemetry-table-body", "tbody"],
  ["telemetry-disclosure-bar", "div", "hidden"],
  ["footer-git-commit", "span"],
  ["footer-host-uptime", "span"],
  ["nostromo-tooltip", "div", "nostromo-tooltip hidden"],
].forEach(([id, tag, cls]) => register(id, tag, cls));

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = register(`tab-${t}`, "button", "tab-btn");
  b.dataset.tab = t;
  return b;
});

const documentMock = {
  activeElement: null,
  body: new MockElement("body"),
  documentElement: new MockElement("html"),
  getElementById(id) {
    return byId[id] || null;
  },
  querySelector() {
    return null;
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return [];
  },
  createElement(tag) {
    return new MockElement(tag);
  },
  createDocumentFragment() {
    return new MockElement("#FRAGMENT");
  },
  createTextNode(text) {
    const n = new MockElement("#TEXT");
    n.textContent = text;
    return n;
  },
  addEventListener() {},
};

// Controllable timer queue for verifying 4.5s auto-dismiss & cancellation
let nextTimerId = 1;
const activeTimers = new Map();
function mockSetTimeout(fn, ms) {
  const id = nextTimerId++;
  activeTimers.set(id, { fn, ms });
  return id;
}
function mockClearTimeout(id) {
  activeTimers.delete(id);
}
function runScheduledTimers(minMs = 0) {
  for (const [id, entry] of Array.from(activeTimers.entries())) {
    if (entry.ms >= minMs) {
      activeTimers.delete(id);
      entry.fn();
    }
  }
}

const ticketsById = {
  1: {
    id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    type: "feature",
    title: "Blocked ticket with same-second merge conflict",
    description: "Needs reopen from Boss tab.",
    status: "blocked",
    branch: "feat/TKT-0001-blocked",
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  },
  2: {
    id: 2,
    ticket_key: "TKT-0002",
    project: "nostromo-hq",
    type: "bug",
    title: "Second blocked ticket for switch isolation",
    description: "Blocked ticket B.",
    status: "blocked",
    branch: "fix/TKT-0002-second",
    commit_hash: null,
    created_at: "2026-12-10T01:05:00Z",
    updated_at: "2026-12-10T02:05:00Z",
    context: [],
  },
  3: {
    id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    type: "task",
    title: "Done ticket ready to reopen",
    description: "Already done.",
    status: "done",
    branch: "task/TKT-0003-done",
    commit_hash: "abc1234",
    created_at: "2026-12-10T01:10:00Z",
    updated_at: "2026-12-10T02:10:00Z",
    context: [],
  },
  4: {
    id: 4,
    ticket_key: "TKT-0004",
    project: "nostromo-hq",
    type: "feature",
    title: "Open ticket",
    description: "Already open.",
    status: "open",
    branch: null,
    commit_hash: null,
    created_at: "2026-12-10T01:15:00Z",
    updated_at: "2026-12-10T02:15:00Z",
    context: [],
  },
  5: {
    id: 5,
    ticket_key: "TKT-0005",
    project: "nostromo-hq",
    type: "feature",
    title: "In-progress ticket",
    description: "Working.",
    status: "in_progress",
    branch: "feat/TKT-0005",
    commit_hash: null,
    created_at: "2026-12-10T01:20:00Z",
    updated_at: "2026-12-10T02:20:00Z",
    context: [],
  },
  6: {
    id: 6,
    ticket_key: "TKT-0006",
    project: "nostromo-hq",
    type: "feature",
    title: "In-review ticket",
    description: "Reviewing.",
    status: "in_review",
    branch: "feat/TKT-0006",
    commit_hash: null,
    created_at: "2026-12-10T01:25:00Z",
    updated_at: "2026-12-10T02:25:00Z",
    context: [],
  },
};

let crewRuns = [
  {
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "failed",
    pid: 4101,
    exit_code: 2,
    started_at: "2026-12-10T01:50:00Z",
    finished_at: "2026-12-10T02:00:00Z",
    log_file: "/tmp/crew-tkt1-run1.log",
    log_tail: "MERGE-CONFLICT on app.js",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Rebase failed with merge conflict on app.js",
    failure_reason: "Merge conflict on app.js",
    stage_history: [
      { stage: "BOSS", role: "boss", step: "boss", status: "completed" },
      { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
    ],
    active_roles: [],
  },
  {
    ticket_id: 3,
    ticket_key: "TKT-0003",
    project: "nostromo-hq",
    status: "succeeded",
    pid: 4103,
    exit_code: 0,
    started_at: "2026-12-10T01:40:00Z",
    finished_at: "2026-12-10T02:10:00Z",
    log_file: "/tmp/crew-tkt3.log",
    log_tail: "Shipped cleanly",
    stage_history: [],
    active_roles: [],
  },
];

let maxConcurrentCrews = 2;
const patchCalls = [];
let nextPatchHandler = null;
let ticketsOverviewFetchCount = 0;

function buildTicketsPayload() {
  const list = Object.values(ticketsById).map(({ context, ...summary }) => ({ ...summary }));
  const by_status = { open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 };
  for (const t of list) by_status[t.status] = (by_status[t.status] || 0) + 1;
  return {
    status: "ok",
    error: null,
    source: "test",
    total: list.length,
    by_status,
    projects: ["nostromo-hq"],
    tickets: list,
  };
}

function buildDashboardPayload() {
  return {
    generated_at: "2026-12-10T04:30:00Z",
    git_commit: "f929bfc",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets: buildTicketsPayload(),
    crew: {
      status: "ok",
      error: null,
      active_projects: [],
      max_concurrent_crews: maxConcurrentCrews,
      runs: crewRuns,
    },
  };
}

async function fetchMock(url, opts = {}) {
  const path = String(url);
  const method = String(opts.method || "GET").toUpperCase();

  if (path.startsWith("/api/dashboard")) {
    return { ok: true, status: 200, async json() { return buildDashboardPayload(); } };
  }
  if (path === "/api/tickets" && method === "GET") {
    ticketsOverviewFetchCount += 1;
    return { ok: true, status: 200, async json() { return buildTicketsPayload(); } };
  }
  const statusMatch = /^\/api\/tickets\/(\d+)\/status$/.exec(path);
  if (statusMatch && method === "PATCH") {
    const id = statusMatch[1];
    const body = JSON.parse(opts.body || "{}");
    patchCalls.push({ id, body });
    if (nextPatchHandler) {
      const handler = nextPatchHandler;
      nextPatchHandler = null;
      return handler(id, body);
    }
    const prev = ticketsById[id];
    const updated = {
      ...prev,
      status: body.status,
      // Deliberately SAME timestamp as failed run finished_at to probe same-second clearing!
      updated_at: "2026-12-10T02:00:00Z",
      context: [
        ...(prev.context || []),
        {
          id: 500 + patchCalls.length,
          ticket_id: Number(id),
          role: "system",
          kind: "status_change",
          content: `Status changed from ${prev.status} to ${body.status}`,
          artifact_path: null,
          created_at: "2026-12-10T02:00:00Z",
        },
      ],
    };
    ticketsById[id] = updated;
    return { ok: true, status: 200, async json() { return updated; } };
  }
  const startMatch = /^\/api\/tickets\/(\d+)\/start-crew$/.exec(path);
  if (startMatch && method === "POST") {
    const id = Number(startMatch[1]);
    return {
      ok: true,
      status: 202,
      async json() {
        return {
          ticket_id: id,
          ticket_key: ticketsById[id].ticket_key,
          project: "nostromo-hq",
          status: "running",
          pid: 9901,
          started_at: "2026-12-10T04:40:00Z",
          log_file: `/tmp/crew-${id}-new.log`,
          log_tail: "Starting crew...",
          stage_history: [],
          active_roles: ["boss"],
        };
      },
    };
  }
  const ticketMatch = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (ticketMatch && method === "GET") {
    const detail = ticketsById[ticketMatch[1]];
    return {
      ok: Boolean(detail),
      status: detail ? 200 : 404,
      async json() { return detail || { detail: "Not found" }; },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout: mockSetTimeout,
    clearTimeout: mockClearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout: mockSetTimeout,
  clearTimeout: mockClearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

function getTicketCardByKey(key) {
  return byId["boss-ticket-list"].children.find((c) => c.textContent.includes(key));
}
function getStatusFilterButton(statusKey) {
  return byId["boss-tickets-status-bar"].children.find(
    (b) => b.getAttribute("data-status") === statusKey
  );
}

(async () => {
  vm.runInNewContext(appJs, sandbox);
  await flush();

  const reopenBtn = byId["boss-reopen-ticket-btn"];
  const startBtn = byId["boss-start-crew-btn"];
  const noticeEl = byId["boss-crew-notice"];
  const frictionEl = byId["boss-crew-friction"];
  const stepperEl = byId["boss-crew-stepper"];
  const logBoxEl = byId["boss-crew-log-box"];
  const crewBadgeEl = byId["boss-crew-status-badge"];
  const ticketStatusEl = byId["boss-ticket-status"];

  // 1. Visibility across all 5 statuses
  // Initial selection prefers first open ticket (TKT-0004)
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0004");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true, "Open must hide Reopen Ticket");

  getTicketCardByKey("TKT-0005").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    true,
    "In Progress must hide Reopen Ticket"
  );

  getTicketCardByKey("TKT-0006").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    true,
    "In Review must hide Reopen Ticket"
  );

  // Done ticket shows enabled Reopen Ticket beside quiet disabled Completed
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false, "Done must show Reopen Ticket");
  assert.strictEqual(reopenBtn.disabled, false, "Done Reopen Ticket must be enabled");
  assert.strictEqual(startBtn.textContent, "Completed");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(startBtn.classList.contains("btn-secondary"), true);

  // Blocked ticket shows enabled Reopen Ticket + conflict banner
  getTicketCardByKey("TKT-0001").click();
  await flush();
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    false,
    "Blocked must show Reopen Ticket"
  );
  assert.strictEqual(reopenBtn.disabled, false);
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    false,
    "Pre-reopen conflict banner visible"
  );
  assert.strictEqual(stepperEl.classList.contains("hidden"), false, "Pre-reopen stepper visible");
  assert.strictEqual(logBoxEl.classList.contains("hidden"), false, "Pre-reopen log box visible");
  assert.ok(
    crewBadgeEl.textContent.includes("Last run failed"),
    "Failed badge visible before reopen"
  );

  // Busy slots check: All Crews Busy MUST keep Reopen Ticket enabled on Blocked & Done
  crewRuns.push(
    {
      ticket_id: 5,
      ticket_key: "TKT-0005",
      project: "nostromo-hq",
      status: "running",
      started_at: "2026-12-10T04:00:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
    {
      ticket_id: 6,
      ticket_key: "TKT-0006",
      project: "nostromo-hq",
      status: "running",
      started_at: "2026-12-10T04:01:00Z",
      active_roles: ["qa"],
      stage_history: [],
    }
  );
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(startBtn.textContent, "All Crews Busy");
  assert.strictEqual(startBtn.disabled, true);
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);
  assert.strictEqual(
    reopenBtn.disabled,
    false,
    "Reopen Ticket must stay enabled when all crew slots busy"
  );

  // Active crew run on THIS blocked ticket MUST disable Reopen Ticket with dark-mode data-tooltip
  crewRuns.push({
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "running",
    started_at: "2026-12-10T04:05:00Z",
    active_roles: ["dev"],
    stage_history: [],
  });
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(
    reopenBtn.disabled,
    true,
    "Reopen Ticket disabled when this ticket has running crew"
  );
  assert.ok(
    (reopenBtn.getAttribute("data-tooltip") || "").includes("active"),
    "Dark-mode data-tooltip explains disabled state"
  );
  assert.strictEqual(reopenBtn.hasAttribute("title"), false, "Zero native title attribute");

  // Remove the running crews so slots are free again
  crewRuns = crewRuns.filter((r) => r.status !== "running");
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(reopenBtn.disabled, false);

  // 2. Probe 1 (Duplicate-click & slow network) + Probe 2 (Mid-flight ticket switch isolation)
  let resolveSlowPatchA;
  nextPatchHandler = (id, body) =>
    new Promise((resolve) => {
      resolveSlowPatchA = () => {
        const prev = ticketsById[id];
        const updated = {
          ...prev,
          status: body.status,
          updated_at: "2026-12-10T02:00:00Z", // same second as failed run finished_at!
          context: [
            {
              id: 501,
              ticket_id: Number(id),
              role: "system",
              kind: "status_change",
              content: "Status changed from blocked to open",
              artifact_path: null,
              created_at: "2026-12-10T02:00:00Z",
            },
          ],
        };
        ticketsById[id] = updated;
        resolve({ ok: true, status: 200, async json() { return updated; } });
      };
    });

  // Select TKT-0002 (Blocked B) and click Reopen 3 times rapidly while in-flight
  getTicketCardByKey("TKT-0002").click();
  await flush();
  reopenBtn.click();
  reopenBtn.click();
  reopenBtn.click();
  assert.strictEqual(patchCalls.length, 1, "Rapid clicks must send strictly 1 PATCH");
  assert.strictEqual(reopenBtn.disabled, true);
  assert.strictEqual(reopenBtn.textContent, "Reopening…");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "true");
  assert.strictEqual(startBtn.disabled, true, "Start Crew locked while reopening");

  // Switch to TKT-0001 (Blocked A) BEFORE TKT-0002's PATCH resolves
  getTicketCardByKey("TKT-0001").click();
  await flush();
  assert.strictEqual(byId["boss-ticket-key"].textContent, "TKT-0001");
  assert.strictEqual(
    reopenBtn.textContent,
    "Reopen Ticket",
    "Ticket A must not inherit Ticket B Reopening… label"
  );
  assert.strictEqual(reopenBtn.disabled, false, "Ticket A must remain enabled");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "false");

  // Resolve TKT-0002's PATCH while TKT-0001 is selected
  resolveSlowPatchA();
  await flush();
  assert.strictEqual(
    byId["boss-ticket-key"].textContent,
    "TKT-0001",
    "Ticket A detail must not be clobbered"
  );
  assert.strictEqual(ticketStatusEl.textContent, "Blocked");
  assert.strictEqual(
    getStatusFilterButton("blocked").textContent,
    "Blocked (1)",
    "Counts updated for Ticket B"
  );
  assert.strictEqual(
    getStatusFilterButton("open").textContent,
    "Open (2)",
    "Open count incremented"
  );

  // 3. Probe 3 (Same-second conflict banner clearing) & Probe 4 (Blocked filter + timer + focus)
  getStatusFilterButton("blocked").click();
  assert.strictEqual(getStatusFilterButton("blocked").textContent, "Blocked (1)");

  // Focus reopenBtn before clicking to verify focus migration to Start Crew
  reopenBtn.focus();
  const prevOverviewFetches = ticketsOverviewFetchCount;
  reopenBtn.click();
  await flush();

  assert.strictEqual(
    ticketsOverviewFetchCount > prevOverviewFetches,
    true,
    "Authoritative GET /api/tickets refresh fired"
  );
  assert.strictEqual(
    byId["boss-ticket-key"].textContent,
    "TKT-0001",
    "Reopened ticket stays selected under Blocked filter"
  );
  assert.strictEqual(ticketStatusEl.textContent, "Open");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true, "Reopen Ticket hides once Open");
  assert.strictEqual(startBtn.disabled, false, "Start Crew enabled after reopen");
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(
    documentMock.activeElement,
    startBtn,
    "Focus moves cleanly from hidden Reopen btn to Start Crew"
  );

  // Same-second conflict banner, stepper, log box, and failed badge ALL cleared
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    true,
    "Same-second conflict banner cleared"
  );
  assert.strictEqual(stepperEl.classList.contains("hidden"), true, "Pre-reopen stepper cleared");
  assert.strictEqual(logBoxEl.classList.contains("hidden"), true, "Pre-reopen log box cleared");
  assert.strictEqual(crewBadgeEl.textContent, "Ready", "Failed badge reset to Ready");

  // Counts updated: Blocked (0), Open (3)
  assert.strictEqual(getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(getStatusFilterButton("open").textContent, "Open (3)");

  // Full Timeline shows humanized Status Change (no raw snake_case)
  byId["boss-dialogue-mode-all"].click();
  const timelineText = byId["boss-dialogue-thread"].textContent;
  assert.ok(timelineText.includes("Status Change"), "Timeline shows Status Change label");
  assert.ok(
    timelineText.includes("Status changed from Blocked to Open"),
    "Timeline humanizes status_change content"
  );
  assert.strictEqual(
    timelineText.includes("status_change"),
    false,
    "No raw snake_case in timeline"
  );

  // Confirmation notice is .alert-ok with role="status" and auto-dismisses cleanly
  assert.strictEqual(noticeEl.classList.contains("hidden"), false);
  assert.strictEqual(noticeEl.classList.contains("alert-ok"), true);
  assert.strictEqual(noticeEl.getAttribute("role"), "status");
  assert.ok(noticeEl.textContent.includes("Reopened TKT-0001 to Open"));

  // Auto-dismiss timer clears notice cleanly
  runScheduledTimers(4000);
  assert.strictEqual(
    noticeEl.classList.contains("hidden"),
    true,
    "Confirmation notice auto-dismisses after TTL"
  );

  // Probe 3 part B: A NEW failed crew run later on reopened TKT-0001 MUST NOT be suppressed
  crewRuns.unshift({
    ticket_id: 1,
    ticket_key: "TKT-0001",
    project: "nostromo-hq",
    status: "failed",
    pid: 9999,
    exit_code: 1,
    started_at: "2026-12-10T04:45:00Z",
    finished_at: "2026-12-10T04:50:00Z",
    log_file: "/tmp/crew-tkt1-run2.log",
    log_tail: "QA failed cycle 3",
    current_stage: "QA-C3",
    friction_summary: "Escalated (3/3): QA failed cycle 3",
    failure_reason: "QA failed cycle 3",
    stage_history: [{ stage: "QA-C3", role: "qa", step: "verify", cycle: 3, status: "failed" }],
    active_roles: [],
  });
  byId["refresh-btn"].click();
  await flush();
  assert.strictEqual(
    frictionEl.classList.contains("hidden"),
    false,
    "New failed run after reopen MUST appear"
  );
  assert.ok(
    crewBadgeEl.textContent.includes("Last run failed"),
    "New failure badge appears normally"
  );

  // 4. Probe 5 (Error recovery) + Done ticket reopen + timer cancellation on ticket switch
  getStatusFilterButton("").click();
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Done");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), false);

  // Inject 502 error on first reopen click
  nextPatchHandler = async () => ({
    ok: false,
    status: 502,
    async json() {
      return { detail: "Tickets service unreachable at http://127.0.0.1:8081" };
    },
  });
  reopenBtn.click();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Done", "Status preserved on error");
  assert.strictEqual(
    reopenBtn.classList.contains("hidden"),
    false,
    "Button remains visible on error"
  );
  assert.strictEqual(reopenBtn.disabled, false, "Button restored enabled for immediate retry");
  assert.strictEqual(reopenBtn.textContent, "Reopen Ticket");
  assert.strictEqual(reopenBtn.getAttribute("aria-busy"), "false");
  assert.strictEqual(noticeEl.classList.contains("alert-danger"), true, "Error uses alert-danger");
  assert.strictEqual(noticeEl.getAttribute("role"), "alert", "Error notice uses role=alert");
  assert.ok(noticeEl.textContent.includes("Tickets service unreachable"));

  // Immediate retry succeeds on Done ticket — simulate Chromium blurring disabled button to body
  let resolveDonePatch = null;
  nextPatchHandler = (id) =>
    new Promise((resolve) => {
      resolveDonePatch = () => {
        const updated = {
          ...ticketsById[id],
          status: "open",
          updated_at: "2026-12-10T04:55:00Z",
          context: [
            {
              id: 502,
              ticket_id: Number(id),
              role: "system",
              kind: "status_change",
              content: "Status changed from done to open",
              artifact_path: null,
              created_at: "2026-12-10T04:55:00Z",
            },
          ],
        };
        ticketsById[id] = updated;
        resolve({ ok: true, status: 200, async json() { return updated; } });
      };
    });
  reopenBtn.focus();
  reopenBtn.click();
  // Real Chromium blurs a button to document.body immediately when disabled=true is set
  documentMock.activeElement = documentMock.body;
  resolveDonePatch();
  await flush();
  assert.strictEqual(ticketStatusEl.textContent, "Open");
  assert.strictEqual(reopenBtn.classList.contains("hidden"), true);
  assert.strictEqual(startBtn.textContent, "Start Crew");
  assert.strictEqual(startBtn.disabled, false);
  assert.strictEqual(startBtn.classList.contains("btn-primary"), true);
  assert.strictEqual(
    documentMock.activeElement,
    startBtn,
    "Focus still migrates to Start Crew when disabled button blurred to document.body"
  );
  assert.strictEqual(noticeEl.classList.contains("alert-ok"), true);
  assert.strictEqual(getStatusFilterButton("done").textContent, "Done (0)");

  // Switch tickets BEFORE confirmation timer fires -> timer cancelled, no stale notice on return
  assert.strictEqual(activeTimers.size > 0, true);
  getTicketCardByKey("TKT-0004").click();
  await flush();
  assert.strictEqual(
    activeTimers.size,
    0,
    "Switching tickets cancels pending reopen auto-dismiss timer"
  );
  getTicketCardByKey("TKT-0003").click();
  await flush();
  assert.strictEqual(
    noticeEl.classList.contains("hidden"),
    true,
    "No stale confirmation notice upon returning"
  );

  console.log("NODE_REOPEN_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    script_path = tmp_path / "reopen_harness.js"
    script_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_REOPEN_OK" in proc.stdout
