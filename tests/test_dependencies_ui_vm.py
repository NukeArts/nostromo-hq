"""Static hygiene, dual-theme, and Node VM interactive UI tests for TKT-0142."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import (
    read_assembled_index_html,
    read_bundled_css,
)
from tests._static_bundle import materialized_app_js_path

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def test_frontend_static_hygiene_dual_theme_and_modularity() -> None:
    files_to_check = [
        Path("src/nostromo_hq/models/dependencies.py"),
        Path("src/nostromo_hq/collectors/dependencies.py"),
        Path("src/nostromo_hq/collectors/dependencies_parsers.py"),
        Path("src/nostromo_hq/collectors/dependencies_parsers_extra.py"),
        Path("src/nostromo_hq/collectors/dependencies_sbom.py"),
        Path("src/nostromo_hq/routes/dependencies.py"),
        Path("src/nostromo_hq/static/partials/05c-modal-dependencies.html"),
        Path("src/nostromo_hq/static/css/25-dependencies.css"),
        Path("src/nostromo_hq/static/js/38g-dependencies.js"),
        Path("src/nostromo_hq/static/js/38h-dependencies-render.js"),
    ]
    repo_root = Path(__file__).resolve().parents[1]
    for rel_path in files_to_check:
        text = (repo_root / rel_path).read_text(encoding="utf-8")
        assert len(text.splitlines()) <= 800, f"{rel_path} exceeded 800 lines"

    # JS XSS & wheel-hijack guardrails
    for js_name in ("38g-dependencies.js", "38h-dependencies-render.js"):
        js_src = (STATIC_DIR / "js" / js_name).read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "keydown"):
            assert forbidden not in js_src, f"Forbidden {forbidden} in {js_name}"
        assert '"wheel"' not in js_src and "'wheel'" not in js_src

    # CSS dual-theme tokens, layout geometry, & concentric radii guardrails
    css_src = (STATIC_DIR / "css" / "25-dependencies.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_src) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_src) is None
    assert "999px" not in css_src
    assert "z-index: 1020;" in css_src
    assert "overscroll-behavior: contain;" in css_src
    assert "max-width: min(1120px, 95vw);" in css_src
    assert "flex-shrink: 0;" in css_src
    assert ".deps-detail-table-wrap" in css_src
    assert ".deps-toggle-btn.is-drift-active:hover" in css_src

    # HTML zero native title="..." tooltips
    modal_html = (STATIC_DIR / "partials" / "05c-modal-dependencies.html").read_text(
        encoding="utf-8"
    )
    assert " title=" not in modal_html
    assembled_html = read_assembled_index_html(STATIC_DIR)
    assert 'id="workspace-libraries-btn"' in assembled_html
    assert 'id="project-modal-libraries-btn"' in assembled_html
    assert 'id="dependencies-backdrop"' in assembled_html
    assert ".deps-modal-backdrop" in read_bundled_css(STATIC_DIR)


def test_frontend_dependencies_modal_interactions_escape_stack_and_xss_in_node_vm() -> None:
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
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { for (const c of cls) set.add(c); },
    remove(...cls) { for (const c of cls) set.delete(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function makeNode(tag, id = "", classes = []) {
  const listeners = Object.create(null);
  const attrs = Object.create(null);
  const node = {
    tagName: tag.toUpperCase(),
    nodeType: 1,
    id,
    className: classes.join(" "),
    classList: makeClassList(classes),
    children: [],
    parentNode: null,
    textContent: "",
    value: "",
    hidden: false,
    disabled: false,
    focused: false,
    isConnected: true,
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    removeAttribute(k) { delete attrs[k]; },
    appendChild(child) {
      child.parentNode = node;
      node.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = node.children.indexOf(child);
      if (idx >= 0) node.children.splice(idx, 1);
      child.parentNode = null;
    },
    remove() {
      if (node.parentNode) node.parentNode.removeChild(node);
    },
    replaceChildren(...items) {
      node.children = [];
      for (const it of items) node.appendChild(it);
    },
    addEventListener(type, fn) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(fn);
    },
    click() {
      const ev = { target: node, preventDefault() {}, stopPropagation() {} };
      for (const fn of listeners.click || []) fn(ev);
    },
    dispatch(type, ev = {}) {
      const payload = { target: node, preventDefault() {}, stopPropagation() {}, ...ev };
      for (const fn of listeners[type] || []) fn(payload);
    },
    focus() { node.focused = true; sandbox.document.activeElement = node; },
    querySelectorAll(sel) {
      const out = [];
      const walk = (cur) => {
        for (const ch of cur.children) {
          if (
            (sel === "[data-deps-view]" && ch.getAttribute("data-deps-view") !== null) ||
            (sel === "[data-deps-eco]" && ch.getAttribute("data-deps-eco") !== null) ||
            (sel === ".project-modal-backdrop, .boss-dialogue-modal-backdrop" &&
              (ch.classList.contains("project-modal-backdrop") ||
                ch.classList.contains("boss-dialogue-modal-backdrop")))
          ) {
            out.push(ch);
          }
          walk(ch);
        }
      };
      walk(node);
      return out;
    },
  };
  return node;
}

const byId = Object.create(null);
function reg(tag, id, classes = [], attrs = {}) {
  const n = makeNode(tag, id, classes);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (id) byId[id] = n;
  return n;
}

const body = makeNode("body");
const docEl = makeNode("html");
const projectBackdrop = reg("div", "project-overview-backdrop", ["project-modal-backdrop"]);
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
const exportCdxBtn = reg("button", "deps-export-cyclonedx-btn");
const exportCsvBtn = reg("button", "deps-export-csv-btn");
reg("button", "deps-kpi-unique");
reg("span", "deps-kpi-unique-val");
reg("span", "deps-kpi-unique-sub");
const kpiProjects = reg("button", "deps-kpi-projects");
reg("span", "deps-kpi-projects-val");
reg("span", "deps-kpi-projects-sub");
const kpiDrift = reg("button", "deps-kpi-drift");
reg("span", "deps-kpi-drift-val");
reg("span", "deps-kpi-drift-sub");
reg("span", "deps-kpi-advisories-val");
const searchInput = reg("input", "deps-search-input");
const viewSwitch = reg("div", "deps-view-switch");
viewSwitch.appendChild(
  reg("button", "", ["metrics-window-btn", "is-active"], { "data-deps-view": "fleet" })
);
viewSwitch.appendChild(
  reg("button", "", ["metrics-window-btn"], { "data-deps-view": "projects" })
);
const projectSelect = reg("select", "deps-project-select");
const directToggle = reg("button", "deps-direct-toggle");
const driftToggle = reg("button", "deps-drift-toggle");
const resetBtn = reg("button", "deps-reset-filters-btn", ["hidden"]);
const ecoFilters = reg("div", "deps-ecosystem-filters");
for (const eco of ["all", "pypi", "npm", "go", "crates", "maven", "containers", "cdn"]) {
  ecoFilters.appendChild(reg("button", "", ["deps-eco-btn"], { "data-deps-eco": eco }));
}
const listBody = reg("div", "deps-list-body");
const refreshBtn = reg("button", "refresh-btn");
let refreshClicked = 0;
refreshBtn.addEventListener("click", () => { refreshClicked += 1; });

const samplePayload = {
  status: "ok",
  generated_at: "2026-12-14T01:00:00+01:00",
  workspace_dir: "/tmp/ws",
  project_filter: null,
  summary: {
    unique_packages: 3,
    total_direct: 2,
    total_transitive: 1,
    projects_scanned: 2,
    version_drift_count: 1,
    advisory_count: 0,
    ecosystems: { pypi: 2, npm: 0, go: 0, crates: 0, maven: 0, containers: 0, cdn: 1 },
  },
  packages: [
    {
      name: "pyyaml",
      normalized_name: "pyyaml",
      ecosystem: "pypi",
      versions: ["6.0.1", "6.0.2"],
      projects: ["alpha", "beta"],
      project_versions: [
        {
          project: "alpha",
          version: "6.0.1",
          is_direct: true,
          manifest: "uv.lock",
          source: "pypi.org",
        },
        {
          project: "beta",
          version: "6.0.2",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
      ],
      is_direct: true,
      has_version_drift: true,
      source: "pypi.org",
      manifests: ["requirements.txt", "uv.lock"],
    },
    {
      name: "starlette",
      normalized_name: "starlette",
      ecosystem: "pypi",
      versions: ["0.41.0"],
      projects: ["alpha"],
      project_versions: [
        {
          project: "alpha",
          version: "0.41.0",
          is_direct: false,
          manifest: "uv.lock",
          source: "pypi.org",
        },
      ],
      is_direct: false,
      has_version_drift: false,
      source: "pypi.org",
      manifests: ["uv.lock"],
    },
    {
      name: "<img src=x onerror=alert(1)>",
      normalized_name: "<img src=x onerror=alert(1)>",
      ecosystem: "cdn",
      versions: ["1.0.0"],
      projects: ["beta"],
      project_versions: [
        {
          project: "beta",
          version: "1.0.0",
          is_direct: true,
          manifest: "index.html",
          source: "evil.cdn",
        },
      ],
      is_direct: true,
      has_version_drift: false,
      source: "evil.cdn",
      manifests: ["index.html"],
    },
  ],
  projects: [
    {
      project: "alpha",
      path: "/tmp/ws/alpha",
      total_packages: 2,
      direct_count: 1,
      transitive_count: 1,
      version_drift_count: 1,
      ecosystems: { pypi: 2 },
      manifests: ["uv.lock"],
      packages: [],
    },
    {
      project: "beta",
      path: "/tmp/ws/beta",
      total_packages: 2,
      direct_count: 2,
      transitive_count: 0,
      version_drift_count: 1,
      ecosystems: { pypi: 1, cdn: 1 },
      manifests: ["index.html", "requirements.txt"],
      packages: [],
    },
  ],
  warnings: [],
};

let projectCloseCalls = 0;
let historyPushes = 0;
let historyBacks = 0;
let exportedUrls = [];

const sandbox = {
  console,
  URLSearchParams,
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
    projectModalOpen: true,
    projectModalProject: "alpha",
    bossDialogueModalOpen: false,
    metricsReportModalOpen: false,
    archivedProjectsModalOpen: false,
    dependenciesModalOpen: false,
    dependenciesHistoryPushed: false,
    ignoringOverlayPopstate: false,
    isRefreshing: false,
    designStudio: { open: false },
    boardLightbox: { open: false },
    uberAgent: { open: false, lightboxOpen: false },
  },
  els: { refreshBtn },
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
  closeProjectOverviewModal() { projectCloseCalls += 1; },
  fetch: async () => ({ ok: true, status: 200, json: async () => samplePayload }),
  window: {
    history: {
      state: {},
      pushState() { historyPushes += 1; },
      back() { historyBacks += 1; },
    },
    open(u) { exportedUrls.push(u); },
    location: { assign(u) { exportedUrls.push(u); } },
  },
  document: {
    body,
    documentElement: docEl,
    activeElement: null,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) {
      const n = makeNode(tag);
      if (tag === "a") {
        n.click = () => { exportedUrls.push(n.href); };
      }
      return n;
    },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
  },
};

vm.createContext(sandbox);
const depsCode = extractBetween(
  "const DEPS_PREFETCH_TTL_MS =",
  "function bindDesignStudioEvents()"
);
const scrollLockCode = extractFn("syncModalBodyScrollLock");
const bodyLockCode = extractFn("syncModalBodyLock");
const isEditableCode = extractFn("isEditableElement");
const globalKeydownCode = extractFn("handleGlobalKeydown");

vm.runInContext(
  [scrollLockCode, bodyLockCode, isEditableCode, globalKeydownCode, depsCode].join("\n\n"),
  sandbox
);

(async () => {
  sandbox.bindDependenciesEvents();

  // 1. Open from Project Overview modal -> pre-filtered to 'alpha'
  projectBtn.click();
  await new Promise((r) => setTimeout(r, 10));

  assert.strictEqual(sandbox.state.dependenciesModalOpen, true);
  assert.strictEqual(depsBackdrop.classList.contains("hidden"), false);
  assert.strictEqual(body.classList.contains("is-modal-open"), true);
  assert.strictEqual(docEl.classList.contains("is-modal-open"), true);
  assert.strictEqual(overviewBtn.textContent, "Libraries · 3");
  assert.strictEqual(projectSelect.value, "alpha");
  assert.strictEqual(listBody.children.length, 2, "alpha has pyyaml + starlette");

  // 2. Direct Only filter narrows alpha to 1 row (pyyaml)
  directToggle.click();
  assert.strictEqual(listBody.children.length, 1);
  assert.strictEqual(directToggle.getAttribute("aria-pressed"), "true");

  // 3. Reset clears filters and renders XSS package name purely via textContent
  resetBtn.click();
  assert.strictEqual(listBody.children.length, 3);
  const xssRow = listBody.children[2];
  const xssName = xssRow.children[0].children[0].children[1].textContent;
  assert.strictEqual(xssName, "<img src=x onerror=alert(1)>");

  // 4. Expand first row -> shows inset detail panel
  const firstTrigger = listBody.children[0].children[0];
  firstTrigger.click();
  assert.strictEqual(listBody.children[0].classList.contains("is-expanded"), true);
  assert.strictEqual(listBody.children[0].children.length, 2);

  // 5. Switch to By Project view and filter by Drift Only
  kpiProjects.click();
  assert.strictEqual(listBody.children.length, 2, "2 project groups");
  kpiDrift.click();
  assert.strictEqual(driftToggle.getAttribute("aria-pressed"), "true");

  // 6. Export URLs reflect active filters
  exportCdxBtn.click();
  exportCsvBtn.click();
  assert.ok(
    exportedUrls[0].includes("format=cyclonedx") && exportedUrls[0].includes("drift_only=true")
  );
  assert.ok(
    exportedUrls[1].includes("format=csv") && exportedUrls[1].includes("drift_only=true")
  );

  // 7. Global 'r' shortcut is suppressed while modal is open
  sandbox.handleGlobalKeydown({ key: "r", target: searchInput, preventDefault() {} });
  assert.strictEqual(refreshClicked, 0);

  // 8. Escape closes Dependencies first, restores focus, keeps Project Overview scroll-locked
  sandbox.handleGlobalKeydown({ key: "Escape", target: searchInput, preventDefault() {} });
  assert.strictEqual(sandbox.state.dependenciesModalOpen, false);
  assert.strictEqual(depsBackdrop.classList.contains("hidden"), true);
  assert.strictEqual(projectCloseCalls, 0, "Project Overview must remain open");
  assert.strictEqual(projectBtn.focused, true, "Focus restored to trigger button");
  assert.strictEqual(
    body.classList.contains("is-modal-open"),
    true,
    "Scroll lock preserved for Project Overview"
  );
  assert.strictEqual(docEl.classList.contains("is-modal-open"), true);
  assert.strictEqual(historyPushes, 1);
  assert.strictEqual(historyBacks, 1);

  console.log("NODE_VM_DEPS_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_DEPS_OK" in proc.stdout

    syntax_check = subprocess.run(
        [node, "--check", str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert syntax_check.returncode == 0, f"Bundled app.js syntax error:\n{syntax_check.stderr}"
