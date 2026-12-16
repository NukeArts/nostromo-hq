"""Regression tests for TKT-0250: Project & Ticket click navigation in Libraries modal."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import read_bundled_css
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def test_tkt0250_css_affordances_tokens_and_mobile_targets() -> None:
    bundled_css = read_bundled_css(STATIC_DIR)
    for selector in (
        ".deps-project-toggle-btn",
        ".deps-project-open-btn",
        ".deps-project-link-btn",
        ".deps-cve-proj-chip",
        ".deps-cve-ticket-link",
        ".deps-ticket-links-group",
    ):
        assert selector in bundled_css, f"Missing {selector} in bundled CSS"
        assert f"{selector}:focus-visible" in bundled_css or selector == ".deps-ticket-links-group"

    for css_name in ("dependencies.css", "dependencies-cve.css"):
        css_src = (STATIC_DIR / "css" / css_name).read_text(encoding="utf-8")
        assert len(css_src.splitlines()) <= 800, f"{css_name} exceeded 800 lines"
        assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_src) is None
        assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_src) is None
        assert "999px" not in css_src

    # Verify mobile touch-target cascade: the last min-height rule for interactive controls
    # in dependencies-cve.css must apply min-height: 36px inside @media (max-width: 640px)
    # so unscoped base rules (e.g. .deps-project-open-btn { min-height: 28px }) cannot override it.
    cve_css = (STATIC_DIR / "css" / "dependencies-cve.css").read_text(encoding="utf-8")
    mobile_idx = cve_css.rfind("@media (max-width: 640px)")
    assert mobile_idx != -1, "Missing @media (max-width: 640px) block in dependencies-cve.css"
    mobile_block = cve_css[mobile_idx:]
    for mobile_sel in (
        ".deps-project-open-btn",
        ".deps-project-link-btn",
        ".deps-cve-proj-chip",
        ".deps-cve-ticket-link",
    ):
        assert mobile_sel in mobile_block, (
            f"{mobile_sel} must be included in dependencies-cve.css @media (max-width: 640px)"
        )
    assert "min-height: 36px;" in mobile_block


def test_tkt0250_project_ticket_navigation_history_scroll_lock_and_bubbling_in_node_vm() -> None:
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path()
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractBetween(startMarker, endMarker) {
  const s = fullJs.indexOf(startMarker);
  if (s === -1) throw new Error(`Missing start marker: ${startMarker}`);
  const e = endMarker ? fullJs.indexOf(endMarker, s) : fullJs.length;
  if (e === -1) throw new Error(`Missing end marker: ${endMarker}`);
  return fullJs.slice(s, e);
}

function extractFn(name) {
  const startRe = new RegExp(`(^|\\n)  function ${name}\\(`);
  const m = startRe.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  const startIdx = m.index + (m[1] ? m[1].length : 0);
  const endIdx = fullJs.indexOf("\n  }\n", startIdx);
  if (endIdx === -1) throw new Error(`Missing end of function ${name}`);
  return fullJs.slice(startIdx, endIdx + 4).trim();
}

const { createEl } = require(process.argv[2]);
const makeNode = (tag, id = "", classes = []) =>
  createEl(tag, id, {
    className: Array.isArray(classes) ? classes.join(" ") : classes,
    onFocus: (n) => {
      sandbox.document.activeElement = n;
    },
  });

const byId = Object.create(null);
function reg(tag, id, classes = [], attrs = {}) {
  const n = makeNode(tag, id, classes);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (id) byId[id] = n;
  return n;
}

const body = makeNode("body");
const docEl = makeNode("html");
const projectBackdrop = reg(
  "div",
  "project-overview-backdrop",
  ["project-modal-backdrop", "hidden"]
);
const projectModal = reg("div", "project-overview-modal", ["project-modal"]);
const projectCloseBtn = reg("button", "project-modal-close");
const depsBackdrop = reg(
  "div",
  "dependencies-backdrop",
  ["project-modal-backdrop", "deps-modal-backdrop", "hidden"]
);
const depsModal = reg("div", "dependencies-modal", ["project-modal", "deps-modal"]);
body.appendChild(projectBackdrop);
body.appendChild(depsBackdrop);

const overviewBtn = reg("button", "workspace-libraries-btn");
const projectBtn = reg("button", "project-modal-libraries-btn");
reg("button", "deps-modal-close");
reg("span", "deps-modal-count-meta");
reg("div", "deps-modal-error", ["hidden"]);
reg("button", "deps-kpi-unique");
reg("span", "deps-kpi-unique-val");
reg("span", "deps-kpi-unique-sub");
const kpiProjects = reg("button", "deps-kpi-projects");
reg("span", "deps-kpi-projects-val");
reg("span", "deps-kpi-projects-sub");
reg("button", "deps-kpi-drift");
reg("span", "deps-kpi-drift-val");
reg("span", "deps-kpi-drift-sub");
const kpiAdvisories = reg("button", "deps-kpi-advisories");
reg("span", "deps-kpi-advisories-val");
reg("span", "deps-kpi-advisories-sub");
reg("input", "deps-search-input");
const viewSwitch = reg("div", "deps-view-switch");
for (const mode of ["fleet", "projects", "advisories"]) {
  viewSwitch.appendChild(reg("button", "", ["metrics-window-btn"], { "data-deps-view": mode }));
}
reg("select", "deps-project-select");
reg("button", "deps-direct-toggle");
reg("button", "deps-drift-toggle");
reg("button", "deps-reset-filters-btn", ["hidden"]);
reg("div", "deps-ecosystem-filters");
const listBody = reg("div", "deps-list-body");

const depsPayload = {
  status: "ok",
  summary: {
    unique_packages: 2,
    total_direct: 2,
    total_transitive: 0,
    projects_scanned: 2,
    version_drift_count: 1,
    advisory_count: 1,
  },
  packages: [
    {
      name: "requests",
      normalized_name: "requests",
      ecosystem: "pypi",
      versions: ["2.31.0", "2.32.3"],
      projects: ["alpha", "beta"],
      project_versions: [
        {
          project: "alpha",
          version: "2.31.0",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
        {
          project: "beta",
          version: "2.32.3",
          is_direct: true,
          manifest: "uv.lock",
          source: "pypi.org",
        },
      ],
      is_direct: true,
      has_version_drift: true,
      manifests: ["requirements.txt", "uv.lock"],
    },
  ],
  projects: [
    {
      project: "alpha",
      path: "/ws/alpha",
      total_packages: 1,
      direct_count: 1,
      transitive_count: 0,
      version_drift_count: 1,
      ecosystems: { pypi: 1 },
      manifests: ["requirements.txt"],
    },
    {
      project: "beta",
      path: "/ws/beta",
      total_packages: 1,
      direct_count: 1,
      transitive_count: 0,
      version_drift_count: 1,
      ecosystems: { pypi: 1 },
      manifests: ["uv.lock"],
    },
  ],
};

const cvePayload = {
  status: "ok",
  running: false,
  last_scanned_at: "2026-12-14T01:00:00+01:00",
  packages_scanned: 1,
  projects_scanned: 2,
  ecosystems_scanned: ["pypi"],
  severity_counts: { critical: 1, high: 0, medium: 0, low: 0, unknown: 0, total: 1 },
  schedule: { cadence_label: "Daily 03:00", enabled: true, overnight_enabled: false },
  visited_sources: [],
  findings: [
    {
      id: "GHSA-9wx4-h78v-vm56",
      aliases: ["CVE-2024-35195"],
      ecosystem: "pypi",
      package: "requests",
      normalized_name: "requests",
      installed_versions: ["2.31.0"],
      fixed_version: "2.32.0",
      severity: "critical",
      cvss_score: 9.8,
      summary: "Requests verify bypass",
      projects: ["alpha", "beta"],
      manifests: ["requirements.txt"],
      is_new: true,
      ticket_id: "TKT-0999",
      sources: [
        {
          label: "OSV.dev",
          url: "https://osv.dev/vulnerability/GHSA-9wx4-h78v-vm56",
          kind: "osv",
          domain: "osv.dev",
          source_type: "OSV.dev",
        },
      ],
    },
  ],
};

const historyStack = [{}];
let historyIdx = 0;
let historyBackCalls = 0;
let historyReplaceCalls = 0;
let historyPushCalls = 0;
const ticketNavCalls = [];
const trackerFallbackCalls = [];
const fetchedProjects = [];

const historyObj = {
  get state() {
    return historyStack[historyIdx];
  },
  pushState(st) {
    historyPushCalls += 1;
    historyStack.splice(historyIdx + 1);
    historyStack.push(st);
    historyIdx = historyStack.length - 1;
  },
  replaceState(st) {
    historyReplaceCalls += 1;
    historyStack[historyIdx] = st;
  },
  back() {
    historyBackCalls += 1;
    if (historyIdx > 0) {
      historyIdx -= 1;
    }
  },
};

const sandbox = {
  console,
  URL,
  URLSearchParams,
  Map,
  Date,
  Set,
  Array,
  Object,
  Number,
  String,
  Boolean,
  Math,
  Error,
  state: {
    projectModalOpen: false,
    projectModalProject: null,
    projectModalHistoryPushed: false,
    projectModalRequestSeq: 0,
    projectModalTriggerEl: null,
    bossDialogueModalOpen: false,
    metricsReportModalOpen: false,
    archivedProjectsModalOpen: false,
    dependenciesModalOpen: false,
    dependenciesHistoryPushed: false,
    ignoringOverlayPopstate: false,
    designStudio: { open: false },
    boardLightbox: { open: false },
    uberAgent: { open: false, lightboxOpen: false },
  },
  els: {
    projectOverviewBackdrop: projectBackdrop,
    projectOverviewModal: projectModal,
    projectModalClose: projectCloseBtn,
    workspacesBody: null,
  },
  lastModalWindowInteractAt: 0,
  hideDarkTooltip() {},
  setCustomTooltip(node, tip, aria) {
    if (tip) node.setAttribute("data-tooltip", tip);
    if (aria) node.setAttribute("aria-label", aria);
  },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...items) { n.replaceChildren(...items); },
  el(tag, cls, txt) {
    const n = makeNode(tag, "", cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  },
  fetchProjectOverview(name) { fetchedProjects.push(name); },
  navigateToTicketKey(key, opts) { ticketNavCalls.push({ key, opts }); },
  openTicketInTracker(key) { trackerFallbackCalls.push(key); },
  fetch: async (url, opts = {}) => {
    if (url === "/api/dependencies") {
      return { ok: true, status: 200, json: async () => depsPayload };
    }
    if (url === "/api/dependencies/cve-status") {
      return { ok: true, status: 200, json: async () => cvePayload };
    }
    if (url === "/api/dependencies/remediate-drift" && opts.method === "POST") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          package: "requests",
          ecosystem: "pypi",
          target_version: "2.32.3",
          created_count: 2,
          reused_count: 0,
          error_count: 0,
          items: [
            { project: "alpha", ticket_id: "TKT-0998, TKT-0997", status: "created" },
          ],
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  },
  window: {
    history: historyObj,
  },
  document: {
    body,
    documentElement: docEl,
    activeElement: null,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    createDocumentFragment() {
      const f = makeNode("#fragment");
      Object.defineProperty(f, "firstChild", { get() { return f.children[0] || null; } });
      return f;
    },
    createTextNode(txt) {
      const t = makeNode("#text");
      t.textContent = String(txt);
      return t;
    },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
  },
};

vm.createContext(sandbox);
const mdCode = extractBetween("const MAX_MD_BLOCK_DEPTH =", "function buildMarkdownTable(");
const depsCode = extractBetween(
  "const DEPS_PREFETCH_TTL_MS =",
  "function bindDesignStudioEvents()"
);
const overlayRegistryCode = extractFn("getRegisteredModalOverlays");
const scrollLockCode = extractFn("syncModalBodyScrollLock");
const bodyLockCode = extractFn("syncModalBodyLock");
const openProjectCode = extractFn("openProjectOverviewModal");
const closeProjectCode = extractFn("closeProjectOverviewModal");

vm.runInContext(
  [
    overlayRegistryCode,
    scrollLockCode,
    bodyLockCode,
    openProjectCode,
    closeProjectCode,
    mdCode,
    depsCode,
  ].join("\n\n"),
  sandbox
);

function findNodes(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const ch of root.children || []) findNodes(ch, pred, out);
  return out;
}

(async () => {
  sandbox.bindDependenciesEvents();

  // 1. Open Libraries -> By Project -> verify single-target header (sibling buttons)
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  kpiProjects.click();

  const headers = findNodes(listBody, (n) => n.classList.contains("deps-project-header"));
  assert.strictEqual(headers.length, 2, "Expected 2 project group headers");
  assert.strictEqual(headers[0].tagName, "DIV", "Header container must be DIV, not BUTTON");
  const toggleBtn = headers[0].children.find((c) =>
    c.classList.contains("deps-project-toggle-btn")
  );
  const openBtn = headers[0].children.find((c) => c.classList.contains("deps-project-open-btn"));
  assert.ok(toggleBtn && toggleBtn.tagName === "BUTTON");
  assert.ok(openBtn && openBtn.tagName === "BUTTON");
  assert.strictEqual(
    findNodes(toggleBtn, (n) => n !== toggleBtn && n.tagName === "BUTTON").length,
    0,
    "Zero nested buttons inside accordion toggle"
  );
  assert.strictEqual(openBtn.getAttribute("data-tooltip"), "Open alpha project overview");

  // Open Project must not toggle accordion or call history.back(); keeps scroll-lock
  const wasExpandedBefore = toggleBtn.getAttribute("aria-expanded");
  assert.strictEqual(wasExpandedBefore, "false");
  let stopPropCalled = false;
  openBtn.dispatchEvent({
    type: "click",
    target: openBtn,
    stopPropagation() { stopPropCalled = true; },
  });
  assert.strictEqual(stopPropCalled, true);
  assert.strictEqual(
    vm.runInContext("depsUi.expandedProjects.has('alpha')", sandbox),
    false,
    "Accordion must not toggle"
  );
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(sandbox.state.projectModalOpen, true);
  assert.strictEqual(sandbox.state.projectModalProject, "alpha");
  assert.strictEqual(historyBackCalls, 0, "Zero stray history.back() on modal-to-modal jump");
  assert.ok(historyReplaceCalls >= 1, "replaceState cleaned __hqDependenciesModal");
  assert.strictEqual(body.classList.contains("is-modal-open"), true, "Scroll lock kept");
  assert.strictEqual(docEl.classList.contains("is-modal-open"), true);
  assert.strictEqual(fetchedProjects[0], "alpha");

  // 2. QA GODEL: Open Libraries from Project 'alpha' -> click 'beta' in package detail table
  projectBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(sandbox.state.dependenciesModalOpen, true);
  assert.strictEqual(sandbox.state.projectModalOpen, true);

  // Clear project filter so both alpha and beta appear in package detail table
  sandbox.resetDependenciesFilters({ preserveView: true });
  // Expand 'requests' row
  listBody.children[0].children[0].click();
  const betaLinkBtn = findNodes(
    listBody,
    (n) =>
      n.tagName === "BUTTON" &&
      n.classList.contains("deps-project-link-btn") &&
      n.getAttribute("data-project-nav") === "beta"
  )[0];
  assert.ok(betaLinkBtn, "Expected clickable beta button in package detail table");
  betaLinkBtn.click();
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(sandbox.state.projectModalOpen, true);
  assert.strictEqual(sandbox.state.projectModalProject, "beta");
  assert.strictEqual(historyBackCalls, 0, "Zero stray history.back() on Project A -> B jump");
  assert.strictEqual(body.classList.contains("is-modal-open"), true);

  // Browser Back after modal-to-modal jump closes Project B cleanly and clears scroll lock
  sandbox.closeProjectOverviewModal({ restoreFocus: true, fromPopstate: true });
  assert.strictEqual(sandbox.state.projectModalOpen, false);
  assert.strictEqual(body.classList.contains("is-modal-open"), false);
  assert.strictEqual(docEl.classList.contains("is-modal-open"), false);

  // 3. Multi-ticket drift badges (comma-separated) + ticket jump over Project 'alpha'
  sandbox.openProjectOverviewModal("alpha");
  projectBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  sandbox.resetDependenciesFilters({ preserveView: true });
  // Expand requests row and trigger Remediate Drift -> returns comma-separated "TKT-0998, TKT-0997"
  listBody.children[0].children[0].click();
  const driftBtn = findNodes(
    listBody,
    (n) => n.tagName === "BUTTON" && n.textContent.includes("Remediate Drift")
  )[0];
  assert.ok(driftBtn);
  driftBtn.click();
  await new Promise((r) => setTimeout(r, 20));

  const driftTicketBtns = findNodes(
    listBody,
    (n) => n.tagName === "BUTTON" && n.classList.contains("deps-cve-ticket-link")
  );
  // TKT-0998, TKT-0997 from drift + TKT-0999 from inline CVE block
  const ticketKeys = driftTicketBtns.map((b) => b.getAttribute("data-ticket-key"));
  assert.ok(ticketKeys.includes("TKT-0998"), "Discrete button for TKT-0998");
  assert.ok(ticketKeys.includes("TKT-0997"), "Discrete button for TKT-0997");
  assert.ok(ticketKeys.includes("TKT-0999"), "Discrete button for inline CVE TKT-0999");

  const tkt997Btn = driftTicketBtns.find((b) => b.getAttribute("data-ticket-key") === "TKT-0997");
  tkt997Btn.click();
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(sandbox.state.projectModalOpen, false, "Underlying Project modal closed");
  assert.strictEqual(body.classList.contains("is-modal-open"), false, "Scroll lock cleared");
  assert.strictEqual(docEl.classList.contains("is-modal-open"), false);
  assert.strictEqual(historyBackCalls, 0, "Zero stray history.back() on ticket navigation");
  assert.strictEqual(ticketNavCalls.length, 1);
  assert.strictEqual(ticketNavCalls[0].key, "TKT-0997");
  assert.strictEqual(ticketNavCalls[0].opts.updateHash, true);
  assert.strictEqual(ticketNavCalls[0].opts.pushHistory, true);

  // 4. Advisories view: clickable project chip + clickable CVE ticket button
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  kpiAdvisories.click();
  const cveProjChip = findNodes(
    listBody,
    (n) =>
      n.tagName === "BUTTON" &&
      n.classList.contains("deps-cve-proj-chip") &&
      n.getAttribute("data-project-nav") === "beta"
  )[0];
  assert.ok(cveProjChip, "Expected clickable project chip on CVE finding card");
  cveProjChip.click();
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(sandbox.state.projectModalOpen, true);
  assert.strictEqual(sandbox.state.projectModalProject, "beta");
  assert.strictEqual(historyBackCalls, 0);

  // Click CVE ticket button from Advisories card
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  kpiAdvisories.click();
  const cveTicketBtn = findNodes(
    listBody,
    (n) => n.tagName === "BUTTON" && n.getAttribute("data-ticket-key") === "TKT-0999"
  )[0];
  assert.ok(cveTicketBtn, "Expected clickable TKT-0999 button on Advisory card");
  cveTicketBtn.click();
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(sandbox.state.projectModalOpen, false);
  assert.strictEqual(body.classList.contains("is-modal-open"), false);
  assert.strictEqual(historyBackCalls, 0);
  assert.strictEqual(ticketNavCalls.length, 2);
  assert.strictEqual(ticketNavCalls[1].key, "TKT-0999");

  // 5. Fallback to openTicketInTracker when navigateToTicketKey is absent
  sandbox.navigateToTicketKey = undefined;
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  sandbox.navigateFromDependenciesToTicket("tkt-0250");
  assert.deepStrictEqual(trackerFallbackCalls, ["TKT-0250"]);
  assert.strictEqual(historyBackCalls, 0);

  console.log("NODE_VM_TKT0250_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path), str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"TKT-0250 Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_TKT0250_OK" in proc.stdout
