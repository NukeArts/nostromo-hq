"""QA GÖDEL Check adversarial regression tests for TKT-0025."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import _find_active_crews_for_role, collect_agents
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    TelemetryPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS_PATH = materialized_app_js_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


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


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    telemetry_file = tmp_path / "runs.jsonl"
    telemetry_file.write_text("", encoding="utf-8")
    return DashboardSettings(
        workspace_dir=ws,
        telemetry_file=telemetry_file,
        workload_user="agent",
        crew_state_dir=tmp_path / "crew-state",
    )


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _extract_top_level_rules(css: str) -> list[tuple[str, str]]:
    """Return top-level (selector, declaration_block) pairs in source order (excluding @media)."""
    cleaned = _strip_css_comments(css)
    rules: list[tuple[str, str]] = []
    idx = 0
    n = len(cleaned)
    while idx < n:
        while idx < n and cleaned[idx].isspace():
            idx += 1
        if idx >= n:
            break
        brace = cleaned.find("{", idx)
        if brace == -1:
            break
        selector = cleaned[idx:brace].strip()
        depth = 1
        pos = brace + 1
        while pos < n and depth > 0:
            if cleaned[pos] == "{":
                depth += 1
            elif cleaned[pos] == "}":
                depth -= 1
            pos += 1
        body = cleaned[brace + 1 : pos - 1]
        if not selector.startswith("@"):
            rules.append((selector, body))
        idx = pos
    return rules


def _extract_media_blocks(css: str) -> list[tuple[str, str]]:
    """Return (@media header, inner css text) pairs in source order."""
    cleaned = _strip_css_comments(css)
    blocks: list[tuple[str, str]] = []
    idx = 0
    n = len(cleaned)
    while idx < n:
        pos = cleaned.find("@media", idx)
        if pos == -1:
            break
        brace = cleaned.find("{", pos)
        if brace == -1:
            break
        header = cleaned[pos:brace].strip()
        depth = 1
        cur = brace + 1
        while cur < n and depth > 0:
            if cleaned[cur] == "{":
                depth += 1
            elif cleaned[cur] == "}":
                depth -= 1
            cur += 1
        blocks.append((header, cleaned[brace + 1 : cur - 1]))
        idx = cur
    return blocks


def _parse_px(decl_body: str, prop: str) -> float | None:
    matches = re.findall(rf"(?:^|[;\s]){re.escape(prop)}\s*:\s*([0-9.]+)px", decl_body)
    return float(matches[-1]) if matches else None


def _parse_vertical_padding_px(decl_body: str) -> tuple[float, float] | None:
    matches = re.findall(r"(?:^|[;\s])padding\s*:\s*([^;]+);", decl_body)
    if not matches:
        return None
    parts = [p.strip() for p in matches[-1].split() if p.strip()]
    nums: list[float] = []
    for part in parts:
        m = re.fullmatch(r"([0-9.]+)(?:px)?", part)
        if not m:
            return None
        nums.append(float(m.group(1)))
    if len(nums) == 1:
        return nums[0], nums[0]
    if len(nums) == 2:
        return nums[0], nums[0]
    if len(nums) == 3:
        return nums[0], nums[2]
    if len(nums) == 4:
        return nums[0], nums[2]
    return None


# ---------------------------------------------------------------------------
# GÖDEL Probe 1 (Defect 1): Optimistic Start Crew launch syncs Overview UI
# ---------------------------------------------------------------------------


_START_CREW_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    _text: "",
    get textContent() {
      if (this.children.length > 0) {
        return this.children.map((c) => c.textContent).join("");
      }
      return this._text;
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
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) {
        classes.add(tok);
      }
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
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
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) node.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx !== -1) node.children.splice(idx, 1);
      return child;
    },
    get firstChild() {
      return node.children[0] || null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(type, ev = {}) {
      const fns = listeners.get(type) || [];
      for (const fn of fns) fn(ev);
    },
    focus() {},
    scrollIntoView() {},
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
    querySelector(sel) {
      return node.querySelectorAll(sel)[0] || null;
    },
  };
  return node;
}

const byId = new Map();
function ensureId(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createEl(tag, id));
  return byId.get(id);
}

const requiredIds = [
  "overall-health-badge", "last-updated", "global-error-banner", "refresh-btn",
  "live-refresh-pill", "live-refresh-toggle", "live-refresh-label", "refresh-interval",
  "tab-overview", "tab-boss", "tab-ui-designer", "tab-dev", "tab-qa", "tab-ui-grader",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
  "tab-status-qa", "tab-status-ui-grader",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-ticket-key", "boss-ticket-project",
  "boss-ticket-type", "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch",
  "boss-ticket-updated", "boss-ticket-description", "boss-ticket-dialogue-list",
  "boss-start-crew-btn", "boss-crew-status-badge", "boss-crew-meta",
  "boss-crew-skip-ui", "boss-crew-notice", "boss-crew-stepper", "boss-crew-friction",
  "boss-crew-friction-label", "boss-crew-friction-text", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-dialogue-form", "boss-dialogue-role", "boss-dialogue-mode-write",
  "boss-dialogue-mode-preview", "boss-dialogue-input", "boss-dialogue-preview",
  "boss-dialogue-error", "boss-dialogue-submit-btn",
  "metrics-status-badge", "metrics-notice", "metrics-grid",
  "workspaces-status-badge", "workspaces-notice", "workspaces-summary", "workspaces-list",
  "workloads-status-badge", "workloads-notice", "workloads-summary", "workloads-list",
  "telemetry-status-badge", "telemetry-notice", "telemetry-summary", "telemetry-tbody",
  "telemetry-disclosure", "filter-project", "filter-role", "filter-status", "clear-filters-btn",
  "agent-view-boss", "agent-view-ui-designer", "agent-view-dev", "agent-view-qa",
  "agent-view-ui-grader",
  "footer-version", "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
];
for (const id of requiredIds) ensureId(id);
const overviewPillInit = ensureId("tab-status-overview", "span");
overviewPillInit.className = "badge badge-info tab-badge is-live-running hidden";
ensureId("tab-overview", "button").setAttribute("data-tab", "overview");
ensureId("tab-boss", "button").setAttribute("data-tab", "boss");

const ticketSummary = {
  id: 30,
  ticket_key: "TKT-0030",
  project: "nostromo-hq",
  type: "feature",
  status: "open",
  title: "Launch me from Boss UI",
  branch: null,
  created_at: "2026-12-10T01:00:00+01:00",
  updated_at: "2026-12-10T02:00:00+01:00",
};
const dashboardPayload = {
  generated_at: "2026-12-10T04:00:00+01:00",
  version: "0.1.0",
  git_commit: "7db4ffb",
  host_uptime_seconds: 100,
  host_uptime_source: "/proc/uptime",
  metrics: {
    status: "ok", error: null, cpu_percent: 10, cpu_cores: 4,
    load_1m: 0.5, load_5m: 0.5, load_15m: 0.5,
    mem_used_bytes: 1, mem_total_bytes: 2, mem_percent: 50,
    disk_used_bytes: 1, disk_total_bytes: 2, disk_percent: 50,
  },
  workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
  telemetry: {
    status: "ok", error: null, telemetry_file: "/tmp/r",
    total: 0, runs: [], projects: [], roles: [], statuses: [],
  },
  workloads: {
    status: "ok", error: null, user: "agent",
    pytest_count: 0, chromium_count: 0, podman_count: 0,
    processes: [], containers: [],
  },
  agents: { status: "ok", error: null, agents: [] },
  crew: { status: "ok", error: null, max_concurrent_crews: 2, active_projects: [], runs: [] },
  tickets: {
    status: "ok", error: null, total: 1,
    by_status: { open: 1 }, tickets: [ticketSummary],
  },
};

const launchedRun = {
  ticket_id: 30,
  ticket_key: "TKT-0030",
  project: "nostromo-hq",
  title: "Launch me from Boss UI",
  status: "running",
  started_at: "2026-12-10T04:15:00+01:00",
  crew_id: "Crew 1",
  source: "ui",
  active_roles: ["boss"],
  current_stage: "BOSS-PLAN",
  pid: 55111,
  stage_history: [],
};

const docListeners = new Map();
const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureId(id),
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn") return [byId.get("tab-overview"), byId.get("tab-boss")];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => ({
    nodeType: 11,
    children: [],
    appendChild(c) {
      this.children.push(c);
      return c;
    },
  }),
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

const window = {
  document,
  location: { hash: "#boss" },
  history: { replaceState(_s, _t, url) { window.location.hash = url; } },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  addEventListener: () => {},
  requestAnimationFrame: (fn) => fn(),
};

async function fetch(url, opts = {}) {
  if (String(url).startsWith("/api/dashboard")) {
    return { ok: true, status: 200, json: async () => dashboardPayload };
  }
  if (String(url) === "/api/tickets/30" && (!opts.method || opts.method === "GET")) {
    const detail = { ...ticketSummary, description: "desc", context: [] };
    return { ok: true, status: 200, json: async () => detail };
  }
  if (String(url) === "/api/tickets/30/start-crew" && opts.method === "POST") {
    return { ok: true, status: 202, json: async () => launchedRun };
  }
  return { ok: false, status: 404, json: async () => ({}) };
}

const sandbox = {
  window, document, fetch, URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
};
vm.runInNewContext(js, sandbox);

(async () => {
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  byId.get("boss-start-crew-btn").dispatchEvent("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const overviewPill = byId.get("tab-status-overview");
  const overviewBadge = byId.get("overview-active-crews-badge");
  const overviewGrid = byId.get("overview-active-crews-grid");
  const occupiedCards = overviewGrid.children.filter(
    (c) => c.classList && c.classList.contains("overview-crew-slot-card")
  );
  console.log(JSON.stringify({
    overviewPillHidden: overviewPill.classList.contains("hidden"),
    overviewPillText: overviewPill.textContent,
    overviewPillAriaHidden: overviewPill.getAttribute("aria-hidden"),
    overviewBadgeText: overviewBadge.textContent,
    occupiedCardCount: occupiedCards.length,
    occupiedTicketKey: occupiedCards[0] ? occupiedCards[0].getAttribute("data-ticket-key") : null,
  }));
})();
"""


