"""QA GÖDEL Check adversarial regression tests for TKT-0025."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests._static_bundle import (
    materialized_app_js_path,
    materialized_styles_css_path,
)
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS_PATH = materialized_app_js_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def _run_node(js_source: str, harness_script: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js runtime required for QA behavioral verification"
    proc = subprocess.run(
        [node_bin, "-e", harness_script],
        input=js_source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node QA harness failed (rc={proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Slot-pinning collision, out-of-range crew_id, and >2 overflow
# ---------------------------------------------------------------------------


_SLOT_PINNING_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const node = {
    nodeType: 1, tagName: tagName.toUpperCase(), id, children: [], dataset: {}, style: {},
    _text: "",
    get textContent() {
      return this.children.length
        ? this.children.map((c) => c.textContent).join("")
        : this._text;
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => {
        if (f === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (f) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(ch) { node.children.push(ch); return ch; },
    removeChild(ch) {
      const i = node.children.indexOf(ch);
      if (i !== -1) node.children.splice(i, 1);
      return ch;
    },
    get firstChild() { return node.children[0] || null; },
    get childNodes() { return node.children; },
    addEventListener() {},
  };
  return node;
}

const byId = new Map();
for (const id of [
  "tab-status-overview", "overview-active-crews", "overview-active-crews-badge",
  "overview-active-crews-notice", "overview-active-crews-grid", "boss-active-crews",
  "nostromo-tooltip",
]) byId.set(id, createEl("div", id));

function ensureSlotId(id) {
  if (!byId.has(id)) byId.set(id, createEl("div", id));
  return byId.get(id);
}

const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureSlotId(id),
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const window = {
  document,
  location: { hash: "" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1,
  clearInterval: () => {},
  addEventListener: () => {},
};

const patched = js.replace(
  /(\}\)\(\);\s*)$/,
  "\nwindow.__qa = { renderCrewRuns, agentStatusBadgeMeta };\n$1"
);
vm.runInNewContext(patched, {
  window, document, fetch: async () => ({ ok: true, json: async () => ({}) }),
  URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
});

const { renderCrewRuns, agentStatusBadgeMeta } = window.__qa;

function snapshotGrid() {
  return byId.get("overview-active-crews-grid").children.map((c) => ({
    cls: c.className,
    slot: c.getAttribute("data-crew-slot"),
    ticket: c.getAttribute("data-ticket-key"),
  }));
}

function mkRun(ticketKey, crewId, startedAt) {
  return {
    ticket_key: ticketKey,
    project: "p",
    status: "running",
    crew_id: crewId,
    started_at: startedAt,
  };
}

// Case 1: Colliding crew_id="Crew 1" on two distinct tickets must preserve both runs
renderCrewRuns({
  status: "ok",
  max_concurrent_crews: 2,
  runs: [
    mkRun("TKT-A", "Crew 1", "2026-12-10T04:01:00+01:00"),
    mkRun("TKT-B", "Crew 1", "2026-12-10T04:00:00+01:00"),
  ],
});
const collision = snapshotGrid();

// Case 2: Lowercase "crew 2" pins to slot 2; slot 1 stays Crew 1 idle
renderCrewRuns({
  status: "ok",
  max_concurrent_crews: 2,
  runs: [mkRun("TKT-C", "crew 2", "2026-12-10T04:00:00+01:00")],
});
const lowercaseCrew2 = snapshotGrid();

// Case 3: Out-of-range "Crew 3" fills slot 1 cleanly
renderCrewRuns({
  status: "ok",
  max_concurrent_crews: 2,
  runs: [mkRun("TKT-D", "Crew 3", "2026-12-10T04:00:00+01:00")],
});
const outOfRangeCrew3 = snapshotGrid();

// Case 4: >2 concurrent runs renders all 3 cards + 3/2 pill
renderCrewRuns({
  status: "ok",
  max_concurrent_crews: 2,
  runs: [
    mkRun("TKT-1", "Crew 1", "2026-12-10T04:03:00+01:00"),
    mkRun("TKT-2", "Crew 2", "2026-12-10T04:02:00+01:00"),
    mkRun("TKT-3", "Crew 3", "2026-12-10T04:01:00+01:00"),
  ],
});
const threeRuns = {
  grid: snapshotGrid(),
  pill: byId.get("tab-status-overview").textContent,
  badge: byId.get("overview-active-crews-badge").textContent,
};

// Case 5: agentStatusBadgeMeta emits no literal bullet & survives malformed active_crews
const badgeMulti = agentStatusBadgeMeta({
  is_running: true,
  active_crews: [
    { crew_id: "Crew 1", ticket_key: "TKT-1", stage: "DEV-C1", cycle: 1 },
    { crew_id: "Crew 2", ticket_key: "TKT-2", stage: "DEV-C2", cycle: 2 },
    null,
    "corrupt",
    {},
  ],
});
const badgeLegacy = agentStatusBadgeMeta({
  is_running: true,
  active_ticket_key: "TKT-9",
  active_stage: "BOSS-SHIP",
});

console.log(JSON.stringify({
  collision, lowercaseCrew2, outOfRangeCrew3, threeRuns, badgeMulti, badgeLegacy,
}));
"""


