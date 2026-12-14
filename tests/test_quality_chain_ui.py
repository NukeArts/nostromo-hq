"""Static hygiene, CSS guardrails, and Node VM interactive UI tests for TKT-0144."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import read_assembled_index_html, read_bundled_css
from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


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


def test_tkt0144_modularity_css_tokens_hover_cls_and_xss_hygiene() -> None:
    """Verify <=800 line budgets, token-only CSS, zero hover CLS, and safe DOM sinks."""
    files = [
        Path("src/nostromo_hq/models/quality_chain.py"),
        Path("src/nostromo_hq/collectors/_quality_chain_state.py"),
        Path("src/nostromo_hq/collectors/quality_chain.py"),
        Path("src/nostromo_hq/routes/quality_chain.py"),
        Path("src/nostromo_hq/static/css/28-quality-chain.css"),
        Path("src/nostromo_hq/static/js/38l-quality-chain.js"),
        Path("src/nostromo_hq/static/partials/03-boss-and-agents.html"),
        Path("src/nostromo_hq/static/partials/04-modals-projects.html"),
        Path("src/nostromo_hq/static/js/09-render-project-modal-data.js"),
        Path("src/nostromo_hq/static/js/29-set-active-tab.js"),
        Path("src/nostromo_hq/static/js/31-bind-events.js"),
    ]
    for rel in files:
        lines = (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 800, f"{rel} exceeded 800-line modularity budget ({len(lines)})"

    css_text = (STATIC_DIR / "css" / "28-quality-chain.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_text) is None, "Hardcoded hex in CSS"
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_text) is None, "Hardcoded rgb/hsl in CSS"
    assert "999px" not in css_text, "Disallowed 999px radius in CSS"

    hover_blocks = re.findall(r":hover[^{]*\{([^}]*)\}", css_text, re.DOTALL)
    assert hover_blocks
    for block in hover_blocks:
        for prop in ("padding", "border-width", "margin", "font-size", "display"):
            assert not re.search(rf"\b{prop}\s*:", block), f"Hover CLS mutation '{prop}' found"

    bundled_css = read_bundled_css(STATIC_DIR)
    assert ".qc-meta-panel" in bundled_css
    assert ".qc-workflow-graph" in bundled_css

    js_text = (STATIC_DIR / "js" / "38l-quality-chain.js").read_text(encoding="utf-8")
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "eval(",
        "keydown",
        'setAttribute("title"',
        ".title =",
        '"wheel"',
        "'wheel'",
    ):
        assert forbidden not in js_text, f"Forbidden token {forbidden} in 38l-quality-chain.js"

    assembled = read_assembled_index_html(STATIC_DIR)
    for token in (
        'id="boss-quality-chain-panel"',
        'id="boss-qc-switcher"',
        'id="boss-qc-graph-frame"',
        'id="boss-qc-action-btn"',
        'id="project-modal-quality-chain-strip"',
        'id="project-modal-qc-badge"',
        'id="project-modal-qc-action-btn"',
    ):
        assert token in assembled, f"Missing {token} in assembled index.html"


def test_tkt0144_quality_chain_ui_behavior_in_node_vm() -> None:
    """Verify WORKFLOW graph rendering, Retrigger/Stop actions, modal sync, and XSS safety."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path(STATIC_DIR)
    chk = subprocess.run(
        [node, "--check", str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert chk.returncode == 0, f"app.js syntax error:\n{chk.stderr}"

    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const qcJs = fs.readFileSync(process.argv[1], "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { for (const c of cls) if (c) set.add(c); },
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
    toString() { return Array.from(set).join(" "); },
  };
}

function makeNode(tag, id = "", classes = []) {
  const attrs = Object.create(null);
  const listeners = Object.create(null);
  const cl = makeClassList(classes);
  const node = {
    tagName: tag.toUpperCase(),
    id,
    classList: cl,
    children: [],
    parentNode: null,
    textContent: "",
    disabled: false,
    tabIndex: 0,
    get className() { return cl.toString(); },
    set className(v) {
      const next = makeClassList(String(v || "").split(/\s+/).filter(Boolean));
      node.classList = next;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    appendChild(ch) { ch.parentNode = node; node.children.push(ch); return ch; },
    replaceChildren(...items) {
      node.children = [];
      for (const it of items) if (it) node.appendChild(it);
    },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    click() {
      if (node.disabled) return;
      for (const fn of listeners.click || []) fn({ target: node, preventDefault() {} });
    },
  };
  return node;
}

const byId = Object.create(null);
for (const [id, tag, cls] of [
  ["boss-quality-chain-panel", "div", ["qc-meta-panel", "hidden"]],
  ["boss-qc-dot", "span", ["alm-live-dot"]],
  ["boss-qc-summary", "span", []],
  ["boss-qc-commit-pill", "span", ["hidden"]],
  ["boss-qc-action-btn", "button", []],
  ["boss-qc-switcher", "div", []],
  ["boss-qc-graph-frame", "div", []],
  ["boss-qc-alert", "div", ["hidden"]],
  ["project-modal-quality-chain-strip", "section", []],
  ["project-modal-qc-badge", "span", []],
  ["project-modal-qc-commit", "span", []],
  ["project-modal-qc-action-btn", "button", []],
  ["project-modal-qc-subrow", "div", ["hidden"]],
  ["project-modal-qc-stages", "div", []],
  ["project-modal-qc-error", "div", ["hidden"]],
]) {
  byId[id] = makeNode(tag, id, cls);
}

const fetchCalls = [];
const payload = {
  active_count: 1,
  total_count: 2,
  chains: [
    {
      project: "live-app",
      running: true,
      stage: "security",
      trigger: "overnight",
      head_commit: "abcdef1234567890",
      last_clean_chain_commit: null,
      is_head_clean: false,
      started_at: "2026-12-14T01:00:00Z",
      stages: {
        refactor: {
          status: "done",
          rounds: 2,
          bounces: 1,
          started_at: "2026-12-14T01:00:00Z",
          finished_at: "2026-12-14T01:01:30Z",
          summary: "Clean · R2",
        },
        security: {
          status: "running",
          rounds: 1,
          bounces: 0,
          started_at: "2026-12-14T01:01:30Z",
          finished_at: null,
          summary: "R1 · auditing",
        },
        cve: { status: "pending", rounds: 0, bounces: 0, summary: null },
      },
      last_error: null,
    },
    {
      project: 'clean"><script>alert(1)</script>',
      running: false,
      stage: "clean",
      trigger: "manual",
      head_commit: "9876543210fedcba",
      last_clean_chain_commit: "9876543210fedcba",
      is_head_clean: true,
      stages: {
        refactor: { status: "done", rounds: 1, bounces: 0, summary: "Clean · R1" },
        security: { status: "done", rounds: 1, bounces: 0, summary: "Clean · R1" },
        cve: { status: "done", rounds: 1, bounces: 0, summary: "Clean · 0 advisories" },
      },
      last_error: null,
    },
  ],
};

function findNodes(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const ch of root.children || []) findNodes(ch, pred, out);
  return out;
}

const sandbox = {
  console, Object, Array, Set, Map, String, Number, Boolean, Math, Date, JSON, Error,
  encodeURIComponent,
  setInterval: () => 1,
  clearInterval: () => {},
  document: {
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
  },
  el(tag, cls, txt) {
    const n = makeNode(tag, "", cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...items) { n.replaceChildren(...items); },
  setCustomTooltip(n, tip) { if (tip) n.setAttribute("data-tooltip", tip); },
  computeElapsedSeconds() { return 90; },
  formatCompactElapsed(sec) { return `${Math.floor(sec / 60)}m ${sec % 60}s`; },
  syncCrewElapsedTicker() {},
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url, method: opts.method || "GET", body: opts.body || null });
    if (url === "/api/quality-chains") {
      return { ok: true, status: 200, json: async () => payload };
    }
    return { ok: true, status: 200, json: async () => ({ running: false }) };
  },
};

