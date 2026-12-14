"use strict";

const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const appJsPath = process.argv[2];
const code = fs.readFileSync(appJsPath, "utf8");

class FakeClassList {
  constructor(owner) {
    this.owner = owner;
    this.set = new Set();
  }
  add(...cls) {
    cls.forEach((c) => {
      if (c) this.set.add(c);
    });
    this._sync();
  }
  remove(...cls) {
    cls.forEach((c) => this.set.delete(c));
    this._sync();
  }
  toggle(c, force) {
    if (force === undefined) {
      if (this.set.has(c)) {
        this.set.delete(c);
        this._sync();
        return false;
      }
      this.set.add(c);
      this._sync();
      return true;
    }
    if (force) this.set.add(c);
    else this.set.delete(c);
    this._sync();
    return Boolean(force);
  }
  contains(c) {
    return this.set.has(c);
  }
  setFromString(str) {
    this.set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _sync() {
    this.owner._className = Array.from(this.set).join(" ");
  }
}

class FakeEl {
  constructor(tag, id = "") {
    this.tagName = String(tag || "div").toUpperCase();
    this.nodeType = 1;
    this.id = id;
    this._className = "";
    this.classList = new FakeClassList(this);
    this.attrs = {};
    this.dataset = {};
    this.children = [];
    this.parentNode = null;
    this._textContent = "";
    this.listeners = {};
    this.style = {};
    this.disabled = false;
    this.hidden = false;
    this.value = "";
    this.scrolledIntoView = false;
  }
  get className() {
    return this._className;
  }
  set className(v) {
    this._className = String(v || "");
    this.classList.setFromString(this._className);
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this._textContent = String(v ?? "");
    this.children = [];
  }
  get firstChild() {
    return this.children[0] || null;
  }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode && child.parentNode.children) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx >= 0) child.parentNode.children.splice(idx, 1);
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
  replaceChildren(...nodes) {
    this.children.forEach((c) => {
      c.parentNode = null;
    });
    this.children = [];
    this._textContent = "";
    for (const n of nodes) {
      if (n) this.appendChild(n);
    }
  }
  setAttribute(k, v) {
    const val = String(v);
    this.attrs[k] = val;
    if (k === "id") this.id = val;
    if (k === "class") this.className = val;
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = val;
    }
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
  addEventListener(ev, fn) {
    if (!this.listeners[ev]) this.listeners[ev] = [];
    this.listeners[ev].push(fn);
  }
  click() {
    if (this.disabled) return;
    for (const fn of this.listeners.click || []) fn({ target: this, preventDefault() {} });
  }
  scrollIntoView() {
    this.scrolledIntoView = true;
  }
  focus() {}
  querySelectorAll(sel) {
    const out = [];
    const match = (node) => {
      if (sel.startsWith("[") && sel.endsWith("]")) {
        const inner = sel.slice(1, -1);
        const eq = inner.indexOf("=");
        if (eq < 0) return node.hasAttribute(inner);
        const k = inner.slice(0, eq);
        const v = inner.slice(eq + 1).replace(/^"|"$/g, "");
        return node.getAttribute(k) === v;
      }
      if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
      return node.tagName.toLowerCase() === sel.toLowerCase();
    };
    const walk = (n) => {
      for (const c of n.children) {
        if (match(c)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
}

const byId = Object.create(null);
const rootDocEl = new FakeEl("html");
const bodyEl = new FakeEl("body");
rootDocEl.appendChild(bodyEl);

function ensureId(id, tag = "div") {
  if (!byId[id]) {
    const node = new FakeEl(tag, id);
    byId[id] = node;
    bodyEl.appendChild(node);
  }
  return byId[id];
}

for (const id of [
  "overview-active-crews",
  "overview-audit-loops-strip",
  "boss-audit-loops-meta",
  "boss-audit-loops-dot",
  "boss-audit-loops-title",
  "boss-audit-loops-summary",
  "boss-audit-loops-badge",
  "boss-audit-loops-toggle",
  "boss-audit-loops-body",
  "boss-audit-loops-list",
  "boss-audit-loops-stage",
  "boss-audit-loops-svg-frame",
  "boss-audit-loops-detail-bar",
  "boss-audit-loops-alert",
  "panel-tab-overview",
  "panel-tab-boss",
  "refresh-btn",
  "last-updated",
  "overall-health-badge",
  "filter-project",
  "filter-role",
  "filter-status",
  "filter-reset-btn",
]) {
  ensureId(id);
}

const fetchCalls = [];
let nextStopResolver = null;
let nextLoopsAfterStop = null;
const activeIntervalHandles = new Set();
let intervalSeq = 1;

const documentStub = {
  documentElement: rootDocEl,
  body: bodyEl,
  getElementById(id) {
    return byId[id] || ensureId(id);
  },
  createElement(tag) {
    return new FakeEl(tag);
  },
  createElementNS(_ns, tag) {
    return new FakeEl(tag);
  },
  createDocumentFragment() {
    return new FakeEl("fragment");
  },
  querySelectorAll(sel) {
    return bodyEl.querySelectorAll(sel);
  },
  querySelector(sel) {
    return bodyEl.querySelector(sel);
  },
  addEventListener() {},
};

const windowStub = {
  location: { hash: "", protocol: "http:", hostname: "localhost" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  innerWidth: 1440,
  innerHeight: 900,
  matchMedia() {
    return { matches: false };
  },
  addEventListener() {},
  setInterval() {
    const id = intervalSeq++;
    activeIntervalHandles.add(id);
    return id;
  },
  clearInterval(id) {
    activeIntervalHandles.delete(id);
  },
  localStorage: {
    getItem() {
      return null;
    },
    setItem() {},
  },
};

async function fakeFetch(url, opts = {}) {
  fetchCalls.push({ url, method: opts.method || "GET" });
  if (url.includes("/loop/stop")) {
    return new Promise((resolve) => {
      nextStopResolver = () =>
        resolve({
          ok: true,
          status: 200,
          async json() {
            return { running: false, phase: "stopped" };
          },
        });
    });
  }
  if (url === "/api/audit-loops") {
    return {
      ok: true,
      status: 200,
      async json() {
        return nextLoopsAfterStop;
      },
    };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const instrumented = code.replace(
  /\}\)\(\);\s*$/,
  `
  globalThis.__ALM_TEST__ = {
    state,
    els,
    renderAuditLoopsMeta,
    applyAuditLoopsSnapshot,
    bindAuditLoopsMetaEvents,
    buildAuditLoopMetaSvg,
    deriveAuditLoopNodeStates,
    openBossAuditLoopsMetaView,
    handleStopAuditLoopFromMeta,
    setNavigationMocks(mocks) {
      if (mocks.navigateToTicketKey) navigateToTicketKey = mocks.navigateToTicketKey;
      if (mocks.openProjectSecurityAuditReport) {
        openProjectSecurityAuditReport = mocks.openProjectSecurityAuditReport;
      }
      if (mocks.openProjectRefactorAuditReport) {
        openProjectRefactorAuditReport = mocks.openProjectRefactorAuditReport;
      }
      if (mocks.setActiveTab) setActiveTab = mocks.setActiveTab;
      if (mocks.refreshDashboard) refreshDashboard = mocks.refreshDashboard;
    },
  };
})();
`
);

const sandbox = {
  window: windowStub,
  document: documentStub,
  fetch: fakeFetch,
  console,
  setInterval: windowStub.setInterval,
  clearInterval: windowStub.clearInterval,
  setTimeout: () => 0,
  clearTimeout: () => {},
  URLSearchParams,
  Date,
  Math,
  Number,
  String,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  JSON,
  Error,
  Promise,
  encodeURIComponent,
};
sandbox.globalThis = sandbox;

vm.runInNewContext(instrumented, sandbox, { filename: "app.js" });
const api = sandbox.__ALM_TEST__;
assert(api, "Failed to mount __ALM_TEST__");

const navCalls = { tabs: [], tickets: [], secReports: [], refReports: [], refreshes: 0 };
api.setNavigationMocks({
  navigateToTicketKey: async (key) => {
    navCalls.tickets.push(key);
  },
  openProjectSecurityAuditReport: async (proj) => {
    navCalls.secReports.push(proj);
  },
  openProjectRefactorAuditReport: async (proj) => {
    navCalls.refReports.push(proj);
  },
  setActiveTab: (tab) => {
    api.state.activeTab = tab;
    navCalls.tabs.push(tab);
  },
  refreshDashboard: async () => {
    navCalls.refreshes += 1;
  },
});
api.bindAuditLoopsMetaEvents();

(async () => {
  // ---- DES-1: Calm Idle & Zero Bloat ----
  api.renderAuditLoopsMeta({ loops: [], active_count: 0, total_count: 0 });
  assert(byId["boss-audit-loops-meta"].classList.contains("is-empty"));
  assert(byId["boss-audit-loops-meta"].classList.contains("is-collapsed"));
  assert(byId["boss-audit-loops-body"].classList.contains("hidden"));
  assert.strictEqual(byId["boss-audit-loops-svg-frame"].children.length, 0);
  assert(byId["overview-audit-loops-strip"].classList.contains("hidden"));
  assert.strictEqual(byId["boss-audit-loops-summary"].textContent, "No active or recent audit loops");

  // ---- Historical Only: collapsed by default, remembers user toggle ----
  const histPayload = {
    active_count: 0,
    total_count: 1,
    loops: [
      {
        project: "alpha-web",
        loop_type: "refactor",
        running: false,
        phase: "clean",
        round: 2,
        max_rounds: 3,
        target_severity: "medium",
        bounce_count: 1,
        history: [
          { round: 1, counts: { high: 2, total: 2 }, matching_count: 2, ticket_keys: ["TKT-0101"] },
          { round: 2, counts: { total: 0 }, matching_count: 0, ticket_keys: [] },
        ],
        active_ticket_keys: [],
        started_at: "2026-12-13T10:00:00Z",
        updated_at: "2026-12-13T10:05:00Z",
        finished_at: "2026-12-13T10:05:00Z",
        friction_summary: null,
        last_error: null,
        active_crew_slots: [],
      },
    ],
  };
  api.applyAuditLoopsSnapshot(histPayload);
  assert(byId["boss-audit-loops-meta"].classList.contains("is-collapsed"));
  assert(byId["overview-audit-loops-strip"].classList.contains("hidden"));
  assert(!byId["boss-audit-loops-dot"].classList.contains("is-live"));
  assert.strictEqual(bodyEl.querySelectorAll("[data-crew-elapsed-run]").length, 0);

  byId["boss-audit-loops-toggle"].click();
  assert(!byId["boss-audit-loops-meta"].classList.contains("is-collapsed"));
  api.applyAuditLoopsSnapshot(histPayload, { fromPoll: true });
  assert(!byId["boss-audit-loops-meta"].classList.contains("is-collapsed"));
  assert.strictEqual(bodyEl.querySelectorAll("[data-crew-elapsed-run]").length, 0);

  api.state.auditLoopsMeta.userExpanded = null;
  api.state.auditLoopsMeta.hadActive = false;

  // ---- DES-2, DES-3, DES-4, DES-5, DES-6 & GÖDEL XSS/Null ----
  const xssProject = 'proj"><img src=x onerror=alert(1)>';
  const longFriction =
    "<script>alert('xss')</script> Stalled on Round 2: " + "repeated findings ".repeat(12);
  const activePayload = {
    active_count: 1,
    total_count: 2,
    loops: [
      {
        project: xssProject,
        loop_type: "security",
        running: true,
        phase: "waiting_crews",
        round: 2,
        max_rounds: 3,
        target_severity: "medium",
        bounce_count: 1,
        history: [
          {
            round: 1,
            counts: { critical: 1, high: 8, total: 9 },
            matching_count: 9,
            ticket_keys: ["TKT-0141"],
          },
          {
            round: 2,
            counts: { high: 2, total: 2 },
            matching_count: 2,
            ticket_keys: ["TKT-0142"],
          },
        ],
        active_ticket_keys: ["TKT-0142"],
        started_at: new Date(Date.now() - 125000).toISOString(),
        updated_at: new Date().toISOString(),
        finished_at: null,
        friction_summary: null,
        last_error: null,
        active_crew_slots: [
          {
            crew_id: "Crew 1",
            ticket_key: "TKT-0142",
            stage: "DEV",
            started_at: new Date().toISOString(),
          },
        ],
      },
      {
        project: "alpha-web",
        loop_type: "refactor",
        running: false,
        phase: "stalled",
        round: 2,
        max_rounds: 3,
        target_severity: "high",
        bounce_count: 1,
        history: [
          { round: 1, counts: { high: 4, total: 4 }, matching_count: 4, ticket_keys: ["TKT-0201"] },
          { round: 2, counts: { high: 4, total: 4 }, matching_count: 4, ticket_keys: [] },
        ],
        active_ticket_keys: [],
        started_at: "2026-12-13T09:00:00Z",
        updated_at: "2026-12-13T09:10:00Z",
        finished_at: "2026-12-13T09:10:00Z",
        friction_summary: longFriction,
        last_error: null,
        active_crew_slots: null,
      },
    ],
  };

  api.applyAuditLoopsSnapshot(activePayload);

  // DES-2: Overview shortcut visible & jumps to Boss
  assert(!byId["overview-audit-loops-strip"].classList.contains("hidden"));
  const jumpBtn = byId["overview-audit-loops-strip"].querySelector(".alm-overview-jump-btn");
  assert(jumpBtn);
  jumpBtn.click();
  assert.strictEqual(navCalls.tabs[navCalls.tabs.length - 1], "boss");
  assert(!byId["boss-audit-loops-meta"].classList.contains("is-collapsed"));

  // DES-3: WORKFLOW-style R1/R2 round cycle frames + bounce arc + trend label + accurate active node
  const graphEl = byId["boss-audit-loops-svg-frame"].querySelector(".alm-workflow-graph");
  assert(graphEl);
  const roundFrames = graphEl.querySelectorAll(".alm-round-frame");
  assert.strictEqual(roundFrames.length, 2);
  assert.strictEqual(roundFrames[0].getAttribute("data-alm-round-frame"), "R1");
  assert.strictEqual(roundFrames[1].getAttribute("data-alm-round-frame"), "R2");
  const wfNodes = graphEl.querySelectorAll(".alm-wf-node");
  assert(wfNodes.length >= 4);
  const activeCrewFix = wfNodes.find(
    (n) => n.getAttribute("data-alm-round") === "R2" && n.getAttribute("data-alm-node") === "crew_fix"
  );
  assert(activeCrewFix);
  assert.strictEqual(activeCrewFix.getAttribute("data-alm-state"), "active");
  assert(activeCrewFix.classList.contains("is-active"));

  const trendPill = graphEl.querySelector('[data-alm-trend="true"]');
  assert(trendPill);
  assert(trendPill.textContent.includes("R1: 9 → R2: 2"));
  assert.strictEqual(graphEl.querySelector('[data-alm-bounce-arc="true"]'), null);
  const bars = graphEl.querySelectorAll(".alm-round-bar-fill");
  assert.strictEqual(bars.length, 2);
  assert.strictEqual(bars[0].style.width, "100%");
  assert.strictEqual(bars[1].style.width, "22%");

  // GÖDEL XSS: zero injected img/script nodes
  assert.strictEqual(bodyEl.querySelectorAll("img").length, 0);
  assert.strictEqual(bodyEl.querySelectorAll("script").length, 0);

  // DES-4: Single-target selector cards (<= 2 badges, 0 nested buttons/links)
  const cards = byId["boss-audit-loops-list"].querySelectorAll(".alm-selector-card");
  assert.strictEqual(cards.length, 2);
  for (const card of cards) {
    assert.strictEqual(card.tagName, "BUTTON");
    assert(card.hasAttribute("aria-pressed"));
    assert.strictEqual(card.querySelectorAll("button").length, 0);
    assert.strictEqual(card.querySelectorAll("a").length, 0);
    assert(card.querySelectorAll(".alm-badge").length <= 2);
  }

  // DES-6: Running loop attaches live elapsed timer attributes
  assert(bodyEl.querySelectorAll("[data-crew-elapsed-run]").length >= 2);

  // DES-5: Ticket chip & Security Audit Report button
  const ticketChip = byId["boss-audit-loops-detail-bar"].querySelector('[data-alm-ticket="TKT-0142"]');
  assert(ticketChip);
  ticketChip.click();
  assert.deepStrictEqual(navCalls.tickets, ["TKT-0142"]);

  const secReportBtn = byId["boss-audit-loops-detail-bar"].querySelector(".alm-report-btn");
  assert(secReportBtn);
  secReportBtn.click();
  assert.deepStrictEqual(navCalls.secReports, [xssProject]);

  // Switch to second loop (refactor, stalled, null active_crew_slots, long friction clamp)
  cards[1].click();
  const refWfNodes = byId["boss-audit-loops-svg-frame"].querySelectorAll(".alm-wf-node");
  const refReAudit = refWfNodes.find(
    (n) => n.getAttribute("data-alm-round") === "R2" && n.getAttribute("data-alm-node") === "re_audit"
  );
  assert(refReAudit && refReAudit.getAttribute("data-alm-state") === "warn");
  assert(!byId["boss-audit-loops-alert"].classList.contains("hidden"));
  assert(byId["boss-audit-loops-alert"].textContent.includes("<script>"));
  const moreBtn = byId["boss-audit-loops-alert"].querySelector(".alm-alert-more-btn");
  assert(moreBtn && moreBtn.textContent === "Show more");
  moreBtn.click();
  const lessBtn = byId["boss-audit-loops-alert"].querySelector(".alm-alert-more-btn");
  assert(lessBtn && lessBtn.textContent === "Show less");

  const refReportBtn = byId["boss-audit-loops-detail-bar"].querySelector(".alm-report-btn");
  refReportBtn.click();
  assert.deepStrictEqual(navCalls.refReports, ["alpha-web"]);
  assert.strictEqual(byId["boss-audit-loops-detail-bar"].querySelector(".alm-stop-btn"), null);

  // Switch back to running security loop and test Stop Loop + concurrent poll race
  byId["boss-audit-loops-list"].querySelectorAll(".alm-selector-card")[0].click();
  const stopBtn = byId["boss-audit-loops-detail-bar"].querySelector(".alm-stop-btn");
  assert(stopBtn && stopBtn.textContent === "Stop Loop");

  nextLoopsAfterStop = {
    active_count: 0,
    total_count: 2,
    loops: [
      {
        ...activePayload.loops[0],
        running: false,
        phase: "stopped",
        active_ticket_keys: [],
        finished_at: new Date().toISOString(),
      },
      activePayload.loops[1],
    ],
  };

  const stopPromise = api.handleStopAuditLoopFromMeta(activePayload.loops[0]);
  const inflightStopBtn = byId["boss-audit-loops-detail-bar"].querySelector(".alm-stop-btn");
  assert(inflightStopBtn && inflightStopBtn.disabled === true);
  assert.strictEqual(inflightStopBtn.textContent, "Stopping…");

  // GÖDEL Race Probe: Stale poll while stop is in flight must be ignored
  api.applyAuditLoopsSnapshot(activePayload, { fromPoll: true, seqBeforeFetch: 0 });
  const stillStoppingBtn = byId["boss-audit-loops-detail-bar"].querySelector(".alm-stop-btn");
  assert.strictEqual(stillStoppingBtn.textContent, "Stopping…");

  nextStopResolver();
  await stopPromise;

  assert(fetchCalls.some((c) => c.url.includes("/security-audit/loop/stop") && c.method === "POST"));
  assert.strictEqual(byId["boss-audit-loops-detail-bar"].querySelector(".alm-stop-btn"), null);
  assert(byId["overview-audit-loops-strip"].classList.contains("hidden"));
  assert.strictEqual(bodyEl.querySelectorAll("[data-crew-elapsed-run]").length, 0);

  // Verify phase-to-node mapping for all remaining phases
  assert.strictEqual(api.deriveAuditLoopNodeStates({ phase: "auditing", round: 1 }).states.auditor, "active");
  assert.strictEqual(api.deriveAuditLoopNodeStates({ phase: "fixing", round: 1 }).states.findings, "active");
  assert.strictEqual(api.deriveAuditLoopNodeStates({ phase: "auditing", round: 2 }).states.re_audit, "active");
  assert.strictEqual(api.deriveAuditLoopNodeStates({ phase: "clean", round: 2 }).states.clean, "done");
  assert.strictEqual(
    api.deriveAuditLoopNodeStates({ phase: "max_rounds_reached", round: 3 }).states.re_audit,
    "warn"
  );
  assert.strictEqual(
    api.deriveAuditLoopNodeStates({ phase: "failed", round: 2, history: [{}, {}] }).states.re_audit,
    "danger"
  );
  assert.strictEqual(
    api.deriveAuditLoopNodeStates({ phase: "stopped", round: 1, history: [{}] }).states.auditor,
    "neutral"
  );

  // Round 1 with 0 bounces should NOT render bounce arc
  const r1Svg = api.buildAuditLoopMetaSvg({
    project: "fresh-app",
    loop_type: "security",
    running: true,
    phase: "auditing",
    round: 1,
    max_rounds: 3,
    bounce_count: 0,
    history: [],
  });
  assert.strictEqual(r1Svg.querySelector('[data-alm-bounce-arc="true"]'), null);

  console.log("ALL_DES_AND_GODEL_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
