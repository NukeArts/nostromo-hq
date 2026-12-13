"""Deterministic Node VM tests for Boss effort pills & Scheduling Advisor UI (TKT-0107)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    crew_state_dir = tmp_path / "crew-state"
    crew_state_dir.mkdir(exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=crew_state_dir,
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _find_node_binary() -> str:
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
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def test_boss_estimator_ui_card_pills_advisor_and_idempotent_overnight_sync(
    tmp_path: Path,
) -> None:
    """Runs bundled app.js in Node VM to verify card pills, tooltips, advisor bar, and CTA sync."""
    app = create_app(settings=_make_settings(tmp_path))
    with TestClient(app) as client:
        bundled_js = client.get("/static/app.js").text

    probe_js = r"""
const __results = {};
(async () => {
  const nightlyEst = {
    complexity: "high",
    est_minutes_min: 30,
    est_minutes_max: 40,
    est_label: "~35m",
    human_benefit: "low",
    recommend_overnight: true,
    recommendation_label: "Overnight",
    recommendation_reason: "Internal refactor scope (~35m) with low immediate UI-testing benefit.",
    calibration_source: "telemetry",
    sample_count: 12,
  };
  const daytimeEst = {
    complexity: "low",
    est_minutes_min: 10,
    est_minutes_max: 16,
    est_label: "~13m",
    human_benefit: "high",
    recommend_overnight: false,
    recommendation_label: "Daytime",
    recommendation_reason: "High immediate interactive/UI testing value (~13m).",
    calibration_source: "default",
    sample_count: 0,
  };

  const t1 = {
    id: 1, ticket_key: "TKT-0101", project: "nostromo-hq", type: "refactor",
    title: "Refactor collectors", description: "Split monolith.", status: "open",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: nightlyEst, context: [],
  };
  const t2 = {
    id: 2, ticket_key: "TKT-0102", project: "nostromo-hq", type: "bug",
    title: "Fix tooltip", description: "UI tooltip.", status: "open",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: daytimeEst, context: [],
  };
  const t3 = {
    id: 3, ticket_key: "TKT-0103", project: "nostromo-hq", type: "task",
    title: "Done ticket", description: "", status: "done",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: nightlyEst, context: [],
  };
  const t4 = {
    id: 4, ticket_key: "TKT-0104", project: "nostromo-hq", type: "task",
    title: "Null estimate ticket", description: "", status: "open",
    priority: 0, overnight: false, branch: null, commit_hash: null,
    created_at: "2026-12-13T00:00:00Z", updated_at: "2026-12-13T00:00:00Z",
    estimate: null, context: [],
  };

  state.latestTickets = {
    status: "ok", total: 4, by_status: { open: 3, done: 1 },
    projects: ["nostromo-hq"], tickets: [t1, t2, t3, t4],
  };
  renderBossTicketList(state.latestTickets);

  const cards = els.bossTicketList.children;
  const findByClass = (root, cls) => {
    const out = [];
    const walk = (n) => {
      if (!n) return;
      if (n.classList && n.classList.contains(cls)) out.push(n);
      for (const c of (n.children || [])) walk(c);
    };
    walk(root);
    return out;
  };

  const pill1 = findByClass(cards[0], "boss-ticket-estimate-pill")[0];
  const pill2 = findByClass(cards[1], "boss-ticket-estimate-pill")[0];
  const pill3 = findByClass(cards[2], "boss-ticket-estimate-pill")[0];
  const pill4 = findByClass(cards[3], "boss-ticket-estimate-pill")[0];

  __results.pill1Text = pill1 ? pill1.textContent : null;
  __results.pill1NightlyClass = Boolean(pill1 && pill1.classList.contains("is-nightly-rec"));
  __results.pill1Tooltip = pill1 ? pill1.getAttribute("data-tooltip") : null;
  __results.pill1TitleAttr = pill1 ? pill1.getAttribute("title") : null;
  __results.pill2Text = pill2 ? pill2.textContent : null;
  __results.pill2NightlyClass = Boolean(pill2 && pill2.classList.contains("is-nightly-rec"));
  __results.pill3Present = Boolean(pill3);
  __results.pill4Present = Boolean(pill4);

  // Select nightly-recommended ticket in detail view
  state.selectedBossTicketId = t1.id;
  state.selectedBossTicketDetail = t1;
  renderBossTicketDetail(t1);
  const advisor = document.getElementById("boss-effort-advisor");
  __results.advisorVisibleOpen = !advisor.classList.contains("hidden");
  __results.advisorNightlyBorder = advisor.classList.contains("is-nightly-rec");
  __results.advisorTextOpen = advisor.textContent;
  const moveBtn = findByClass(advisor, "boss-effort-advisor-btn")[0];
  __results.moveBtnClass = moveBtn ? moveBtn.className : null;
  __results.moveBtnText = moveBtn ? moveBtn.textContent : null;
  const calEl = findByClass(advisor, "boss-effort-advisor-calibration")[0];
  __results.calTabIndex = calEl ? calEl.getAttribute("tabindex") : null;
  __results.calText = calEl ? calEl.textContent : null;

  // Test rapid double-click idempotency on Move to Overnight
  let resolveFetch = null;
  let serverOvernight = false;
  const fetchCalls = [];
  globalThis.fetch = (url, opts) => {
    const urlStr = String(url);
    fetchCalls.push({ url: urlStr, method: opts && opts.method });
    if (urlStr.endsWith("/overnight")) {
      return new Promise((resolve) => {
        resolveFetch = () => {
          serverOvernight = true;
          resolve({
            ok: true,
            status: 200,
            json: async () => ({ ...t1, overnight: true }),
          });
        };
      });
    }
    if (urlStr.endsWith("/overnight/remove")) {
      serverOvernight = false;
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ ...t1, overnight: false }),
      });
    }
    if (urlStr.includes("/api/dashboard")) {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({
          tickets: {
            status: "ok",
            total: 4,
            by_status: { open: 3, done: 1 },
            projects: ["nostromo-hq"],
            tickets: [{ ...t1, overnight: serverOvernight }, t2, t3, t4],
          },
        }),
      });
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
  };

  // Fire two rapid clicks before first fetch resolves
  moveBtn.dispatchClick();
  moveBtn.dispatchClick();
  __results.fetchCallsDuringInFlight = fetchCalls.length;
  __results.overnightBtnDisabledInFlight = Boolean(els.bossOvernightTicketBtn.disabled);
  const busyAdvisorBtn = findByClass(advisor, "boss-effort-advisor-btn")[0];
  __results.advisorBtnDisabledInFlight = Boolean(busyAdvisorBtn && busyAdvisorBtn.disabled);
  __results.advisorBtnTextInFlight = busyAdvisorBtn ? busyAdvisorBtn.textContent : null;

  resolveFetch();
  await new Promise((r) => setTimeout(r, 20));

  __results.afterMoveAdvisorText = advisor.textContent;
  __results.afterMoveNightlyBorder = advisor.classList.contains("is-nightly-rec");
  __results.afterMoveOvernightBtnText = els.bossOvernightTicketBtn.textContent;
  const firstCard = els.bossTicketList.children[0];
  const updatedPill1 = findByClass(firstCard, "boss-ticket-estimate-pill")[0];
  const updatedNightTag1 = findByClass(firstCard, "boss-ticket-overnight-tag")[0];
  __results.afterMoveCardPillText = updatedPill1 ? updatedPill1.textContent : null;
  __results.afterMoveCardPillNightlyClass = Boolean(
    updatedPill1 && updatedPill1.classList.contains("is-nightly-rec")
  );
  __results.afterMoveCardHasOvernightTag = Boolean(updatedNightTag1);

  // Reverse via Remove Overnight
  els.bossOvernightTicketBtn.dispatchClick();
  await new Promise((r) => setTimeout(r, 20));
  __results.afterRemoveMoveBtnPresent = Boolean(findByClass(advisor, "boss-effort-advisor-btn")[0]);
  __results.afterRemoveOvernightBtnText = els.bossOvernightTicketBtn.textContent;
  const revertedPill1 = findByClass(els.bossTicketList.children[0], "boss-ticket-estimate-pill")[0];
  __results.afterRemoveCardPillText = revertedPill1 ? revertedPill1.textContent : null;

  // Done ticket hides advisor bar
  state.selectedBossTicketId = t3.id;
  state.selectedBossTicketDetail = t3;
  renderBossTicketDetail(t3);
  __results.advisorHiddenDone = advisor.classList.contains("hidden");

  // Null estimate hides advisor bar
  state.selectedBossTicketId = t4.id;
  state.selectedBossTicketDetail = t4;
  renderBossTicketDetail(t4);
  __results.advisorHiddenNullEstimate = advisor.classList.contains("hidden");

  // Null detail hides advisor bar
  renderBossTicketDetail(null);
  __results.advisorHiddenNullDetail = advisor.classList.contains("hidden");

  console.log(JSON.stringify(__results));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""
    closing_idx = bundled_js.rfind("})();")
    assert closing_idx != -1
    instrumented_js = bundled_js[:closing_idx] + "\n" + probe_js + "\n})();\n"

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(0, "utf8");