def test_overview_slot_pinning_collision_and_out_of_range_crew_ids() -> None:
    """GÖDEL Probe 5: Slot-pinning handles collisions, lowercase crew_id, >2 runs, & legacy meta."""
    res = _run_node(APP_JS_PATH.read_text(encoding="utf-8"), _SLOT_PINNING_HARNESS)

    collision = res["collision"]
    assert isinstance(collision, list) and len(collision) == 2
    assert {item["ticket"] for item in collision} == {"TKT-A", "TKT-B"}

    lowercase_c2 = res["lowercaseCrew2"]
    assert isinstance(lowercase_c2, list) and len(lowercase_c2) == 2
    assert lowercase_c2[0]["cls"] == "overview-crew-slot-idle"
    assert lowercase_c2[0]["slot"] == "Crew 1"
    assert lowercase_c2[1]["ticket"] == "TKT-C"

    out_of_range = res["outOfRangeCrew3"]
    assert isinstance(out_of_range, list) and len(out_of_range) == 2
    assert out_of_range[0]["ticket"] == "TKT-D"
    assert out_of_range[1]["cls"] == "overview-crew-slot-idle"

    three = res["threeRuns"]
    assert isinstance(three, dict)
    assert len(three["grid"]) == 3
    assert three["pill"] == "3/2"
    assert three["badge"] == "3 / 2 Active"

    badge_multi = res["badgeMulti"]
    assert isinstance(badge_multi, dict)
    assert badge_multi["label"] == "2 Running"
    assert "•" not in str(badge_multi["label"])

    badge_legacy = res["badgeLegacy"]
    assert isinstance(badge_legacy, dict)
    assert badge_legacy["label"] == "Running · Ship"
    assert "•" not in str(badge_legacy["label"])


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (Cycle 2): Whitespace / non-string active_crews.ticket_key
# ---------------------------------------------------------------------------


_MALFORMED_TICKET_KEY_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const node = {
    nodeType: 1, tagName: tagName.toUpperCase(), id, children: [], dataset: {}, style: {},
    _text: "",
    get textContent() {
      return this.children.length
        ? this.children.map((c) => c.textContent).join("")
        : this._text;
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => {
        if (f === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (f) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(ch) { node.children.push(ch); return ch; },
    removeChild(ch) {
      const i = node.children.indexOf(ch);
      if (i !== -1) node.children.splice(i, 1);
      return ch;
    },
    get firstChild() { return node.children[0] || null; },
    get childNodes() { return node.children; },
    addEventListener() {},
    querySelectorAll(sel) {
      const res = [];
      const cls = sel.startsWith(".") ? sel.slice(1) : null;
      function walk(n) {
        for (const ch of n.children || []) {
          if (cls && ch.classList && ch.classList.contains(cls)) res.push(ch);
          walk(ch);
        }
      }
      walk(node);
      return res;
    },
    querySelector(sel) { return node.querySelectorAll(sel)[0] || null; },
  };
  return node;
}

const byId = new Map();
function ensureId(id) {
  if (!byId.has(id)) byId.set(id, createEl("div", id));
  return byId.get(id);
}

const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureId(id),
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const window = {
  document,
  location: { hash: "" },
  history: { replaceState() {} },
  innerWidth: 1440,
  innerHeight: 900,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1,
  clearInterval: () => {},
  addEventListener: () => {},
};

const patched = js.replace(
  /(\}\)\(\);\s*)$/,
  "\nwindow.__qa = { agentStatusBadgeMeta, formatAgentLiveContext, renderAgentView };\n$1"
);
vm.runInNewContext(patched, {
  window, document, fetch: async () => ({ ok: true, json: async () => ({}) }),
  URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
});

