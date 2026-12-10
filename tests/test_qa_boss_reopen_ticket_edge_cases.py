"""QA Reviewer GÖDEL Check adversarial edge-case & regression tests for TKT-0028."""

from __future__ import annotations

import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    post_ticket_dialogue,
    update_ticket_status,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDialogueMessageCreate, TicketStatusUpdate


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
        "title": "Reopen Ticket QA probe",
        "description": "QA adversarial probe.",
        "status": status,
        "branch": f"feat/TKT-{ticket_id:04d}",
        "commit_hash": None,
        "created_at": "2026-12-10T03:00:00Z",
        "updated_at": updated_at,
        "context": [],
    }


def _find_node_binary() -> str | None:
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


def _run_node_harness(
    tmp_path: Path,
    script_name: str,
    body: str,
) -> subprocess.CompletedProcess[str]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")
    client = _make_client(tmp_path)
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js?v=17").text, encoding="utf-8")
    script_path = tmp_path / script_name
    script_path.write_text(body, encoding="utf-8")
    return subprocess.run(
        [node_bin, str(script_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# Backend GÖDEL Probes: Non-object JSON, non-UTF-8, structured 422, encoding
# ---------------------------------------------------------------------------


def test_qa_backend_patch_status_adversarial_upstream_shapes_and_encoding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe 5 (GÖDEL): Bad JSON shapes, non-UTF-8, structured 422, 4xx->502, encoding."""
    settings = DashboardSettings(tickets_api_url="http://127.0.0.1:8081")
    client = _make_client(tmp_path)

    # 1. Non-object JSON payloads (null, list, scalar) map cleanly to 502
    for bad_shape in (None, [], 42, "open"):
        with monkeypatch.context() as mp:
            mp.setattr(
                "nostromo_hq.collectors.tickets._request_json",
                lambda _url, *, _val=bad_shape, **_kw: _val,
            )
            resp = client.patch("/api/tickets/28/status", json={"status": "open"})
            assert resp.status_code == 502

    # 2. Invalid UTF-8 bytes from upstream urlopen map to 502
    class _BadUtf8Resp:
        def __enter__(self) -> _BadUtf8Resp:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def read(self) -> bytes:
            return b"\xff\xfe\xfd"

    with monkeypatch.context() as mp:
        mp.setattr(
            "nostromo_hq.collectors.tickets.urlopen",
            lambda _req, timeout=4.5: _BadUtf8Resp(),
        )
        with pytest.raises(TicketsServiceError) as utf8_exc:
            update_ticket_status(settings, "28", TicketStatusUpdate(status="open"))
        assert utf8_exc.value.status_code == 502

    # 3. Upstream FastAPI structured list `detail` on 422 degrades cleanly to string detail
    def _http_422_list(req: Any, timeout: float = 4.5) -> Any:
        raise HTTPError(
            req.full_url,
            422,
            "Unprocessable Entity",
            hdrs=None,  # type: ignore[arg-type]
            fp=BytesIO(b'{"detail": [{"loc": ["body", "status"], "msg": "bad"}]}'),
        )

    with monkeypatch.context() as mp:
        mp.setattr("nostromo_hq.collectors.tickets.urlopen", _http_422_list)
        resp_422 = client.patch("/api/tickets/28/status", json={"status": "open"})
        assert resp_422.status_code == 422
        assert isinstance(resp_422.json()["detail"], str)

    # 4. Unexpected upstream 4xx (401/403/409/429) map to 502 Bad Gateway
    for unexpected_code in (401, 403, 409, 429):
        with monkeypatch.context() as mp:
            mp.setattr(
                "nostromo_hq.collectors.tickets._request_json",
                lambda _url, *, _c=unexpected_code, **_kw: (_ for _ in ()).throw(
                    TicketsServiceError(_c, f"Upstream {_c}")
                ),
            )
            resp_other = client.patch("/api/tickets/28/status", json={"status": "open"})
            assert resp_other.status_code == 502

    # 5. Query/fragment characters are URL-encoded (no query-string injection)
    captured_urls: list[str] = []

    def _capture_url(url: str, **_kw: Any) -> dict[str, Any]:
        captured_urls.append(url)
        return _sample_ticket_detail(28, status="open")

    with monkeypatch.context() as mp:
        mp.setattr("nostromo_hq.collectors.tickets._request_json", _capture_url)
        update_ticket_status(
            settings,
            "TKT-0028?status=done#frag",
            TicketStatusUpdate(status="open"),
        )
    assert captured_urls == ["http://127.0.0.1:8081/api/tickets/TKT-0028%3Fstatus%3Ddone%23frag"]

    # 6. Percent-encoded traversal (%2e%2e) is rejected with 422 at the FastAPI boundary
    assert client.patch("/api/tickets/%2e%2e/status", json={"status": "open"}).status_code == 422

    # 7. Empty / null / malformed JSON request bodies return 422
    json_hdr = {"Content-Type": "application/json"}
    assert client.patch("/api/tickets/28/status", content=b"", headers=json_hdr).status_code == 422
    assert (
        client.patch("/api/tickets/28/status", content=b"null", headers=json_hdr).status_code == 422
    )
    assert (
        client.patch("/api/tickets/28/status", content=b"{bad", headers=json_hdr).status_code == 422
    )

    # 8. Existing POST dialogue caller still maps connectivity errors to 503 (AC-1.4)
    with monkeypatch.context() as mp:
        mp.setattr(
            "nostromo_hq.collectors.tickets.urlopen",
            lambda _req, timeout=4.5: (_ for _ in ()).throw(TimeoutError("timeout")),
        )
        with pytest.raises(TicketsServiceError) as post_exc:
            post_ticket_dialogue(
                settings,
                "28",
                TicketDialogueMessageCreate(role="boss", content="Checking status"),
            )
        assert post_exc.value.status_code == 503


@pytest.mark.parametrize(
    "control_id",
    [
        "28\n",
        "\r\n28",
        "28\t",
        "\x0b28",
    ],
)
def test_qa_backend_rejects_leading_and_trailing_control_chars_in_ticket_id(
    control_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL Defect 4: Leading/trailing ASCII control bytes must return 422, not be stripped."""
    called = False

    def fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal called
        called = True
        raise AssertionError("Upstream request must not execute for control-char ticket ID")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", fail_if_called)
    with pytest.raises(TicketsServiceError) as exc_info:
        update_ticket_status(DashboardSettings(), control_id, TicketStatusUpdate(status="open"))
    assert exc_info.value.status_code == 422
    assert not called


# ---------------------------------------------------------------------------
# Shared Node DOM Mock Prelude for Frontend GÖDEL Probes
# ---------------------------------------------------------------------------

_NODE_DOM_PRELUDE = r"""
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
  get className() { return this._className; }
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
  get firstChild() { return this.children[0] || null; }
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
  scrollIntoView() {}
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const results = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (selector === "button" && child.tagName === "BUTTON") results.push(child);
        else if (selector.startsWith(".") && child.classList.contains(selector.slice(1))) {
          results.push(child);
        }
        walk(child);
      }
    };
    walk(this);
    return results;
  }
  closest() { return null; }
  getBoundingClientRect() {
    return { top: 0, left: 0, right: 120, bottom: 36, width: 120, height: 36 };
  }
}

function makeTicket(id, key, status, title) {
  return {
    id,
    ticket_key: key,
    project: "nostromo-hq",
    type: "feature",
    title,
    description: `Description for ${key}`,
    status,
    branch: `feat/${key}`,
    commit_hash: null,
    created_at: "2026-12-10T01:00:00Z",
    updated_at: "2026-12-10T02:00:00Z",
    context: [],
  };
}

function makeDashboard(tickets, runs, maxCrews = 2) {
  return {
    generated_at: "2026-12-10T04:00:00Z",
    git_commit: "d9732f4",
    metrics: { status: "ok", source: "test" },
    workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
    telemetry: { status: "ok", telemetry_file: "/tmp/r.jsonl", runs: [] },
    workloads: { status: "ok", user: "agent", processes: [], containers: [] },
    agents: { status: "ok", agents: [] },
    tickets,
    crew: {
      status: "ok",
      error: null,
      active_projects: [],
      max_concurrent_crews: maxCrews,
      runs,
    },
  };
}

function buildOverview(ticketsById) {
  const list = Object.values(ticketsById).map(({ context, ...s }) => ({ ...s }));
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

function createHarness({ includeReopenBtn = true, innerWidth = 1440, innerHeight = 900 } = {}) {
  const byId = Object.create(null);
  function register(id, tag = "div", cls = "") {
    const node = new MockElement(tag, id);
    if (cls) node.className = cls;
    byId[id] = node;
    return node;
  }

  const baseNodes = [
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
  ];
  if (includeReopenBtn) {
    baseNodes.push(["boss-reopen-ticket-btn", "button", "btn-secondary hidden"]);
  }
  baseNodes.forEach(([id, tag, cls]) => register(id, tag, cls));

  const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
    const b = register(`tab-${t}`, "button", "tab-btn");
    b.dataset.tab = t;
    return b;
  });

  const documentMock = {
    activeElement: null,
    body: new MockElement("body"),
    documentElement: new MockElement("html"),
    getElementById(id) { return byId[id] || null; },
    querySelector() { return null; },
    querySelectorAll(sel) {
      if (sel === ".tab-btn[data-tab]") return tabButtons;
      return [];
    },
    createElement(tag) { return new MockElement(tag); },
    createDocumentFragment() { return new MockElement("#FRAGMENT"); },
    createTextNode(text) {
      const n = new MockElement("#TEXT");
      n.textContent = text;
      return n;
    },
    addEventListener() {},
  };
  global.documentMock = documentMock;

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

  function makeSandbox(fetchMock) {
    const sandbox = {
      window: {
        innerWidth,
        innerHeight,
        scrollY: 0,
        scrollTo() {},
        location: { hash: "#boss", pathname: "/", search: "" },
        history: { replaceState() {} },
        addEventListener() {},
        setTimeout: mockSetTimeout,
        clearTimeout: mockClearTimeout,
        setInterval() { return 1; },
        clearInterval() {},
        requestAnimationFrame(fn) { fn(); },
        matchMedia(q) {
          const isMobile = q.includes("max-width") && innerWidth <= 900;
          return { matches: isMobile, addEventListener() {} };
        },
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
    return sandbox;
  }

  async function flush() {
    for (let i = 0; i < 10; i += 1) {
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

  return {
    byId,
    documentMock,
    activeTimers,
    runScheduledTimers,
    makeSandbox,
    flush,
    getTicketCardByKey,
    getStatusFilterButton,
  };
}
"""


# ---------------------------------------------------------------------------
# Frontend GÖDEL Probes (Passing Invariants)
# ---------------------------------------------------------------------------


def test_qa_node_dom_legacy_dom_missing_ts_start_crew_cancel_mobile_and_error_switch(
    tmp_path: Path,
) -> None:
    """Probes 2..6 (GÖDEL): Legacy DOM null-guards, missing-ts clear, Start Crew cancel, mobile."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  // Part A: Legacy DOM WITHOUT #boss-reopen-ticket-btn must never throw
  {
    const h = createHarness({ includeReopenBtn: false });
    const ticketsById = { 1: makeTicket(1, "TKT-0001", "blocked", "Blocked legacy") };
    const fetchMock = async (url) => {
      if (String(url).startsWith("/api/dashboard")) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), []); },
        };
      }
      if (String(url) === "/api/tickets/1") {
        return { ok: true, status: 200, async json() { return ticketsById[1]; } };
      }
      return { ok: true, status: 200, async json() { return {}; } };
    };
    vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
    await h.flush();
    assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0001");
  }

  // Part B: Missing finished_at, mid-flight 502 isolation, Start Crew cancel, mobile detail stay
  {
    const h = createHarness({ includeReopenBtn: true, innerWidth: 390, innerHeight: 844 });
    const ticketsById = {
      1: makeTicket(1, "TKT-0001", "blocked", "Blocked missing ts"),
      2: makeTicket(2, "TKT-0002", "blocked", "Blocked fail switch"),
    };
    const crewRuns = [
      {
        ticket_id: 1,
        ticket_key: "TKT-0001",
        project: "nostromo-hq",
        status: "failed",
        pid: 5501,
        exit_code: 2,
        started_at: null,
        finished_at: null,
        log_file: "/tmp/tkt1-missing-ts.log",
        log_tail: "Aborted",
        current_stage: "DEV-C1",
        friction_summary: "Aborted with missing timestamps",
        failure_reason: "Aborted",
        stage_history: [
          { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
        ],
        active_roles: [],
      },
    ];
    let resolveSlowErrorPatch2 = null;

    const fetchMock = async (url, opts = {}) => {
      const p = String(url);
      const m = String(opts.method || "GET").toUpperCase();
      if (p.startsWith("/api/dashboard")) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
        };
      }
      if (p === "/api/tickets" && m === "GET") {
        return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
      }
      if (p === "/api/tickets/2/status" && m === "PATCH") {
        return new Promise((resolve) => {
          resolveSlowErrorPatch2 = () =>
            resolve({
              ok: false,
              status: 502,
              async json() { return { detail: "Upstream 502 for TKT-0002" }; },
            });
        });
      }
      if (p === "/api/tickets/1/status" && m === "PATCH") {
        const updated = { ...ticketsById[1], status: "open", updated_at: "2026-12-10T02:00:00Z" };
        ticketsById[1] = updated;
        return { ok: true, status: 200, async json() { return updated; } };
      }
      if (p === "/api/tickets/1/start-crew" && m === "POST") {
        return {
          ok: true,
          status: 202,
          async json() {
            return {
              ticket_id: 1,
              ticket_key: "TKT-0001",
              project: "nostromo-hq",
              status: "running",
              pid: 8801,
              started_at: "2026-12-10T04:10:00Z",
              log_file: "/tmp/new-1.log",
              log_tail: "Starting",
              stage_history: [],
              active_roles: ["boss"],
            };
          },
        };
      }
      const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
      if (tm && m === "GET") {
        return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
      }
      return { ok: true, status: 200, async json() { return {}; } };
    };

    vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
    await h.flush();

    // Filter to Blocked and drill into TKT-0002 on mobile (390x844)
    h.getStatusFilterButton("blocked").click();
    h.getTicketCardByKey("TKT-0002").click();
    await h.flush();
    assert.strictEqual(h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"), "detail");

    // Start reopening TKT-0002, then switch to TKT-0001 BEFORE TKT-0002 fails with 502
    h.byId["boss-reopen-ticket-btn"].click();
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].textContent, "Reopening…");
    h.getTicketCardByKey("TKT-0001").click();
    await h.flush();
    resolveSlowErrorPatch2();
    await h.flush();

    // TKT-0001 must NOT receive TKT-0002's 502 error notice
    assert.strictEqual(h.byId["boss-ticket-key"].textContent, "TKT-0001");
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("hidden"), true);
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].disabled, false);

    // Reopen TKT-0001 (missing started_at/finished_at on failed run)
    h.byId["boss-reopen-ticket-btn"].click();
    await h.flush();
    assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
    assert.strictEqual(
      h.byId["boss-crew-friction"].classList.contains("hidden"),
      true,
      "Missing-timestamp failure cleared"
    );
    assert.strictEqual(h.byId["boss-crew-status-badge"].textContent, "Ready");
    assert.strictEqual(
      h.byId["boss-tickets-panel"].getAttribute("data-mobile-view"),
      "detail",
      "Mobile stays in detail view"
    );
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-ok"), true);

    // Start Crew BEFORE 4.5s timer expires cancels reopen timer so launch notice is NOT wiped
    assert.strictEqual(h.activeTimers.size > 0, true);
    h.byId["boss-start-crew-btn"].click();
    await h.flush();
    assert.strictEqual(h.activeTimers.size, 0, "Start Crew cancelled pending reopen notice timer");
    assert.ok(h.byId["boss-crew-notice"].textContent.includes("Launched nostromo-crew"));
    h.runScheduledTimers(0);
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("hidden"), false);

    // Returning to TKT-0002 shows its isolated 502 error notice and enabled retry button
    h.getTicketCardByKey("TKT-0002").click();
    await h.flush();
    assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-danger"), true);
    assert.ok(h.byId["boss-crew-notice"].textContent.includes("Upstream 502 for TKT-0002"));
    assert.strictEqual(h.byId["boss-reopen-ticket-btn"].disabled, false);
  }

  console.log("QA_PASSING_PROBES_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_passing_probes.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "QA_PASSING_PROBES_OK" in proc.stdout


# ---------------------------------------------------------------------------
# Frontend GÖDEL Regression Tests (Exposing Defects 1, 2, 3)
# ---------------------------------------------------------------------------


def test_qa_godel_defect1_stale_inflight_ticket_detail_must_not_revert_reopened_ticket(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 1: Pre-reopen GET /api/tickets/{id} must not revert Open -> Blocked."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked ticket racing with auto-refresh"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "failed",
      pid: 4101,
      exit_code: 2,
      started_at: "2026-12-10T01:50:00Z",
      finished_at: "2026-12-10T02:00:00Z",
      log_file: "/tmp/tkt1.log",
      log_tail: "MERGE-CONFLICT",
      current_stage: "MERGE-CONFLICT",
      friction_summary: "Merge conflict on app.js",
      failure_reason: "Merge conflict on app.js",
      stage_history: [
        { stage: "DEV-C1", role: "dev", step: "dev", cycle: 1, status: "failed" },
      ],
      active_roles: [],
    },
  ];
  let holdNextDetailGet = false;
  let resolveStaleDetailGet = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const m = String(opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
      };
    }
    if (p === "/api/tickets" && m === "GET") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    if (p === "/api/tickets/1" && m === "GET") {
      const snapshot = { ...ticketsById[1] };
      if (holdNextDetailGet) {
        holdNextDetailGet = false;
        return new Promise((resolve) => {
          resolveStaleDetailGet = () =>
            resolve({ ok: true, status: 200, async json() { return snapshot; } });
        });
      }
      return { ok: true, status: 200, async json() { return snapshot; } };
    }
    if (p === "/api/tickets/1/status" && m === "PATCH") {
      const updated = {
        ...ticketsById[1],
        status: "open",
        updated_at: "2026-12-10T02:00:00Z",
        context: [
          {
            id: 10,
            ticket_id: 1,
            role: "system",
            kind: "status_change",
            content: "Status changed from blocked to open",
            artifact_path: null,
            created_at: "2026-12-10T02:00:00Z",
          },
        ],
      };
      ticketsById[1] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  // Background refresh starts GET /api/tickets/1 capturing pre-reopen Blocked state
  holdNextDetailGet = true;
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.strictEqual(typeof resolveStaleDetailGet, "function");

  // User clicks Reopen Ticket while stale GET is in flight; PATCH succeeds
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"), true);
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), true);

  // Stale pre-reopen GET /api/tickets/1 resolves late with status: "blocked"
  resolveStaleDetailGet();
  await h.flush();

  // Invariant: UI must NOT revert to Blocked or re-show conflict banner / Reopen Ticket
  assert.strictEqual(
    h.byId["boss-ticket-status"].textContent,
    "Open",
    "Stale GET must not revert status back to Blocked"
  );
  assert.strictEqual(
    h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"),
    true,
    "Stale GET must not re-show Reopen Ticket"
  );
  assert.strictEqual(
    h.byId["boss-crew-friction"].classList.contains("hidden"),
    true,
    "Stale GET must not re-show conflict banner"
  );
  console.log("DEFECT1_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect1.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT1_FIXED" in proc.stdout


def test_qa_godel_defect2_out_of_order_overview_refresh_must_not_revert_reopen_counts(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 2: Slow GET /api/tickets from Reopen A must not revert Reopen B counts."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked A"),
    2: makeTicket(2, "TKT-0002", "blocked", "Blocked B"),
  };
  let resolveSlowOverview1 = null;
  let overviewCalls = 0;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const m = String(opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), []); },
      };
    }
    if (p === "/api/tickets" && m === "GET") {
      overviewCalls += 1;
      const snapshot = buildOverview(ticketsById);
      if (overviewCalls === 1) {
        return new Promise((resolve) => {
          resolveSlowOverview1 = () =>
            resolve({ ok: true, status: 200, async json() { return snapshot; } });
        });
      }
      return { ok: true, status: 200, async json() { return snapshot; } };
    }
    const sm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (sm && m === "PATCH") {
      const id = sm[1];
      const updated = { ...ticketsById[id], status: "open", updated_at: "2026-12-10T04:10:00Z" };
      ticketsById[id] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm && m === "GET") {
      return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  // Reopen TKT-0001 -> triggers slow GET /api/tickets #1 (snapshot still has TKT-0002 blocked)
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(typeof resolveSlowOverview1, "function");

  // Switch to TKT-0002 and reopen it -> fast GET /api/tickets #2 (Blocked 0, Open 2)
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (2)");

  // Now stale GET /api/tickets #1 resolves out of order
  resolveSlowOverview1();
  await h.flush();

  assert.strictEqual(
    h.getStatusFilterButton("blocked").textContent,
    "Blocked (0)",
    "Out-of-order overview must not revert Blocked count"
  );
  assert.strictEqual(
    h.getStatusFilterButton("open").textContent,
    "Open (2)",
    "Out-of-order overview must not revert Open count"
  );
  console.log("DEFECT2_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect2.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT2_FIXED" in proc.stdout


def test_qa_godel_defect3_reopen_button_clears_stale_disabled_aria_label(
    tmp_path: Path,
) -> None:
    """GÖDEL Defect 3: Enabled Reopen Ticket must not retain stale active-run aria-label."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked running"),
    2: makeTicket(2, "TKT-0002", "blocked", "Blocked idle"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "running",
      pid: 9101,
      started_at: "2026-12-10T04:00:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
  ];

  const fetchMock = async (url) => {
    const p = String(url);
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
      };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  const btn = h.byId["boss-reopen-ticket-btn"];
  // TKT-0001 has active running crew -> disabled with explanatory aria-label
  assert.strictEqual(btn.disabled, true);
  assert.ok(
    (btn.getAttribute("aria-label") || "").includes("disabled while a crew run is active")
  );

  // Switch to idle Blocked ticket TKT-0002 -> enabled button must clear stale aria-label
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();
  assert.strictEqual(btn.disabled, false);
  assert.strictEqual(
    btn.hasAttribute("aria-label"),
    false,
    `Enabled Reopen Ticket button leaked stale aria-label: ${btn.getAttribute("aria-label")}`
  );
  console.log("DEFECT3_FIXED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_defect3.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "DEFECT3_FIXED" in proc.stdout


def test_qa_godel_c2_refresh_dashboard_stale_overview_must_not_revert_reopen(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe A: Slow /api/dashboard started before reopen must not revert counts,
    while a subsequent /api/dashboard started after reopen still applies fresh server truth."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked conflict ticket"),
  };
  const crewRuns = [
    {
      ticket_id: 1,
      ticket_key: "TKT-0001",
      project: "nostromo-hq",
      status: "failed",
      exit_code: 2,
      started_at: "2026-12-10T04:00:00Z",
      finished_at: "2026-12-10T04:10:00Z",
      failure_reason: "merge_conflict",
      friction_summary: "MERGE-CONFLICT in app.js",
      active_roles: [],
      stage_history: [{ role: "boss", status: "failed" }],
    },
  ];

  let dashboardCall = 0;
  let resolveStaleDashboard = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const method = (opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      dashboardCall += 1;
      if (dashboardCall === 1) {
        return {
          ok: true,
          status: 200,
          async json() { return makeDashboard(buildOverview(ticketsById), crewRuns); },
        };
      }
      if (dashboardCall === 2) {
        // Stale snapshot captured BEFORE reopen, resolved AFTER reopen settles.
        const staleOverview = buildOverview(ticketsById);
        return new Promise((resolve) => {
          resolveStaleDashboard = () =>
            resolve({
              ok: true,
              status: 200,
              async json() { return makeDashboard(staleOverview, crewRuns); },
            });
        });
      }
      // Subsequent fresh dashboard poll AFTER reopen includes a newly created Ticket 2.
      const freshOverview = buildOverview({
        ...ticketsById,
        2: makeTicket(2, "TKT-0002", "open", "Fresh server ticket"),
      });
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(freshOverview, crewRuns); },
      };
    }
    if (p === "/api/tickets") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    const pm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (pm && method === "PATCH") {
      const updated = {
        ...ticketsById[pm[1]],
        status: "open",
        updated_at: "2026-12-10T04:10:00Z",
      };
      ticketsById[pm[1]] = updated;
      return { ok: true, status: 200, async json() { return updated; } };
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (1)");
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), false);

  // Trigger a slow /api/dashboard refresh BEFORE clicking Reopen Ticket.
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.ok(resolveStaleDashboard, "Second /api/dashboard call must be in flight");

  // Reopen TKT-0001 while stale /api/dashboard is pending.
  h.byId["boss-reopen-ticket-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("blocked").textContent, "Blocked (0)");
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (1)");
  assert.strictEqual(h.byId["boss-ticket-status"].textContent, "Open");
  assert.strictEqual(h.byId["boss-crew-friction"].classList.contains("hidden"), true);
  assert.strictEqual(h.byId["boss-crew-notice"].classList.contains("alert-ok"), true);

  // Now resolve the stale /api/dashboard response.
  resolveStaleDashboard();
  await h.flush();

  assert.strictEqual(
    h.getStatusFilterButton("blocked").textContent,
    "Blocked (0)",
    "Stale /api/dashboard must not revert Blocked count"
  );
  assert.strictEqual(
    h.getStatusFilterButton("open").textContent,
    "Open (1)",
    "Stale /api/dashboard must not revert Open count"
  );
  assert.strictEqual(
    h.byId["boss-ticket-status"].textContent,
    "Open",
    "Stale /api/dashboard must not revert ticket detail status"
  );
  assert.strictEqual(
    h.byId["boss-reopen-ticket-btn"].classList.contains("hidden"),
    true,
    "Reopen button must remain hidden after stale /api/dashboard"
  );
  assert.strictEqual(
    h.byId["boss-crew-friction"].classList.contains("hidden"),
    true,
    "Suppressed pre-reopen conflict banner must stay cleared after stale /api/dashboard"
  );
  assert.strictEqual(
    h.byId["boss-crew-notice"].classList.contains("alert-ok"),
    true,
    "Reopen confirmation banner must remain intact"
  );

  // A subsequent fresh /api/dashboard refresh MUST still apply normally (no lockout).
  h.byId["refresh-btn"].click();
  await h.flush();
  assert.strictEqual(h.getStatusFilterButton("open").textContent, "Open (2)");
  assert.strictEqual(h.getStatusFilterButton("").textContent, "All (2)");
  console.log("C2_PROBE_A_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_c2_probe_a.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "C2_PROBE_A_OK" in proc.stdout


def test_qa_godel_c2_focus_migration_non_stealing_and_busy_slot_fallback(
    tmp_path: Path,
) -> None:
    """Cycle 2 GÖDEL Probe B: Focus migration must not steal focus moved mid-flight,
    and falls back to #boss-crew-skip-ui when Start Crew is disabled (slots busy)."""
    script = (
        _NODE_DOM_PRELUDE
        + r"""
(async () => {
  const h = createHarness();
  const ticketsById = {
    1: makeTicket(1, "TKT-0001", "blocked", "Blocked ticket A"),
    2: makeTicket(2, "TKT-0002", "done", "Done ticket B"),
  };
  let crewRuns = [];
  let resolvePatch = null;

  const fetchMock = async (url, opts = {}) => {
    const p = String(url);
    const method = (opts.method || "GET").toUpperCase();
    if (p.startsWith("/api/dashboard")) {
      return {
        ok: true,
        status: 200,
        async json() { return makeDashboard(buildOverview(ticketsById), crewRuns, 2); },
      };
    }
    if (p === "/api/tickets") {
      return { ok: true, status: 200, async json() { return buildOverview(ticketsById); } };
    }
    const pm = /^\/api\/tickets\/(\d+)\/status$/.exec(p);
    if (pm && method === "PATCH") {
      const id = pm[1];
      return new Promise((resolve) => {
        resolvePatch = () => {
          const updated = {
            ...ticketsById[id],
            status: "open",
            updated_at: "2026-12-10T05:00:00Z",
          };
          ticketsById[id] = updated;
          resolve({ ok: true, status: 200, async json() { return updated; } });
        };
      });
    }
    const tm = /^\/api\/tickets\/(\d+)$/.exec(p);
    if (tm) return { ok: true, status: 200, async json() { return ticketsById[tm[1]]; } };
    return { ok: true, status: 200, async json() { return {}; } };
  };

  vm.runInNewContext(appJs, h.makeSandbox(fetchMock));
  await h.flush();

  const reopenBtn = h.byId["boss-reopen-ticket-btn"];
  const startBtn = h.byId["boss-start-crew-btn"];
  const skipUi = h.byId["boss-crew-skip-ui"];
  const dialogueInput = h.byId["boss-dialogue-input"];

  // Part 1: User focuses & clicks Reopen Ticket, Chromium blurs to body, then user
  // intentionally focuses the dialogue composer mid-flight -> MUST NOT steal focus.
  reopenBtn.focus();
  reopenBtn.click();
  global.documentMock.activeElement = global.documentMock.body;
  dialogueInput.focus();
  assert.strictEqual(global.documentMock.activeElement, dialogueInput);
  resolvePatch();
  await h.flush();
  assert.strictEqual(
    global.documentMock.activeElement,
    dialogueInput,
    "Reopen settlement must not steal focus moved elsewhere mid-flight"
  );

  // Part 2: All 2/2 crew slots busy on OTHER tickets -> Start Crew disabled ("All Crews Busy").
  // Reopening Done TKT-0002 with Chromium blur-to-body must migrate focus to #boss-crew-skip-ui.
  crewRuns = [
    {
      ticket_id: 91,
      ticket_key: "TKT-0091",
      project: "nostromo-hq",
      status: "running",
      pid: 7001,
      started_at: "2026-12-10T04:50:00Z",
      active_roles: ["dev"],
      stage_history: [],
    },
    {
      ticket_id: 92,
      ticket_key: "TKT-0092",
      project: "nostromo-hq",
      status: "running",
      pid: 7002,
      started_at: "2026-12-10T04:51:00Z",
      active_roles: ["qa"],
      stage_history: [],
    },
  ];
  h.byId["refresh-btn"].click();
  await h.flush();
  h.getTicketCardByKey("TKT-0002").click();
  await h.flush();

  assert.strictEqual(
    reopenBtn.disabled,
    false,
    "Reopen stays enabled when slots busy on other tickets"
  );
  reopenBtn.focus();
  reopenBtn.click();
  global.documentMock.activeElement = global.documentMock.body;
  resolvePatch();
  await h.flush();

  assert.strictEqual(startBtn.disabled, true, "Start Crew remains disabled while all slots busy");
  assert.strictEqual(
    global.documentMock.activeElement,
    skipUi,
    "When Start Crew is disabled, focus must fall back to #boss-crew-skip-ui instead of body"
  );
  console.log("C2_PROBE_B_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = _run_node_harness(tmp_path, "qa_c2_probe_b.js", script)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "C2_PROBE_B_OK" in proc.stdout


@pytest.mark.parametrize(
    ("encoded_id", "payload"),
    [
        ("28%0A", {"status": "open"}),
        ("%0D%0A28", {"status": "open"}),
        ("28%09", {"status": "open"}),
        ("28%0B", {"status": "open"}),
        ("28%7F", {"status": "open"}),
        ("%C2%A0", {"status": "open"}),
        ("TKT-0028", {"status": "OPEN"}),
        ("TKT-0028", {"status": "open", "force": True}),
    ],
)
def test_qa_godel_c2_http_encoded_control_chars_and_strict_schema_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    encoded_id: str,
    payload: dict[str, Any],
) -> None:
    """Cycle 2 GÖDEL Probe C: End-to-end HTTP PATCH rejects percent-encoded control chars,
    NBSP-only IDs, case-variant statuses, and extra keys with 422 before hitting upstream."""

    def _forbidden_request(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(f"Upstream request must not execute for ({encoded_id!r}, {payload!r})")

    monkeypatch.setattr("nostromo_hq.collectors.tickets._request_json", _forbidden_request)
    client = _make_client(tmp_path)
    resp = client.patch(f"/api/tickets/{encoded_id}/status", json=payload)
    assert resp.status_code == 422, (
        f"Expected 422 for {encoded_id!r}/{payload!r}, got {resp.status_code}"
    )
