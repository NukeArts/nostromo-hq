"""Deterministic unit, Node VM, and API tests for Fleet Design Re-Run UI (TKT-0338)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_bundled_css,
    read_bundled_js,
)
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
FLEET_JS_PATH = STATIC_DIR / "js" / "design-fleet-rerun.js"
FLEET_CSS_PATH = STATIC_DIR / "css" / "design-fleet-rerun.css"
OVERVIEW_HTML_PATH = STATIC_DIR / "partials" / "overview.html"
DS_MODAL_HTML_PATH = STATIC_DIR / "partials" / "modal-design-studio.html"


def test_fleet_rerun_module_size_limits_and_asset_registration() -> None:
    """AC-1: Fleet Re-Run JS/CSS meet line caps and are registered in manifest order."""
    js_lines = FLEET_JS_PATH.read_text(encoding="utf-8").splitlines()
    css_lines = FLEET_CSS_PATH.read_text(encoding="utf-8").splitlines()
    assert len(js_lines) <= 350, f"design-fleet-rerun.js has {len(js_lines)} lines (> 350)"
    assert len(css_lines) <= 220, f"design-fleet-rerun.css has {len(css_lines)} lines (> 220)"

    assert "design-fleet-rerun.js" in JS_BUNDLE_ORDER
    assert "design-fleet-rerun.css" in CSS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("design-studio-modal.js") < JS_BUNDLE_ORDER.index(
        "design-fleet-rerun.js"
    )
    assert CSS_BUNDLE_ORDER.index("design-studio-breakout.css") < CSS_BUNDLE_ORDER.index(
        "design-fleet-rerun.css"
    )

    bundled_js = read_bundled_js(STATIC_DIR)
    bundled_css = read_bundled_css(STATIC_DIR)
    assert "openDesignFleetRerunModal" in bundled_js
    assert ".dfr-backdrop" in bundled_css


def test_fleet_rerun_css_and_js_hygiene_and_entry_points() -> None:
    """AC-2/6/7: Zero hardcoded colors, no 999px pills, scroll containment, clean entry buttons."""
    css_text = FLEET_CSS_PATH.read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css_text), "Hardcoded hex found in fleet CSS"
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", css_text, re.I), (
        "Hardcoded rgb/hsl color found in fleet CSS"
    )
    assert "999px" not in css_text, "999px pill radius must not appear in fleet CSS"
    assert "overscroll-behavior: contain" in css_text
    assert "font-variant-numeric: tabular-nums" in css_text
    assert "cursor: default; user-select: none;" in css_text
    assert ".dfr-header-left { flex: 1 1 200px; }" in css_text
    assert "@media (max-width: 640px)" in css_text

    js_text = FLEET_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "wheel" not in js_text

    overview_html = OVERVIEW_HTML_PATH.read_text(encoding="utf-8")
    assert 'id="workspace-fleet-rerun-btn"' in overview_html
    assert "Design Re-Run" in overview_html
    assert " title=" not in overview_html

    ds_html = DS_MODAL_HTML_PATH.read_text(encoding="utf-8")
    assert 'id="ds-footer-fleet-rerun-btn"' in ds_html
    assert "Fleet Re-Run" in ds_html
    assert " title=" not in ds_html


def test_fleet_rerun_protected_repo_rejected_via_api(tmp_path: Path) -> None:
    """AC-10: Crafted payload targeting protected nostromo-meta is skipped server-side."""
    meta_dir = tmp_path / "workspace" / "nostromo-meta"
    (meta_dir / "static").mkdir(parents=True)
    (meta_dir / "static" / "index.html").write_text("<h1>Meta</h1>", encoding="utf-8")
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))

    resp = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["nostromo-meta"], "create_tickets": True, "overnight": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["updated_count"] == 0
    assert body["tickets_created"] == 0
    assert body["skipped_count"] == 1
    assert body["results"][0]["project"] == "nostromo-meta"
    assert body["results"][0]["status"] == "skipped"
    assert "Protected" in (body["results"][0]["reason"] or "")
    assert not (meta_dir / ".design" / "BRAND.md").exists()


def test_fleet_rerun_design_studio_carry_over_payload_accepted_by_api(tmp_path: Path) -> None:
    """AC-2: Design Studio carry-over payload (axes + BRAND.md override) passes strict schema."""
    app_dir = tmp_path / "workspace" / "demo-ui"
    (app_dir / "static").mkdir(parents=True)
    (app_dir / "static" / "index.html").write_text("<h1>Demo</h1>", encoding="utf-8")
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))

    resp = client.post(
        "/api/design/fleet-rerun",
        json={
            "projects": ["demo-ui"],
            "create_tickets": False,
            "overnight": True,
            "archetype": "swiss-hardware",
            "boldness": "experimental",
            "default_theme": "light",
            "layout_rhythm": "tactile-bento",
            "composition": "floating-object",
            "surface_material": "matte-hardware",
            "typography_voice": "swiss-grotesk-mono",
            "overrides": [
                {
                    "project": "demo-ui",
                    "brand_markdown": "---\ndefault_theme: light\n---\n# Custom Fleet Brand\n",
                }
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["updated_count"] == 1
    assert body["results"][0]["project"] == "demo-ui"
    assert body["results"][0]["status"] == "updated"
    brand_text = (app_dir / ".design" / "BRAND.md").read_text(encoding="utf-8")
    assert "# Custom Fleet Brand" in brand_text
    assert "swiss-hardware" in brand_text


def test_fleet_rerun_modal_lifecycle_selection_dispatch_and_handoff_node_vm(
    tmp_path: Path,
) -> None:
    """AC-2..8: Interactive Node VM verification of modal flow, guards, errors, and DS handoff."""
    node_bin = _find_node_binary()
    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))
    js = client.get("/static/app.js").text

    script = r"""