function makeNode(tag, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    type: "",
    value: "",
    disabled: false,
    hidden: false,
    checked: false,
    open: false,
    scrollTop: 0,
    scrollLeft: 0,
    scrollHeight: 100,
    clientHeight: 100,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) classes.add(tok);
    },
    classList: {
      add(...xs) { for (const x of xs) if (x) classes.add(x); },
      remove(...xs) { for (const x of xs) classes.delete(x); },
      toggle(x, force) {
        if (force === undefined) {
          if (classes.has(x)) { classes.delete(x); return false; }
          classes.add(x); return true;
        }
        if (force) classes.add(x); else classes.delete(x);
        return Boolean(force);
      },
      contains(x) { return classes.has(x); },
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join(" ");
    },
    set textContent(v) { this.children = []; this._text = String(v ?? ""); },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (!child) return child;
      if (child.__isFrag) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      return child;
    },
    replaceChildren(...nodes) {
      this.children = [];
      this._text = "";
      for (const n of nodes) if (n) this.appendChild(n);
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatchClick() {
      for (const fn of (listeners.get("click") || [])) {
        fn({ preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this });
      }
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 100, bottom: 20, width: 100, height: 20 };
    },
  };
  return node;
}

const byId = new Map();
for (const [id, tag] of [
  ["boss-ticket-list", "div"],
  ["boss-tickets-status-bar", "div"],
  ["boss-ticket-list-disclosure", "div"],
  ["boss-dialogue-detail", "div"],
  ["boss-dialogue-empty", "div"],
  ["boss-dialogue-error", "div"],
  ["boss-effort-advisor", "div"],
  ["boss-overnight-ticket-btn", "button"],
  ["boss-start-crew-btn", "button"],
  ["boss-crew-status-badge", "span"],
  ["boss-ticket-key", "span"],
  ["boss-ticket-project", "span"],
  ["boss-ticket-type", "span"],
  ["boss-ticket-status", "span"],
  ["boss-ticket-title", "h3"],
  ["boss-ticket-branch-row", "div"],
  ["boss-ticket-description", "div"],
  ["boss-ticket-description-actions", "div"],
  ["boss-dialogue-count", "span"],
  ["boss-dialogue-thread", "ol"],
  ["boss-dialogue-viewport", "div"],
]) {
  byId.set(id, makeNode(tag, id));
}