vm.createContext(sandbox);
vm.runInContext(qcJs, sandbox);

(async () => {
  sandbox.bindQualityChainEvents();
  sandbox.applyQualityChainsPayload(payload);

  assert.strictEqual(byId["boss-quality-chain-panel"].classList.contains("hidden"), false);
  assert.strictEqual(byId["boss-qc-switcher"].children.length, 2);

  // Selected project is live-app: 4 nodes, active security live timer, Stop Chain button
  const stageNodes = findNodes(
    byId["boss-qc-graph-frame"],
    (n) => n.getAttribute("data-qc-stage") !== null
  );
  assert.strictEqual(stageNodes.length, 4);
  assert.deepStrictEqual(
    stageNodes.map((n) => n.getAttribute("data-qc-stage")),
    ["refactor", "security", "cve", "clean"]
  );
  const liveTimers = findNodes(
    byId["boss-qc-graph-frame"],
    (n) => n.getAttribute("data-crew-elapsed-run") !== null
  );
  assert.strictEqual(liveTimers.length, 1);
  assert.strictEqual(byId["boss-qc-action-btn"].textContent, "Stop Chain");

  // Click Stop Chain -> POST /stop
  byId["boss-qc-action-btn"].click();
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(
    fetchCalls.some(
      (c) => c.url === "/api/projects/live-app/quality-chain/stop" && c.method === "POST"
    )
  );

  // Switch to clean project -> Retrigger Chain sends force=true
  byId["boss-qc-switcher"].children[1].click();
  assert.strictEqual(byId["boss-qc-action-btn"].textContent, "Retrigger Chain");
  assert.strictEqual(byId["boss-qc-action-btn"].getAttribute("data-qc-mode"), "retrigger");
  byId["boss-qc-action-btn"].click();
  await new Promise((r) => setTimeout(r, 10));
  const retriggerCall = fetchCalls.find(
    (c) => c.url.endsWith("/quality-chain/start") && c.method === "POST"
  );
  assert(retriggerCall, "Expected retrigger POST");
  assert.deepStrictEqual(JSON.parse(retriggerCall.body), { force: true, trigger: "manual" });

  // Project Overview modal sync
  sandbox.loadProjectQualityChain("live-app");
  assert.strictEqual(byId["project-modal-qc-badge"].textContent, "Security · Live");
  assert.strictEqual(byId["project-modal-qc-action-btn"].textContent, "Stop Chain");
  assert.strictEqual(byId["project-modal-qc-stages"].children.length, 3);

  console.log("QUALITY_CHAIN_UI_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    qc_js_path = STATIC_DIR / "js" / "38l-quality-chain.js"
    proc = subprocess.run(
        [node, "-e", script, str(qc_js_path)],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert proc.returncode == 0, f"Quality Chain UI VM failed:\n{proc.stdout}\n{proc.stderr}"
    assert "QUALITY_CHAIN_UI_OK" in proc.stdout
