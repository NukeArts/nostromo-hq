"""Static hygiene, dual-theme CSS, and Node VM interactive UI tests for TKT-0321."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_assembled_index_html,
    read_bundled_css,
)
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def test_info_guide_static_hygiene_manifest_tokens_and_line_budgets() -> None:
    """Verify semantic filenames, line budgets <= 800, pure CSS tokens, and zero unsafe DOM."""
    files_to_check = [
        Path("src/nostromo_hq/collectors/info_guide.py"),
        Path("src/nostromo_hq/routes/info_guide.py"),
        Path("src/nostromo_hq/static/partials/modals-info-guide.html"),
        Path("src/nostromo_hq/static/css/info-guide-modal.css"),
        Path("src/nostromo_hq/static/js/info-guide-modal.js"),
    ]
    for rel_path in files_to_check:
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert len(text.splitlines()) <= 800, f"{rel_path} exceeded 800 lines"

    assert "info-guide-modal.css" in CSS_BUNDLE_ORDER
    assert "info-guide-modal.js" in JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("info-guide-modal.js") < JS_BUNDLE_ORDER.index(
        "design-studio-events.js"
    )

    js_src = (STATIC_DIR / "js" / "info-guide-modal.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval("):
        assert forbidden not in js_src, f"Forbidden {forbidden} in info-guide-modal.js"
    assert '"wheel"' not in js_src and "'wheel'" not in js_src
    assert "syncModalBodyScrollLock" in js_src

    css_src = (STATIC_DIR / "css" / "info-guide-modal.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_src) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_src) is None
    assert "999px" not in css_src
    assert "overscroll-behavior: contain;" in css_src
    assert "@media (max-width: 760px)" in css_src
    assert "@media (max-width: 640px)" in css_src

    modal_html = (STATIC_DIR / "partials" / "modals-info-guide.html").read_text(encoding="utf-8")
    assert " title=" not in modal_html

    header_html = (STATIC_DIR / "partials" / "header.html").read_text(encoding="utf-8")
    assert 'id="header-info-guide-btn"' in header_html
    guide_btn_match = re.search(
        r'<button[^>]*id="header-info-guide-btn"[^>]*>', header_html, re.DOTALL
    )
    assert guide_btn_match is not None
    assert " title=" not in guide_btn_match.group(0)
    assert "data-tooltip=" in guide_btn_match.group(0)

    assembled_html = read_assembled_index_html(STATIC_DIR)
    assert 'id="info-guide-backdrop"' in assembled_html
    assert 'id="info-guide-modal"' in assembled_html
    assert ".ig-modal-backdrop" in read_bundled_css(STATIC_DIR)


def test_info_guide_modal_interactive_flows_desktop_and_mobile() -> None:
    """Exercise Quick TL;DR, Info Sheets filtering, Markdown reader, mobile Back, and Esc."""
    node_bin = _find_node_binary()
    if not node_bin:
        pytest.skip("node binary not available")

    app_js_path = materialized_app_js_path(STATIC_DIR)
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

const igStart = fullJs.indexOf("  const infoGuideUi = {");
assert(igStart !== -1, "Missing infoGuideUi block");
const igEnd = fullJs.indexOf("  function bindDesignStudioEvents()", igStart);
assert(igEnd !== -1, "Missing bindDesignStudioEvents boundary");
const igModule = fullJs.slice(igStart, igEnd);
const overlayRegistrySrc = extractFn("getRegisteredModalOverlays");
const handleKeydownSrc = extractFn("handleGlobalKeydown");

const { createEl } = require(process.argv[2]);
const makeNode = (tag, id = "", classes = []) =>
  createEl(tag, id, { className: Array.isArray(classes) ? classes.join(" ") : classes });

function collectText(node) {
  let out = node.textContent || "";
  for (const ch of node.children) out += " " + collectText(ch);
  return out;
}

function collectNodes(node, pred, out = []) {
  if (pred(node)) out.push(node);
  for (const ch of node.children) collectNodes(ch, pred, out);
  return out;
}

const byId = Object.create(null);
function reg(tag, id, classes = []) {
  const n = makeNode(tag, id, classes);
  byId[id] = n;
  return n;
}

const openBtn = reg("button", "header-info-guide-btn");
const backdrop = reg("div", "info-guide-backdrop", ["project-modal-backdrop", "hidden"]);
const modal = reg("div", "info-guide-modal", ["project-modal"]);
const closeBtn = reg("button", "ig-modal-close");
reg("span", "ig-modal-meta");
reg("div", "ig-modal-error", ["hidden"]);

const tabSwitch = reg("div", "ig-tab-switch");
const tabTldr = reg("button", "ig-tab-tldr", ["ig-tab-btn", "is-active"]);
tabTldr.setAttribute("data-ig-tab", "tldr");
const tabSheets = reg("button", "ig-tab-sheets", ["ig-tab-btn"]);
tabSheets.setAttribute("data-ig-tab", "sheets");
tabSwitch.appendChild(tabTldr);
tabSwitch.appendChild(tabSheets);

const panelTldr = reg("section", "ig-panel-tldr");
const tldrGrid = reg("div", "ig-tldr-grid");
const panelSheets = reg("section", "ig-panel-sheets", ["hidden"]);
panelSheets.setAttribute("data-ig-mobile-view", "list");

const archSection = reg("div", "ig-arch-section", ["hidden"]);
reg("span", "ig-arch-count");
const archGrid = reg("div", "ig-arch-grid");

const catFilters = reg("div", "ig-category-filters");
for (const cat of ["all", "playbook", "roles", "projects"]) {
  const b = makeNode("button", "", ["ig-cat-btn", ...(cat === "all" ? ["is-active"] : [])]);
  b.setAttribute("data-ig-category", cat);
  catFilters.appendChild(b);
}
const searchInput = reg("input", "ig-sheets-search");
const searchClearBtn = reg("button", "ig-search-clear-btn", ["hidden"]);
const sheetsList = reg("div", "ig-sheets-list");
const mobileBackBtn = reg("button", "ig-mobile-back-btn");
const readerHeader = reg("div", "ig-reader-header", ["hidden"]);
const readerTitle = reg("h3", "ig-reader-title");
reg("span", "ig-reader-category");
reg("p", "ig-reader-meta");
const readerContent = reg("div", "ig-reader-content");
const readerPane = reg("div", "ig-sheets-reader-pane");

const guidePayload = {
  generated_at: "2026-12-15T14:00:00Z",
  tldr_cards: [
    { id: "c1", title: "Crews vs. Audits", category: "Workflows", summary: "S1", bullets: ["B1"] },
    { id: "c2", title: "Autopilot & Pool", category: "Automation", summary: "S2", bullets: ["B2"] },
    { id: "c3", title: "Uber & IDE Sync", category: "Collab", summary: "S3", bullets: ["B3"] },
    { id: "c4", title: "Fan / Power", category: "Hardware", summary: "S4", bullets: ["B4"] },
    { id: "c5", title: "Quality & Quotas", category: "Ops", summary: "S5", bullets: ["B5"] },
    { id: "c6", title: "CLI & Shortcuts", category: "Reference", summary: "S6", bullets: ["B6"] },
  ],
  architecture_sheets: [
    {
      id: "arch-sheet1",
      filename: "nostromo-sheet1-software-factory-a4.jpg",
      title: "Software Factory Architecture (A4)",
      caption: "Multi-agent pipeline overview.",
      image_url: "/api/projects/nostromo-meta/screenshots/nostromo-sheet1-a4.jpg",
      download_url: "/api/projects/nostromo-meta/screenshots/nostromo-sheet1-a4.jpg",
      size_bytes: 4096,
    },
  ],
  sheets: [
    {
      id: "playbook-gemini",
      title: "Nostromo Playbook (GEMINI.md)",
      category: "playbook",
      tldr: "Core rules for all agents.",
      source_label: "~/.gemini/GEMINI.md",
      updated_at: "2026-12-15T12:00:00Z",
      size_bytes: 2048,
    },
    {
      id: "role-dev",
      title: "Developer Workflow",
      category: "roles",
      tldr: "Implements specs and tests.",
      source_label: "~/.gemini/workflows/dev.md",
      updated_at: "2026-12-15T12:00:00Z",
      size_bytes: 1024,
    },
  ],
};

let scrollLockCount = 0;
const historyStack = [];

const sandbox = {
  console,
  Date,
  setTimeout,
  clearTimeout,
  encodeURIComponent,
  window: {
    innerWidth: 1440,
    history: {
      state: null,
      pushState(st) {
        historyStack.push(st);
        this.state = st;
      },
      back() {
        historyStack.pop();
        this.state = historyStack[historyStack.length - 1] || null;
      },
    },
  },
  document: {
    activeElement: openBtn,
    getElementById(id) {
      return byId[id] || null;
    },
    createElement(tag) {
      return makeNode(tag);
    },
    createDocumentFragment() {
      return makeNode("fragment");
    },
  },
  state: {
    infoGuideModalOpen: false,
    infoGuideHistoryPushed: false,
    ignoringOverlayPopstate: false,
  },
  els: {},
  el(tag, className = "", text = "") {
    const node = makeNode(tag, "", className ? className.split(/\s+/) : []);
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  },
  clearNode(node) {
    node.children.length = 0;
    node.textContent = "";
  },
  hideDarkTooltip() {},
  syncModalBodyScrollLock() {
    scrollLockCount += 1;
  },
  trapModalTabFocus() {
    return false;
  },
  pushModalHistoryEntry(flagKey) {
    sandbox.window.history.pushState({ ...(sandbox.window.history.state || {}), [flagKey]: true });
    return true;
  },
  popModalHistoryEntry() {
    sandbox.window.history.back();
    return true;
  },
  renderMarkdownToFragment(md) {
    const frag = makeNode("fragment");
    frag.appendChild(sandbox.el("p", "rendered-md", md));
    return frag;
  },
  async fetch(url) {
    if (url === "/api/info-guide") {
      return { ok: true, status: 200, async json() { return guidePayload; } };
    }
    if (url === "/api/info-guide/sheets/playbook-gemini") {
      return {
        ok: true,
        status: 200,
        async json() {
          return { ...guidePayload.sheets[0], content_md: "# Playbook\nHello from playbook." };
        },
      };
    }
    if (url === "/api/info-guide/sheets/role-dev") {
      return {
        ok: true,
        status: 200,
        async json() {
          return { ...guidePayload.sheets[1], content_md: "# Dev\nWrite clean tests." };
        },
      };
    }
    return { ok: false, status: 404, async json() { return { detail: "Not found" }; } };
  },
};

vm.runInNewContext(
  `${overlayRegistrySrc}\n${igModule}\n${handleKeydownSrc}\nthis.__test = { ` +
    `bindInfoGuideEvents, handleGlobalKeydown, handleInfoGuidePopstate, infoGuideUi };`,
  sandbox
);

async function main() {
  const {
    bindInfoGuideEvents,
    handleGlobalKeydown,
    handleInfoGuidePopstate,
    infoGuideUi,
  } = sandbox.__test;
  bindInfoGuideEvents();

  // 1. Open Guide modal -> defaults to Quick TL;DR with 6 cards
  openBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(backdrop.classList.contains("hidden"), false, "Modal should be open");
  assert.strictEqual(infoGuideUi.activeTab, "tldr");
  assert.strictEqual(tldrGrid.children.length, 6, "Should render 6 Quick TL;DR cards");
  assert(scrollLockCount >= 1, "Should lock body scroll");

  // 2. Switch to Info Sheets -> renders Architecture gallery + auto-loads first sheet on desktop
  tabSheets.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(panelTldr.classList.contains("hidden"), true);
  assert.strictEqual(panelSheets.classList.contains("hidden"), false);
  assert.strictEqual(archSection.classList.contains("hidden"), false, "Arch section visible");
  const openFullLinks = collectNodes(
    archGrid,
    (n) => n.tagName === "A" && n.textContent === "Open Full Size"
  );
  assert.strictEqual(openFullLinks.length, 1);
  assert.strictEqual(openFullLinks[0].rel, "noopener noreferrer");
  assert.strictEqual(openFullLinks[0].target, "_blank");
  assert(collectText(readerContent).includes("Hello from playbook."), "Auto-loaded first sheet");

  // 3. Filter by Roles category
  const rolesBtn = catFilters.children.find((b) => b.getAttribute("data-ig-category") === "roles");
  rolesBtn.dispatchEvent({ type: "click" });
  assert.strictEqual(sheetsList.children.length, 1, "Roles filter should show 1 sheet");
  assert(collectText(sheetsList).includes("Developer Workflow"));

  // 4. Search with no match shows empty state + Clear filters
  searchInput.value = "zzzz-no-match";
  searchInput.dispatchEvent({ type: "input" });
  assert(collectText(sheetsList).includes("No info sheets matched"));

  // Clear search
  searchClearBtn.dispatchEvent({ type: "click" });
  assert.strictEqual(searchInput.value, "");

  // 5. Mobile drill-down + popstate Back behavior
  sandbox.window.innerWidth = 390;
  const allBtn = catFilters.children.find((b) => b.getAttribute("data-ig-category") === "all");
  allBtn.dispatchEvent({ type: "click" });
  const devRow = sheetsList.children.find((b) => b.getAttribute("data-sheet-id") === "role-dev");
  devRow.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "reader");
  assert(collectText(readerContent).includes("Write clean tests."));

  // Browser back steps from reader -> list without closing modal
  const handledReaderBack = handleInfoGuidePopstate({ __hqInfoGuideModal: true });
  assert.strictEqual(handledReaderBack, true);
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "list");
  assert.strictEqual(backdrop.classList.contains("hidden"), false, "Modal stays open on back");

  // 6. Esc closes modal
  handleGlobalKeydown({ key: "Escape" });
  assert.strictEqual(backdrop.classList.contains("hidden"), true, "Esc should close modal");
  assert.strictEqual(sandbox.state.infoGuideModalOpen, false);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(app_js_path), str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