const doc = {
  body: makeNode("body"),
  documentElement: makeNode("html"),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeNode("div", id));
    return byId.get(id);
  },
  createElement(tag) { return makeNode(tag); },
  createTextNode(text) {
    const n = makeNode("#text");
    n.nodeType = 3;
    n._text = String(text ?? "");
    return n;
  },
  createDocumentFragment() {
    return {
      __isFrag: true,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
};

const win = {
  document: doc,
  location: {
    hash: "#boss",
    origin: "http://127.0.0.1:8080",
    hostname: "127.0.0.1",
    protocol: "http:",
  },
  history: { replaceState() {}, pushState() {}, state: null },
  innerWidth: 1440,
  innerHeight: 900,
  addEventListener() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem() { return null; }, setItem() {} },
  fetch: () => Promise.resolve({ ok: false, status: 503, json: async () => ({}) }),
  setTimeout,
  clearTimeout,
  setInterval: () => 0,
  clearInterval() {},
  requestAnimationFrame: (fn) => setTimeout(fn, 0),
};

const ctx = vm.createContext({
  window: win,
  document: doc,
  localStorage: win.localStorage,
  navigator: { userAgent: "node-vm" },
  Element: Object,
  HTMLElement: Object,
  Node: Object,
  console,
  setTimeout,
  clearTimeout,
  setInterval: win.setInterval,
  clearInterval: win.clearInterval,
  requestAnimationFrame: win.requestAnimationFrame,
  URLSearchParams,
  fetch: win.fetch,
  process,
});
ctx.globalThis = ctx;

