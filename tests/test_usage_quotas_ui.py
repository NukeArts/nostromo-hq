"""Static hygiene, dual-theme CSS, and Node VM interactive UI tests for TKT-0219."""

from __future__ import annotations

import re
import shutil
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


def test_usage_quotas_static_hygiene_manifest_tokens_and_line_budgets() -> None:
    """Verify semantic filenames, line budgets <= 800, pure CSS tokens, and zero unsafe DOM."""
    files_to_check = [
        Path("src/nostromo_hq/models/usage_quotas.py"),
        Path("src/nostromo_hq/collectors/usage_quotas.py"),
        Path("src/nostromo_hq/collectors/usage_quotas_codex.py"),
        Path("src/nostromo_hq/collectors/usage_quotas_transcripts.py"),
        Path("src/nostromo_hq/routes/usage_quotas.py"),
        Path("src/nostromo_hq/static/partials/05d-modal-usage-quotas.html"),
        Path("src/nostromo_hq/static/css/usage-quotas-modal.css"),
        Path("src/nostromo_hq/static/js/usage-quotas-modal.js"),
    ]
    for rel_path in files_to_check:
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        assert len(text.splitlines()) <= 800, f"{rel_path} exceeded 800 lines"

    assert (
        len(
            (REPO_ROOT / "src/nostromo_hq/collectors/usage_quotas_codex.py")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        <= 300
    )
    assert (
        len((STATIC_DIR / "js" / "usage-quotas-modal.js").read_text(encoding="utf-8").splitlines())
        <= 780
    )
    assert (
        len(
            (STATIC_DIR / "css" / "usage-quotas-modal.css").read_text(encoding="utf-8").splitlines()
        )
        <= 650
    )

    assert "usage-quotas-modal.css" in CSS_BUNDLE_ORDER
    assert "usage-quotas-modal.js" in JS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("usage-quotas-modal.js") < JS_BUNDLE_ORDER.index(
        "design-studio-events.js"
    )

    js_src = (STATIC_DIR / "js" / "usage-quotas-modal.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "keydown"):
        assert forbidden not in js_src, f"Forbidden {forbidden} in usage-quotas-modal.js"
    assert '"wheel"' not in js_src and "'wheel'" not in js_src
    assert "syncModalBodyScrollLock" in js_src

    css_src = (STATIC_DIR / "css" / "usage-quotas-modal.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_src) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", css_src) is None
    assert "999px" not in css_src
    assert "overscroll-behavior: contain;" in css_src
    assert ".uq-pool-openai" in css_src
    assert "font-variant-numeric: tabular-nums;" in css_src
    assert "@media (max-width: 960px)" in css_src
    assert "@media (max-width: 640px)" in css_src

    modal_html = (STATIC_DIR / "partials" / "05d-modal-usage-quotas.html").read_text(
        encoding="utf-8"
    )
    assert " title=" not in modal_html

    assembled_html = read_assembled_index_html(STATIC_DIR)
    assert 'id="overview-usage-quotas-btn"' in assembled_html
    assert 'id="usage-quotas-backdrop"' in assembled_html
    assert 'id="usage-quotas-modal"' in assembled_html
    assert ".uq-modal-backdrop" in read_bundled_css(STATIC_DIR)


def test_usage_quotas_modal_interactions_and_xss_safety_in_node_vm() -> None:
    """Exercise open, window switch, Refresh Quota, XSS escaping, Escape & backdrop close."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path()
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

const uqStart = fullJs.indexOf("  const usageQuotasUi = {");
assert(uqStart !== -1, "Missing usageQuotasUi block");
const uqEnd = fullJs.indexOf("  function bindDesignStudioEvents()", uqStart);
assert(uqEnd !== -1, "Missing bindDesignStudioEvents boundary");
const uqModule = fullJs.slice(uqStart, uqEnd);
const handleKeydownSrc = extractFn("handleGlobalKeydown");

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
    style: {},
    disabled: false,
    focused: false,
    isConnected: true,
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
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
      return child;
    },
    addEventListener(type, fn) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(fn);
    },
    dispatchEvent(type, ev = {}) {
      for (const fn of (listeners[type] || [])) fn(ev);
    },
    click() { node.dispatchEvent("click", { target: node, preventDefault() {} }); },
    focus() { node.focused = true; },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.children) {
          if (sel === "[data-uq-window]" && ch.getAttribute("data-uq-window")) out.push(ch);
          walk(ch);
        }
      };
      walk(node);
      return out;
    },
  };
  Object.defineProperty(node, "firstChild", {
    get() { return node.children.length > 0 ? node.children[0] : null; },
  });
  return node;
}

function collectText(node) {
  let out = node.textContent || "";
  for (const ch of node.children) out += " " + collectText(ch);
  return out;
}

const byId = Object.create(null);
function reg(tag, id, classes = []) {
  const n = makeNode(tag, id, classes);
  byId[id] = n;
  return n;
}

const openBtn = reg("button", "overview-usage-quotas-btn");
const backdrop = reg("div", "usage-quotas-backdrop", ["project-modal-backdrop", "hidden"]);
const modal = reg("div", "usage-quotas-modal", ["project-modal"]);
const closeBtn = reg("button", "uq-modal-close");
reg("span", "uq-modal-meta");
const winSwitch = reg("div", "uq-window-switch");
const btn6h = makeNode("button", "", ["metrics-window-btn"]);
btn6h.setAttribute("data-uq-window", "6h");
const btn24h = makeNode("button", "", ["metrics-window-btn", "is-active"]);
btn24h.setAttribute("data-uq-window", "24h");
const btn7d = makeNode("button", "", ["metrics-window-btn"]);
btn7d.setAttribute("data-uq-window", "7d");
winSwitch.appendChild(btn6h);
winSwitch.appendChild(btn24h);
winSwitch.appendChild(btn7d);
const refreshQuotaBtn = reg("button", "uq-refresh-quota-btn");
reg("div", "uq-modal-error", ["hidden"]);
reg("span", "uq-quota-status-meta");
const quotaGrid = reg("div", "uq-quota-grid");
const kpiTokensVal = reg("span", "uq-kpi-tokens-val");
reg("span", "uq-kpi-tokens-sub");
const kpiCacheVal = reg("span", "uq-kpi-cache-val");
reg("span", "uq-kpi-cache-sub");
const kpiPoolVal = reg("span", "uq-kpi-pool-val");
const kpiPoolSub = reg("span", "uq-kpi-pool-sub");
const kpiTurnsVal = reg("span", "uq-kpi-turns-val");
reg("span", "uq-kpi-turns-sub");
reg("span", "uq-crews-meta");
const crewsBody = reg("div", "uq-crews-body");
reg("span", "uq-models-meta");
const modelsBody = reg("div", "uq-models-body");
reg("span", "uq-tickets-meta");
const ticketsBody = reg("div", "uq-tickets-body");

const fetchedUrls = [];
let scrollLockCalls = 0;
let jumpedTicket = null;

const payload = {
  status: "ok",
  window: "24h",
  generated_at: "2026-12-14T12:00:00Z",
  quota: {
    status: "ok",
    fetched_at: "2026-12-14T12:00:00Z",
    cached: true,
    error: null,
    buckets: [
      {
        provider_group: "Gemini Models",
        window_label: "Weekly Limit Remaining",
        remaining_pct: 70,
        used_pct: 30,
        resets_at: "2026-12-19 22:51 CET",
        severity: "ok",
      },
      {
        provider_group: "Claude and GPT models",
        window_label: "Five Hour Limit Remaining",
        remaining_pct: 12,
        used_pct: 88,
        resets_at: null,
        severity: "danger",
      },
      {
        provider_group: "OpenAI Codex (Plus)",
        window_label: "Weekly Limit Remaining",
        remaining_pct: 64,
        used_pct: 36,
        resets_at: "2026-12-21T12:00:34Z",
        severity: "ok",
      },
    ],
  },
  totals: {
    sessions: 6,
    turns: 42,
    input_tokens: 100000,
    cache_read_tokens: 400000,
    output_tokens: 50000,
    total_tokens: 550000,
    cache_hit_pct: 80.0,
  },
  pools: [
    { pool: "gemini", label: "Gemini", turns: 25, total_tokens: 357500, share_pct: 65.0 },
    { pool: "claude", label: "Claude", turns: 10, total_tokens: 110000, share_pct: 20.0 },
    { pool: "openai", label: "OpenAI Codex", turns: 7, total_tokens: 82500, share_pct: 15.0 },
  ],
  crews: [
    {
      crew_id: "Crew 1",
      active: true,
      active_ticket_key: "TKT-0219",
      primary_pool: "gemini",
      sessions: 3,
      tickets_count: 2,
      turns: 25,
      input_tokens: 65000,
      cache_read_tokens: 260000,
      output_tokens: 32500,
      total_tokens: 357500,
      cache_hit_pct: 80.0,
      share_pct: 65.0,
      models_used: ["gemini-4-neon-high"],
    },
    {
      crew_id: "Crew 2",
      active: false,
      active_ticket_key: null,
      primary_pool: "openai",
      sessions: 1,
      tickets_count: 1,
      turns: 7,
      input_tokens: 15000,
      cache_read_tokens: 60000,
      output_tokens: 7500,
      total_tokens: 82500,
      cache_hit_pct: 80.0,
      share_pct: 15.0,
      models_used: ["gpt-6.3-astra"],
    },
    {
      crew_id: "IDE / Other",
      active: false,
      active_ticket_key: null,
      primary_pool: "claude",
      sessions: 2,
      tickets_count: 1,
      turns: 10,
      input_tokens: 20000,
      cache_read_tokens: 80000,
      output_tokens: 10000,
      total_tokens: 110000,
      cache_hit_pct: 80.0,
      share_pct: 20.0,
      models_used: ["<script>alert(1)</script>"],
    },
  ],
  models: [
    {
      model: "<script>alert(1)</script>",
      pool: "claude",
      turns: 10,
      input_tokens: 20000,
      cache_read_tokens: 80000,
      output_tokens: 10000,
      total_tokens: 110000,
      share_pct: 20.0,
    },
    {
      model: "gpt-6.3-astra",
      pool: "openai",
      turns: 7,
      input_tokens: 15000,
      cache_read_tokens: 60000,
      output_tokens: 7500,
      total_tokens: 82500,
      share_pct: 15.0,
    },
  ],
  top_tickets: [
    {
      ticket_key: "TKT-0219",
      project: "<img src=x onerror=alert(2)>",
      crew_id: "Crew 1",
      turns: 30,
      input_tokens: 80000,
      cache_read_tokens: 320000,
      output_tokens: 40000,
      total_tokens: 440000,
      models_used: ["gemini-4-neon-high"],
    },
  ],
};

const ctx = {
  URLSearchParams,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Error,
  state: {
    usageQuotasModalOpen: false,
    usageQuotasHistoryPushed: false,
    ignoringOverlayPopstate: false,
  },
  els: { refreshBtn: makeNode("button", "refresh-btn") },
  window: {
    history: {
      state: {},
      pushState(s) { this.state = s; },
      back() {},
    },
  },
  document: {
    activeElement: openBtn,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
  },
  el(tag, cls = "", text = "") {
    const n = makeNode(tag, "", cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (text !== "") n.textContent = String(text);
    return n;
  },
  clearNode(node) { node.children = []; node.textContent = ""; },
  hideDarkTooltip() {},
  setCustomTooltip(node, text) { node.setAttribute("data-tooltip", text); },
  formatShortTimestamp(iso) { return String(iso).slice(11, 16); },
  syncModalBodyLock() {},
  syncModalBodyScrollLock() { scrollLockCalls += 1; },
  navigateToTicketKey(key) { jumpedTicket = key; },
  isEditableElement() { return false; },
  async fetch(url) {
    fetchedUrls.push(url);
    return {
      ok: true,
      status: 200,
      async json() {
        return { ...payload, window: url.includes("window=7d") ? "7d" : "24h" };
      },
    };
  },
};

vm.createContext(ctx);
vm.runInContext(
  uqModule + "\n" + handleKeydownSrc + "\nbindUsageQuotasEvents();",
  ctx
);

(async () => {
  // 1. Open modal via Overview button
  openBtn.click();
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(ctx.state.usageQuotasModalOpen, true);
  assert.strictEqual(backdrop.classList.contains("hidden"), false);
  assert.strictEqual(backdrop.getAttribute("aria-hidden"), "false");
  assert(scrollLockCalls >= 1, "Expected syncModalBodyScrollLock on open");
  assert.strictEqual(fetchedUrls[0], "/api/usage-quotas?window=24h");

  // Verify 4 sections rendered safely (including literal XSS strings in textContent & Codex 3-pool)
  assert.strictEqual(quotaGrid.children.length, 3);
  assert(quotaGrid.children[1].classList.contains("is-sev-danger"));
  assert(collectText(quotaGrid).includes("OpenAI Codex (Plus)"));
  assert.strictEqual(kpiTokensVal.textContent, "550.0K");
  assert.strictEqual(kpiCacheVal.textContent, "80.0%");
  assert.strictEqual(kpiPoolVal.textContent, "65% / 20% / 15%");
  assert.strictEqual(kpiPoolSub.textContent, "Gemini 65% · Claude 20% · Codex 15%");
  assert.strictEqual(kpiTurnsVal.textContent, "42");
  assert(collectText(crewsBody).includes("Crew 1"));
  assert(collectText(crewsBody).includes("Live · TKT-0219"));
  assert(collectText(crewsBody).includes("OpenAI Codex"));
  assert(collectText(crewsBody).includes("IDE / Other"));
  assert(collectText(modelsBody).includes("<script>alert(1)</script>"));
  assert(collectText(modelsBody).includes("gpt-6.3-astra"));
  assert(collectText(modelsBody).includes("OpenAI Codex"));
  function hasClass(node, cls) {
    if (node.classList && node.classList.contains(cls)) return true;
    return (node.children || []).some((ch) => hasClass(ch, cls));
  }
  assert(hasClass(modelsBody, "uq-pool-openai"), "Expected .uq-pool-openai badge on OpenAI model");
  assert(collectText(ticketsBody).includes("<img src=x onerror=alert(2)>"));

  // 2. Switch to 7d window
  btn7d.click();
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(fetchedUrls[1], "/api/usage-quotas?window=7d");
  assert.strictEqual(btn7d.classList.contains("is-active"), true);
  assert.strictEqual(btn24h.classList.contains("is-active"), false);

  // 3. Click Refresh Quota -> passes refresh_quota=true
  refreshQuotaBtn.click();
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(fetchedUrls[2], "/api/usage-quotas?window=7d&refresh_quota=true");

  // 4. Escape key closes modal and restores focus
  ctx.handleGlobalKeydown({ key: "Escape", preventDefault() {} });
  assert.strictEqual(ctx.state.usageQuotasModalOpen, false);
  assert.strictEqual(backdrop.classList.contains("hidden"), true);
  assert.strictEqual(backdrop.getAttribute("aria-hidden"), "true");
  assert.strictEqual(openBtn.focused, true);

  // 5. Re-open and close via backdrop click
  openBtn.click();
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(ctx.state.usageQuotasModalOpen, true);
  backdrop.dispatchEvent("click", { target: backdrop });
  assert.strictEqual(ctx.state.usageQuotasModalOpen, false);
  assert.strictEqual(backdrop.classList.contains("hidden"), true);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