const { agentStatusBadgeMeta, formatAgentLiveContext, renderAgentView } = window.__qa;

// Mixed valid + whitespace-only + non-string ticket_key entries -> must count as 1 active crew
const mixedAgent = {
  role: "dev",
  label: "Dev",
  is_running: true,
  active_ticket_key: "TKT-0025",
  active_stage: "DEV-C1",
  active_cycle: 1,
  active_crews: [
    { crew_id: "Crew 1", ticket_key: "   ", stage: "DEV-C2", cycle: 2 },
    { crew_id: "Crew 2", ticket_key: 12345, stage: "DEV-C2", cycle: 2 },
    { crew_id: "Crew 1", ticket_key: "TKT-0025", stage: "DEV-C1", cycle: 1 },
  ],
  active_processes: [],
  active_containers: [],
  total_runs: 3,
  ok_count: 3,
  pass_count: 0,
  fail_count: 0,
  success_rate: 100,
  latest_status: "ok",
  recent_runs: [],
  artifacts: [],
};

// All malformed active_crews entries -> must gracefully fall back to scalar active_ticket_key
const allBlankAgent = {
  ...mixedAgent,
  role: "qa",
  label: "QA",
  active_ticket_key: "TKT-0099",
  active_stage: "QA-C2",
  active_cycle: 2,
  active_crews: [
    { crew_id: "Crew 1", ticket_key: "   ", stage: "QA-C1", cycle: 1 },
    { crew_id: "Crew 2", ticket_key: null, stage: "QA-C2", cycle: 2 },
    { crew_id: "Crew 2", ticket_key: { bad: true }, stage: "QA-C2", cycle: 2 },
  ],
};

renderAgentView(mixedAgent);
const mixedPanel = byId.get("panel-tab-dev");
const mixedBadges = mixedPanel
  .querySelectorAll(".agent-summary-status")
  .flatMap((w) => w.querySelectorAll(".badge").map((b) => b.textContent));
const mixedCtxEl = mixedPanel.querySelector(".agent-live-context");

renderAgentView(allBlankAgent);
const blankPanel = byId.get("panel-tab-qa");
const blankBadges = blankPanel
  .querySelectorAll(".agent-summary-status")
  .flatMap((w) => w.querySelectorAll(".badge").map((b) => b.textContent));
const blankCtxEl = blankPanel.querySelector(".agent-live-context");