def test_start_crew_click_optimistically_syncs_overview_strip_and_tab_pill() -> None:
    """GÖDEL Probe 1 (Defect 1): Boss UI Start Crew syncs Overview strip & nav pill immediately."""
    result = _run_node(APP_JS_PATH.read_text(encoding="utf-8"), _START_CREW_HARNESS)
    assert result["overviewPillHidden"] is False
    assert result["overviewPillText"] == "1/2"
    assert result["overviewPillAriaHidden"] == "false"
    assert result["overviewBadgeText"] == "1 / 2 Active"
    assert result["occupiedCardCount"] == 1
    assert result["occupiedTicketKey"] == "TKT-0030"


# ---------------------------------------------------------------------------
# GÖDEL Probe 2 (Defect 2): CSS cascade & internal vertical box math (0px clip)
# ---------------------------------------------------------------------------


def test_overview_crew_slot_card_css_cascade_and_internal_box_math_no_clipping() -> None:
    """GÖDEL Probe 2 (Defect 2): Desktop cascade does not override card rules; 0px vertical clip."""
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")
    top_rules = _extract_top_level_rules(css)

    overview_card_idx = -1
    crew_card_idx = -1
    overview_body = ""
    crew_body = ""
    has_higher_spec_desktop = False
    for i, (sel, body) in enumerate(top_rules):
        selectors = [s.strip() for s in sel.split(",")]
        if ".crew-slot-card.overview-crew-slot-card" in selectors:
            has_higher_spec_desktop = True
            overview_card_idx = i
            overview_body = body
        elif ".overview-crew-slot-card" in selectors:
            overview_card_idx = i
            overview_body = body
        if ".crew-slot-card" in selectors:
            crew_card_idx = i
            crew_body = body

    assert overview_card_idx != -1, "Missing desktop .overview-crew-slot-card rule"
    assert crew_card_idx != -1, "Missing desktop .crew-slot-card rule"
    assert has_higher_spec_desktop or overview_card_idx > crew_card_idx, (
        "Desktop .overview-crew-slot-card appears before .crew-slot-card with equal specificity; "
        ".crew-slot-card silently overrides min-height and gap."
    )

    desktop_height = _parse_px(overview_body, "height")
    assert desktop_height is not None
    desktop_pad = _parse_vertical_padding_px(overview_body) or _parse_vertical_padding_px(crew_body)
    assert desktop_pad is not None
    desktop_gap = _parse_px(overview_body, "gap")
    if desktop_gap is None:
        desktop_gap = _parse_px(crew_body, "gap") or 0.0
    desktop_required = 2.0 + desktop_pad[0] + desktop_pad[1] + 58.0 + (2.0 * desktop_gap)
    assert desktop_required <= desktop_height, (
        f"Desktop occupied card overflows fixed height ({desktop_required}px > {desktop_height}px)"
    )

    mobile_blocks = [body for hdr, body in _extract_media_blocks(css) if "max-width: 720px" in hdr]
    assert mobile_blocks, "Missing @media (max-width: 720px) block"
    mobile_rules = _extract_top_level_rules("\n".join(mobile_blocks))
    mobile_card_body = ""
    for sel, body in mobile_rules:
        if "overview-crew-slot-card" in sel:
            mobile_card_body += "\n" + body
    mobile_height = _parse_px(mobile_card_body, "height") or desktop_height
    mobile_pad = _parse_vertical_padding_px(mobile_card_body) or desktop_pad
    mobile_gap = _parse_px(mobile_card_body, "gap")
    if mobile_gap is None:
        mobile_gap = desktop_gap
    mobile_required = 2.0 + mobile_pad[0] + mobile_pad[1] + 58.0 + (2.0 * mobile_gap)
    assert mobile_required <= mobile_height, (
        f"Mobile occupied card overflows fixed height ({mobile_required}px > {mobile_height}px)"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 3 (Defect 3): Mobile tab bar must not wrap to 3 rows on live pills
# ---------------------------------------------------------------------------


def test_mobile_tab_bar_prevents_wrapping_shift_when_overview_and_role_pills_cooccur() -> None:
    """GÖDEL Probe 3 (Defect 3): Mobile nav.tab-bar locks row height when pills toggle (AC-3)."""
    css = STYLES_CSS_PATH.read_text(encoding="utf-8")
    mobile_blocks = [
        body
        for hdr, body in _extract_media_blocks(css)
        if any(bp in hdr for bp in ("max-width: 720px", "max-width: 767px", "max-width: 768px"))
    ]
    tab_bar_mobile_decls = ""
    for block in mobile_blocks:
        for sel, body in _extract_top_level_rules(block):
            selectors = [s.strip() for s in sel.split(",")]
            if any(s in (".tab-bar", "nav.tab-bar") for s in selectors):
                tab_bar_mobile_decls += "\n" + body

    prevents_wrap_shift = (
        bool(re.search(r"flex-wrap\s*:\s*nowrap", tab_bar_mobile_decls))
        and bool(re.search(r"overflow-x\s*:\s*auto", tab_bar_mobile_decls))
    ) or bool(re.search(r"display\s*:\s*grid", tab_bar_mobile_decls))

    assert prevents_wrap_shift, (
        "AC-3 mobile layout-shift bug: nav.tab-bar uses flex-wrap: wrap on mobile without a "
        "fixed-row grid or nowrap horizontal scroll strip, causing a +41px 2-row -> 3-row wrap "
        "shift at 390x844 when #tab-status-overview (1/2) co-occurs with live Boss/UI-Designer "
        "pills."
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Backend complementary duplicate merging & whitespace crew_id
# ---------------------------------------------------------------------------


def test_collect_agents_merges_complementary_duplicate_ticket_fields_and_whitespace_crew_id(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Complementary duplicate ticket_key entries merge without inflating count."""
    settings = _make_settings(tmp_path)
    crew = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=2,
        runs=[
            CrewRunInfo(
                ticket_key="  tkt-0025  ",
                project="",
                status="running",
                started_at="2026-12-10T04:00:00+01:00",
                crew_id="  Crew 2  ",
                source="autopilot",
                active_roles=["qa"],
                current_stage=None,
                current_cycle=None,
            ),
            CrewRunInfo(
                ticket_key="TKT-0025",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-10T04:01:00+01:00",
                crew_id="   ",
                source="cli",
                active_roles=["qa"],
                current_stage="QA-C2",
                current_cycle=2,
            ),
            CrewRunInfo(
                ticket_key="TKT-0001",
                project="nostromo-hq",
                status="running",
                started_at="2026-12-10T04:02:00+01:00",
                crew_id="   ",
                source="cli",
                active_roles=["qa"],
                current_stage="QA-C1",
                current_cycle=1,
            ),
        ],
    )

    active = _find_active_crews_for_role(crew, "qa")
    assert len(active) == 2
    assert active[0].crew_id == "Crew 2"
    assert active[0].ticket_key.upper() == "TKT-0025"
    assert active[0].stage == "QA-C2"
    assert active[0].cycle == 2
    assert active[0].project == "nostromo-hq"

    assert active[1].crew_id is None
    assert active[1].ticket_key == "TKT-0001"

    payload = collect_agents(
        settings,
        crew=crew,
        workspaces=WorkspacesPayload(status="ok", workspace_dir=str(settings.workspace_dir)),
        telemetry=TelemetryPayload(status="ok", telemetry_file=str(settings.telemetry_file)),
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )
    qa_agent = next(a for a in payload.agents if a.role == "qa")
    assert len(qa_agent.active_crews) == 2
    assert qa_agent.active_ticket_key == active[0].ticket_key
    assert qa_agent.active_stage == "QA-C2"
    assert qa_agent.active_cycle == 2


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
# GÖDEL Probe 6: Static content-hash cache-control parity
# ---------------------------------------------------------------------------


def test_static_v16_cache_control_headers_and_zero_legacy_v15_refs(tmp_path: Path) -> None:
    """GÖDEL Probe 6: /, hashed CSS, and hashed JS serve 200 with Cache-Control: no-cache."""
    client = TestClient(create_app(_make_settings(tmp_path)))
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "no-cache" in root_resp.headers.get("cache-control", "").lower()
    html = root_resp.text

    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", html)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", html)
    assert css_match is not None
    assert js_match is not None

    for versioned, bare, expected_hash in (
        (css_match.group(0), "/static/styles.css", css_match.group(1)),
        (js_match.group(0), "/static/app.js", js_match.group(1)),
    ):
        v_resp = client.get(versioned)
        b_resp = client.get(bare)
        assert v_resp.status_code == 200, f"Expected 200 for {versioned}, got {v_resp.status_code}"
        assert b_resp.status_code == 200, f"Expected 200 for {bare}, got {b_resp.status_code}"
        for path, resp in ((versioned, v_resp), (bare, b_resp)):
            cc = resp.headers.get("cache-control", "").lower()
            assert "no-cache" in cc or "no-store" in cc, f"Missing no-cache on {path}: {cc!r}"
        assert v_resp.content == b_resp.content
        assert expected_hash == hashlib.sha256(b_resp.content).hexdigest()[:8]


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
# GÖDEL Probe 8 (Cycle 2): Sequential 2nd-crew optimistic launch & collector recovery
# ---------------------------------------------------------------------------


_SECOND_CREW_AND_RECOVERY_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1, tagName: tagName.toUpperCase(), id, value: "", checked: false,
    disabled: false, hidden: false, open: false, tabIndex: 0, type: "",
    scrollTop: 0, scrollHeight: 0, dataset: {}, style: {}, children: [],
    parentNode: null, _text: "",
    get textContent() {
      return this.children.length
        ? this.children.map((c) => c.textContent).join("")
        : this._text;
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) classes.add(tok);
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
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) node.appendChild(c);
        child.children = [];
        return child;
      }
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx !== -1) node.children.splice(idx, 1);
      return child;
    },
    get firstChild() { return node.children[0] || null; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(type, ev = {}) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
    focus() {},
    scrollIntoView() {},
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
function ensureId(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createEl(tag, id));
  return byId.get(id);
}
for (const id of [
  "overall-health-badge", "last-updated", "global-error-banner", "refresh-btn",
  "live-refresh-pill", "live-refresh-toggle", "live-refresh-label", "refresh-interval",
  "tab-overview", "tab-boss", "tab-ui-designer", "tab-dev", "tab-qa", "tab-ui-grader",
  "tab-status-overview", "tab-status-boss", "tab-status-ui-designer", "tab-status-dev",
  "tab-status-qa", "tab-status-ui-grader",
  "panel-tab-overview", "panel-tab-boss", "panel-tab-ui-designer", "panel-tab-dev",
  "panel-tab-qa", "panel-tab-ui-grader",
  "overview-active-crews", "overview-active-crews-badge", "overview-active-crews-notice",
  "overview-active-crews-grid",
  "boss-active-crews", "boss-tickets-panel", "boss-tickets-summary",
  "boss-tickets-status-badge", "boss-tickets-notice", "boss-tickets-status-bar",
  "boss-ticket-list", "boss-ticket-list-disclosure", "boss-dialogue-empty",
  "boss-dialogue-detail", "boss-mobile-detail-bar", "boss-mobile-back-btn",
  "boss-mobile-detail-ticket-key", "boss-ticket-key", "boss-ticket-project",
  "boss-ticket-type", "boss-ticket-status", "boss-ticket-title", "boss-ticket-branch",
  "boss-ticket-updated", "boss-ticket-description", "boss-ticket-dialogue-list",
  "boss-start-crew-btn", "boss-crew-status-badge", "boss-crew-meta",
  "boss-crew-skip-ui", "boss-crew-notice", "boss-crew-stepper", "boss-crew-friction",
  "boss-crew-friction-label", "boss-crew-friction-text", "boss-crew-log-box",
  "boss-crew-log-details", "boss-crew-log-meta", "boss-crew-log-tail",
  "boss-dialogue-form", "boss-dialogue-role", "boss-dialogue-mode-write",
  "boss-dialogue-mode-preview", "boss-dialogue-input", "boss-dialogue-preview",
  "boss-dialogue-error", "boss-dialogue-submit-btn",
  "metrics-status-badge", "metrics-notice", "metrics-grid",
  "workspaces-status-badge", "workspaces-notice", "workspaces-summary", "workspaces-list",
  "workloads-status-badge", "workloads-notice", "workloads-summary", "workloads-list",
  "telemetry-status-badge", "telemetry-notice", "telemetry-summary", "telemetry-tbody",
  "telemetry-disclosure", "filter-project", "filter-role", "filter-status", "clear-filters-btn",
  "footer-version", "footer-git-commit", "footer-host-uptime", "nostromo-tooltip",
]) ensureId(id);

ensureId("tab-overview", "button").setAttribute("data-tab", "overview");
ensureId("tab-boss", "button").setAttribute("data-tab", "boss");

const tkt29 = {
  id: 29, ticket_key: "TKT-0029", project: "nostromo-hq", type: "feature",
  status: "in_progress", title: "Already running Crew 1", branch: "feat/29",
  created_at: "2026-12-10T01:00:00+01:00", updated_at: "2026-12-10T02:00:00+01:00",
};
const tkt30 = {
  id: 30, ticket_key: "TKT-0030", project: "nostromo-hq", type: "feature",
  status: "open", title: "Second parallel crew", branch: null,
  created_at: "2026-12-10T01:00:00+01:00", updated_at: "2026-12-10T02:30:00+01:00",
};

const dashboardPayload = {
  generated_at: "2026-12-10T04:00:00+01:00",
  version: "0.1.0", git_commit: "e9dec26", host_uptime_seconds: 100,
  host_uptime_source: "/proc/uptime",
  metrics: {
    status: "ok", error: null, cpu_percent: 10, cpu_cores: 4,
    load_1m: 0.5, load_5m: 0.5, load_15m: 0.5,
    mem_used_bytes: 1, mem_total_bytes: 2, mem_percent: 50,
    disk_used_bytes: 1, disk_total_bytes: 2, disk_percent: 50,
  },
  workspaces: { status: "ok", error: null, workspace_dir: "/tmp", projects: [] },
  telemetry: {
    status: "ok", error: null, telemetry_file: "/tmp/r",
    total: 0, runs: [], projects: [], roles: [], statuses: [],
  },
  workloads: {
    status: "ok", error: null, user: "agent",
    pytest_count: 0, chromium_count: 0, podman_count: 0,
    processes: [], containers: [],
  },
  agents: { status: "ok", error: null, agents: [] },
  crew: {
    status: "ok", error: null, max_concurrent_crews: 2,
    active_projects: ["nostromo-hq"],
    runs: [{
      ticket_id: 29, ticket_key: "TKT-0029", project: "nostromo-hq",
      title: "Already running Crew 1", status: "running",
      started_at: "2026-12-10T04:00:00+01:00", crew_id: "Crew 1",
      source: "autopilot", active_roles: ["dev"], current_stage: "DEV-C1",
      current_cycle: 1, pid: 44100, stage_history: [],
    }],
  },
  tickets: {
    status: "ok", error: null, total: 2,
    by_status: { open: 1, in_progress: 1 }, tickets: [tkt30, tkt29],
  },
};

const launchedCrew2 = {
  ticket_id: 30, ticket_key: "TKT-0030", project: "nostromo-hq",
  title: "Second parallel crew", status: "running",
  started_at: "2026-12-10T04:15:00+01:00", crew_id: "Crew 2",
  source: "ui", active_roles: ["boss"], current_stage: "BOSS-PLAN",
  pid: 55222, stage_history: [],
};

const docListeners = new Map();
const document = {
  body: createEl("body"),
  documentElement: createEl("html"),
  getElementById: (id) => ensureId(id),
  querySelectorAll: (sel) => {
    if (sel === ".tab-btn") return [byId.get("tab-overview"), byId.get("tab-boss")];
    return [];
  },
  querySelector: () => null,
  createElement: (tag) => createEl(tag),
  createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => ({
    nodeType: 11, children: [],
    appendChild(c) { this.children.push(c); return c; },
  }),
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};
const window = {
  document,
  location: { hash: "#boss" },
  history: { replaceState(_s, _t, url) { window.location.hash = url; } },
  innerWidth: 1440, innerHeight: 900, scrollY: 0,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  addEventListener: () => {}, requestAnimationFrame: (fn) => fn(),
};

async function fetch(url, opts = {}) {
  if (String(url).startsWith("/api/dashboard")) {
    return { ok: true, status: 200, json: async () => dashboardPayload };
  }
  if (String(url) === "/api/tickets/30" && (!opts.method || opts.method === "GET")) {
    const detail = { ...tkt30, description: "d", context: [] };
    return { ok: true, status: 200, json: async () => detail };
  }
  if (String(url) === "/api/tickets/30/start-crew" && opts.method === "POST") {
    return { ok: true, status: 202, json: async () => launchedCrew2 };
  }
  return { ok: false, status: 404, json: async () => ({}) };
}

const patched = js.replace(
  /(\}\)\(\);\s*)$/,
  "\nwindow.__qa = { renderCrewRuns };\n$1"
);
vm.runInNewContext(patched, {
  window, document, fetch, URLSearchParams, Intl, Date, Math, Number, String, Array, Object,
  Boolean, Set, Map, RegExp, JSON, Error, Promise, console, encodeURIComponent,
});

(async () => {
  for (const fn of docListeners.get("DOMContentLoaded") || []) fn();
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const beforePill = byId.get("tab-status-overview").textContent;
  byId.get("boss-start-crew-btn").dispatchEvent("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  const afterLaunch = {
    beforePill,
    pill: byId.get("tab-status-overview").textContent,
    badge: byId.get("overview-active-crews-badge").textContent,
    slots: byId.get("overview-active-crews-grid").children.map((c) => ({
      slot: c.getAttribute("data-crew-slot"),
      ticket: c.getAttribute("data-ticket-key"),
    })),
    launchNoticeVisible: !byId.get("boss-crew-notice").classList.contains("hidden"),
    launchNoticeText: byId.get("boss-crew-notice").textContent,
  };

  // Degraded/unavailable collector notice -> recovery clears notice while preserving 2 idle slots
  window.__qa.renderCrewRuns({
    status: "unavailable",
    error: "<img src=x onerror=alert(1)> collector offline",
    max_concurrent_crews: 2,
    runs: [],
  });
  const unavailableState = {
    noticeHidden: byId.get("overview-active-crews-notice").classList.contains("hidden"),
    noticeDanger: byId.get("overview-active-crews-notice").classList.contains("alert-danger"),
    noticeText: byId.get("overview-active-crews-notice").textContent,
    slotCount: byId.get("overview-active-crews-grid").children.length,
    pillHidden: byId.get("tab-status-overview").classList.contains("hidden"),
  };

  window.__qa.renderCrewRuns({
    status: "ok",
    error: null,
    max_concurrent_crews: 2,
    runs: [],
  });
  const recoveredState = {
    noticeHidden: byId.get("overview-active-crews-notice").classList.contains("hidden"),
    slotCount: byId.get("overview-active-crews-grid").children.length,
    badge: byId.get("overview-active-crews-badge").textContent,
  };

  console.log(JSON.stringify({ afterLaunch, unavailableState, recoveredState }));
})();
"""


def test_second_crew_optimistic_launch_and_collector_unavailable_recovery() -> None:
    """GÖDEL Probe 8 (Cycle 2): 1/2 -> 2/2 optimistic Boss launch & unavailable notice recovery."""
    res = _run_node(
        APP_JS_PATH.read_text(encoding="utf-8"),
        _SECOND_CREW_AND_RECOVERY_HARNESS,
    )
    launch = res["afterLaunch"]
    assert launch["beforePill"] == "1/2"
    assert launch["pill"] == "2/2"
    assert launch["badge"] == "2 / 2 Active"
    assert launch["slots"] == [
        {"slot": "Crew 1", "ticket": "TKT-0029"},
        {"slot": "Crew 2", "ticket": "TKT-0030"},
    ]
    assert launch["launchNoticeVisible"] is True
    assert "TKT-0030" in str(launch["launchNoticeText"])

    unavail = res["unavailableState"]
    assert unavail["noticeHidden"] is False
    assert unavail["noticeDanger"] is True
    assert "<img src=x onerror=alert(1)>" in str(unavail["noticeText"])
    assert unavail["slotCount"] == 2
    assert unavail["pillHidden"] is True

    recovered = res["recoveredState"]
    assert recovered["noticeHidden"] is True
    assert recovered["slotCount"] == 2
    assert recovered["badge"] == "Idle"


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