vm.runInContext(code, ctx, { timeout: 5000 });
"""
    node_bin = _find_node_binary()
    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=instrumented_js,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    data = json.loads(lines[-1])

    # Card pills (AC-4 / DES-1 / DES-2)
    assert data["pill1Text"] == "~35m · 🌙 Nightly?"
    assert data["pill1NightlyClass"] is True
    assert data["pill1TitleAttr"] is None
    for expected_line in (
        "Complexity: High",
        "Est. Time: ~35m (30–40m)",
        "Human Benefit: Low",
        "Recommendation: Overnight",
        "Rationale:",
        "Calibration: Telemetry · n=12",
    ):
        assert expected_line in data["pill1Tooltip"]
    assert data["pill2Text"] == "~13m"
    assert data["pill2NightlyClass"] is False
    assert data["pill3Present"] is False  # Done ticket
    assert data["pill4Present"] is False  # Null estimate

    # Detail advisor bar (AC-5 / DES-3)
    assert data["advisorVisibleOpen"] is True
    assert data["advisorNightlyBorder"] is True
    assert "Effort & Scheduling Advisor" in data["advisorTextOpen"]
    assert "High" in data["advisorTextOpen"]
    assert "~35m (30–40m)" in data["advisorTextOpen"]
    assert "Low" in data["advisorTextOpen"]
    assert "btn-secondary" in data["moveBtnClass"]
    assert "btn-primary" not in data["moveBtnClass"]
    assert data["moveBtnText"] == "Move to Overnight"
    assert data["calTabIndex"] == "0"
    assert data["calText"] == "Telemetry · n=12"

    # Double-click idempotency & reversible sync (AC-7 / DES-4)
    assert data["fetchCallsDuringInFlight"] == 1
    assert data["overnightBtnDisabledInFlight"] is True
    assert data["advisorBtnDisabledInFlight"] is True
    assert data["advisorBtnTextInFlight"] == "Moving…"

    assert "In Overnight Pool" in data["afterMoveAdvisorText"]
    assert data["afterMoveNightlyBorder"] is False
    assert data["afterMoveOvernightBtnText"] == "🌙 Remove Overnight"
    assert data["afterMoveCardPillText"] == "~35m"
    assert data["afterMoveCardPillNightlyClass"] is False
    assert data["afterMoveCardHasOvernightTag"] is True

    # Reverse via Remove Overnight
    assert data["afterRemoveMoveBtnPresent"] is True
    assert data["afterRemoveOvernightBtnText"] == "🌙 Overnight"
    assert data["afterRemoveCardPillText"] == "~35m · 🌙 Nightly?"

    # Hidden on done, null estimate, null detail
    assert data["advisorHiddenDone"] is True
    assert data["advisorHiddenNullEstimate"] is True
    assert data["advisorHiddenNullDetail"] is True