const fs = require("fs");
const vm = require("vm");
const { createClassList } = require(process.argv[1]);
const js = fs.readFileSync(0, "utf8");

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = createClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = { setProperty() {}, getPropertyValue() { return ""; } };
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); }
  get firstChild() { return this.children[0] || null; }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  appendChild(child) {
    if (!child) return child;
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) this.children.splice(idx, 1);
    if (child) child.parentNode = null;
    return child;
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = v;
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchEvent(ev) {
    const fns = this.listeners.get(ev.type) || [];
    for (const fn of fns) fn(ev);
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent({ type: "click", target: this, preventDefault() {}, stopPropagation() {} });
  }
  focus() { doc.activeElement = this; }
  contains(node) {
    let cur = node;
    while (cur) { if (cur === this) return true; cur = cur.parentNode; }
    return false;
  }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      if (sel.includes("input")) return n.tagName === "INPUT";
      if (sel.startsWith(".")) return n.classList.contains(sel.slice(1));
      if (sel.startsWith("[data-dfr-overnight")) {
        return n.getAttribute("data-dfr-overnight") !== null;
      }
      return ["BUTTON", "INPUT", "A", "TEXTAREA", "SELECT"].includes(n.tagName);
    };
    const walk = (node) => {
      for (const c of node.children) {
        if (match(c)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const docEl = new Elem("html");
const body = new Elem("body");
const docListeners = new Map();
const doc = {
  documentElement: docEl,
  body,
  activeElement: null,
  createElement: (tag) => new Elem(tag),
  createDocumentFragment: () => new Elem("#fragment"),
  getElementById: (id) => {
    if (!byId.has(id)) {
      const e = new Elem("div", id);
      body.appendChild(e);
    }
    return byId.get(id);
  },
  querySelector: () => null,
  querySelectorAll: (sel) => {
    if (sel.includes(".dfr-backdrop")) {
      const b = byId.get("dfr-backdrop");
      return b ? [b] : [];
    }
    return [];
  },
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent: (ev) => {
    for (const fn of (docListeners.get(ev.type) || [])) fn(ev);
  },
};

const wsBtn = new Elem("button", "workspace-fleet-rerun-btn");
const dsBtn = new Elem("button", "ds-footer-fleet-rerun-btn");
const dsBackdrop = new Elem("div", "ds-backdrop");
const dsModal = new Elem("div", "ds-modal");
const dsBrandTextarea = new Elem("textarea", "ds-brand-edit-textarea");
body.appendChild(wsBtn);
body.appendChild(dsBtn);
body.appendChild(dsBackdrop);
body.appendChild(dsModal);
body.appendChild(dsBrandTextarea);

const fetchCalls = [];
let postMode = "ok";
let postResolve = null;
const candidatesPayload = {
  candidates: [
    {
      project: "alpha-ui", eligible: true, skip_reason: null,
      ui_signals: ["html:index.html"], current_mode: "pragmatic",
      current_default_theme: "dark", current_archetype: "",
      recommended_archetype: "soft-sculptural", recommended_boldness: "distinctive",
      recommended_default_theme: "light", has_refs: false, refs_count: 0,
    },
    {
      project: "beta-ext", eligible: true, skip_reason: null,
      ui_signals: ["extension:manifest.json"], current_mode: "custom",
      current_default_theme: "light", current_archetype: "swiss-hardware",
      recommended_archetype: "swiss-hardware", recommended_boldness: "distinctive",
      recommended_default_theme: "light", has_refs: true, refs_count: 2,
    },
    {
      project: "host-pulse", eligible: false,
      skip_reason: "No user-facing web or extension UI detected (CLI/backend-only repository).",
      ui_signals: [], current_mode: "pragmatic", current_default_theme: "dark",
    },
    {
      project: "nostromo-meta", eligible: false,
      skip_reason: "Protected control-plane repository (nostromo-meta); never auto-restyled.",
      ui_signals: [], current_mode: "pragmatic", current_default_theme: "dark",
    },
  ],
  eligible_count: 2, skipped_count: 2, total_count: 4,
};

const rerunPayload = {
  results: [
    {
      project: "alpha-ui", status: "queued",
      ticket_id: "TKT-0401", existing_ticket_id: null, reason: null,
    },
    {
      project: "beta-ext", status: "updated",
      ticket_id: null, existing_ticket_id: "TKT-0399",
      reason: "Active restyle ticket TKT-0399 already exists; updated BRAND.md.",
    },
  ],
  updated_count: 2, tickets_created: 1, tickets_deduplicated: 1,
  skipped_count: 0, error_count: 0, dry_run: false,
};

const openedUrls = [];
const sandbox = {
  console,
  document: doc,
  window: {
    location: { protocol: "http:", hostname: "localhost", pathname: "/", search: "", hash: "" },
    history: { state: {}, pushState(s) { this.state = s; }, back() {}, replaceState() {} },
    localStorage: { getItem: () => null, setItem: () => {} },
    addEventListener: () => {},
    open: (url) => openedUrls.push(url),
    setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
  },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: (url, opts = {}) => {
    const parsedBody = opts.body ? JSON.parse(opts.body) : null;
    fetchCalls.push({ url, method: opts.method || "GET", body: parsedBody });
    if (url === "/api/design/fleet-candidates") {
      return Promise.resolve({ ok: true, status: 200, json: async () => candidatesPayload });
    }
    if (url === "/api/design/fleet-rerun") {
      if (postMode === "error") {
        const errResp = { detail: "Ticket service unavailable" };
        return Promise.resolve({ ok: false, status: 500, json: async () => errResp });
      }
      if (postMode === "pending") {
        return new Promise((resolve) => {
          postResolve = () => resolve({ ok: true, status: 200, json: async () => rerunPayload });
        });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => rerunPayload });
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
  },
  URLSearchParams,
  setTimeout, clearTimeout,
  setInterval: () => 1, clearInterval: () => {},
  MutationObserver: class { observe() {} disconnect() {} },
  requestAnimationFrame: (fn) => fn(),
};
sandbox.globalThis = sandbox;
sandbox.window.document = doc;

const tick = () => new Promise((r) => setTimeout(r, 15));

(async () => {
  vm.runInNewContext(js, sandbox);
  await tick();

  // 1. Open from Workspaces header
  wsBtn.click();
  await tick();
  const backdrop = byId.get("dfr-backdrop");
  const countEl = byId.get("dfr-selection-count");
  const contextBanner = byId.get("dfr-context-banner");
  const submitBtn = byId.get("dfr-submit-btn");
  const bodyEl = byId.get("dfr-body");

  const lockAfterOpen =
    docEl.classList.contains("is-modal-open") && body.classList.contains("is-modal-open");
  const bannerHiddenFromWs = contextBanner.classList.contains("hidden");
  const countText = countEl.textContent;
  const checkboxes = bodyEl.querySelectorAll("input");
  const cbState = checkboxes.map((c) => ({
    project: c.getAttribute("data-dfr-project"),
    checked: c.checked,
    disabled: c.disabled,
  }));
  const bodyTextChecklist = bodyEl.textContent;

  // 2. Toggle Overnight mode & test double-submit guard
  const segBtns = byId.get("dfr-modal").querySelectorAll(".dfr-segment-btn");
  const overnightBtn = segBtns.find((b) => b.getAttribute("data-dfr-overnight") === "true");
  overnightBtn.click();
  postMode = "pending";
  submitBtn.click();
  const disabledWhileSubmitting = submitBtn.disabled;
  const applyingLabel = submitBtn.textContent;
  submitBtn.click(); // duplicate click must be ignored
  const postCountWhilePending = fetchCalls.filter(
    (c) => c.url === "/api/design/fleet-rerun"
  ).length;
  postResolve();
  await tick();

  const firstPost = fetchCalls.find((c) => c.url === "/api/design/fleet-rerun");
  const resultsText = bodyEl.textContent;
  const ticketLinks = bodyEl
    .querySelectorAll(".dfr-ticket-link")
    .map((a) => ({ text: a.textContent, href: a.getAttribute("href") || "" }));

  // 3. Close via Escape and verify scroll unlock + reopen reset
  doc.dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} });
  await tick();
  const closedAfterEsc = backdrop.classList.contains("hidden");
  const lockAfterClose =
    docEl.classList.contains("is-modal-open") || body.classList.contains("is-modal-open");

  // 4. Reopen and verify API 500 error shows inline alert & preserves selection
  postMode = "error";
  wsBtn.click();
  await tick();
  const resetAfterReopen =
    byId.get("dfr-selection-count").textContent === "2 of 2 eligible selected";
  byId.get("dfr-submit-btn").click();
  await tick();
  const alertText = byId.get("dfr-alert").textContent;
  const alertVisible = !byId.get("dfr-alert").classList.contains("hidden");

  // 5. Clear selection disables CTA
  const clearBtn = byId
    .get("dfr-modal")
    .querySelectorAll(".dfr-link-btn")
    .find((b) => b.textContent === "Clear");
  clearBtn.click();
  const disabledWhenEmpty = byId.get("dfr-submit-btn").disabled;

  // 6. Close and test Design Studio -> Fleet Re-Run carry-over handoff
  byId.get("dfr-close-btn").click();
  await tick();
  postMode = "ok";
  // Seed Design Studio state via global vm helper
  vm.runInNewContext(`
    if (typeof window !== "undefined") {}
  `, sandbox);
  // Trigger DS button directly (DS defaults are active in state.designStudio)
  dsBtn.click();
  await tick();
  const dsBannerVisible = !byId.get("dfr-context-banner").classList.contains("hidden");
  const dsBannerText = byId.get("dfr-context-banner").textContent;
  byId.get("dfr-submit-btn").click();
  await tick();
  const dsPost = fetchCalls.filter((c) => c.url === "/api/design/fleet-rerun").slice(-1)[0];

  console.log(JSON.stringify({
    lockAfterOpen,
    bannerHiddenFromWs,
    countText,
    cbState,
    hasCliReason: bodyTextChecklist.includes("CLI / Backend only"),
    hasProtectedReason: bodyTextChecklist.includes("Protected control-plane"),
    disabledWhileSubmitting,
    applyingLabel,
    postCountWhilePending,
    firstPostBody: firstPost ? firstPost.body : null,
    resultsText,
    ticketLinks,
    closedAfterEsc,
    lockAfterClose,
    resetAfterReopen,
    alertText,
    alertVisible,
    disabledWhenEmpty,
    dsBannerVisible,
    dsBannerText,
    dsPostBody: dsPost ? dsPost.body : null,
  }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    out = json.loads(proc.stdout.strip().splitlines()[-1])

    assert out["lockAfterOpen"] is True
    assert out["bannerHiddenFromWs"] is True
    assert out["countText"] == "2 of 2 eligible selected"
    assert out["cbState"] == [
        {"project": "alpha-ui", "checked": True, "disabled": False},
        {"project": "beta-ext", "checked": True, "disabled": False},
        {"project": "host-pulse", "checked": False, "disabled": True},
        {"project": "nostromo-meta", "checked": False, "disabled": True},
    ]
    assert out["hasCliReason"] is True
    assert out["hasProtectedReason"] is True
    assert out["disabledWhileSubmitting"] is True
    assert out["applyingLabel"] == "Applying…"
    assert out["postCountWhilePending"] == 1
    assert out["firstPostBody"] == {
        "projects": ["alpha-ui", "beta-ext"],
        "create_tickets": True,
        "overnight": True,
    }
    assert "Updated: 2" in out["resultsText"]
    assert "Queued: 1" in out["resultsText"]
    assert "Deduped: 1" in out["resultsText"]
    assert len(out["ticketLinks"]) == 2
    assert out["ticketLinks"][0]["text"] == "TKT-0401"
    assert "#TKT-0401" in out["ticketLinks"][0]["href"]
    assert out["ticketLinks"][1]["text"] == "TKT-0399"
    assert out["closedAfterEsc"] is True
    assert out["lockAfterClose"] is False
    assert out["resetAfterReopen"] is True
    assert out["alertVisible"] is True
    assert "Ticket service unavailable" in out["alertText"]
    assert out["disabledWhenEmpty"] is True
    assert out["dsBannerVisible"] is True
    assert "Carrying" in out["dsBannerText"]
    assert out["dsPostBody"]["archetype"] != ""
    assert out["dsPostBody"]["boldness"] in ("restrained", "distinctive", "experimental")
    assert out["dsPostBody"]["default_theme"] in ("dark", "light")