console.log(JSON.stringify({
  mixedMeta: agentStatusBadgeMeta(mixedAgent),
  mixedCtxHelper: formatAgentLiveContext(mixedAgent, 0),
  mixedBadges,
  mixedRenderedCtx: mixedCtxEl ? mixedCtxEl.textContent : null,
  blankMeta: agentStatusBadgeMeta(allBlankAgent),
  blankCtxHelper: formatAgentLiveContext(allBlankAgent, 0),
  blankBadges,
  blankRenderedCtx: blankCtxEl ? blankCtxEl.textContent : null,
}));
"""


def test_malformed_and_whitespace_active_crews_ticket_keys_do_not_inflate_running_count() -> None:
    """GÖDEL Probe 7 (Cycle 2): Blank/non-string ticket_key entries are filtered out cleanly."""
    res = _run_node(APP_JS_PATH.read_text(encoding="utf-8"), _MALFORMED_TICKET_KEY_HARNESS)

    assert res["mixedMeta"]["label"] == "Crew 1 · C1"
    assert res["mixedBadges"] == ["Crew 1 · C1"]
    assert "Crew 1 · TKT-0025" in str(res["mixedRenderedCtx"])
    assert "12345" not in str(res["mixedRenderedCtx"])

    assert res["blankMeta"]["label"] == "Running · C2"
    assert res["blankBadges"] == ["Running · C2"]
    assert "TKT-0099" in str(res["blankRenderedCtx"])
    assert "TKT-0099" in str(res["blankCtxHelper"])


# ---------------------------------------------------------------------------
# GÖDEL Probe 9 (Cycle 2): Mobile setActiveTab horizontal-only scrollLeft sync
# ---------------------------------------------------------------------------


_MOBILE_TAB_SCROLL_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const node = {
    nodeType: 1, tagName: tagName.toUpperCase(), id, children: [], dataset: {}, style: {},
    hidden: false, tabIndex: 0, scrollLeft: 0, scrollWidth: 0, clientWidth: 0,
    offsetLeft: 0, offsetWidth: 0, parentNode: null, scrollIntoViewCalled: false,
    _text: "",
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v ?? ""); },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => {
        if (f === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (f) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(ch) { ch.parentNode = node; node.children.push(ch); return ch; },
    addEventListener() {},
    focus() {},
    scrollIntoView() { node.scrollIntoViewCalled = true; },
  };
  return node;
}

const bar = createEl("nav", "tab-bar");
bar.scrollWidth = 730;
bar.clientWidth = 368;
bar.scrollLeft = 0;

const tabSpecs = [
  ["tab-overview", "overview", 6, 110],
  ["tab-boss", "boss", 121, 115],
  ["tab-ui-designer", "ui-designer", 241, 150],
  ["tab-dev", "dev", 396, 85],
  ["tab-qa", "qa", 486, 85],
  ["tab-ui-grader", "ui-grader", 576, 148],
];
const byId = new Map();
const tabButtons = [];
for (const [id, tabKey, offL, offW] of tabSpecs) {
  const btn = createEl("button", id);
  btn.setAttribute("data-tab", tabKey);
  btn.offsetLeft = offL;
  btn.offsetWidth = offW;
  bar.appendChild(btn);
  byId.set(id, btn);
  tabButtons.push(btn);
  byId.set(`panel-tab-${tabKey}`, createEl("div", `panel-tab-${tabKey}`));
}
byId.set("nostromo-tooltip", createEl("div", "nostromo-tooltip"));

const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => {
    if (!byId.has(id)) byId.set(id, createEl("div", id));
    return byId.get(id);
  },
  querySelectorAll: (sel) => (sel.includes(".tab-btn") ? tabButtons : []),
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  addEventListener: () => {},
};
const window = {
  document,
  location: { hash: "#overview" },
  history: { replaceState(_s, _t, url) { window.location.hash = url; } },
  innerWidth: 390, innerHeight: 844, scrollY: 320,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1, clearInterval: () => {},
  addEventListener: () => {},
};

const patched = js.replace(
  /(\}\)\(\);\s*)$/,
  "\nwindow.__qa = { setActiveTab };\n$1"
);
vm.runInNewContext(patched, {
  window, document, fetch: async () => ({ ok: true, json: async () => ({}) }),
  URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
});

window.__qa.setActiveTab("ui-grader");
const afterRight = bar.scrollLeft;
window.__qa.setActiveTab("overview");
const afterLeft = bar.scrollLeft;
const anyScrollIntoView = tabButtons.some((b) => b.scrollIntoViewCalled);

console.log(JSON.stringify({
  afterRight,
  afterLeft,
  scrollY: window.scrollY,
  anyScrollIntoView,
}));
"""


def test_mobile_set_active_tab_scrolls_horizontally_without_vertical_scroll_drift() -> None:
    """GÖDEL Probe 9 (Cycle 2): setActiveTab() reveals off-screen tabs via scrollLeft only."""
    res = _run_node(APP_JS_PATH.read_text(encoding="utf-8"), _MOBILE_TAB_SCROLL_HARNESS)
    assert res["afterRight"] == 364  # 576 + 148 - 368 + 8
    assert res["afterLeft"] == 0
    assert res["scrollY"] == 320
    assert res["anyScrollIntoView"] is False
