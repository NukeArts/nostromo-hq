"""GÖDEL adversarial QA regression tests for TKT-0338 Fleet Design Re-Run UI."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import FAKE_DOM_JS_PATH, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary


def test_godel_protected_repo_smuggling_and_stale_deletion_server_side(tmp_path: Path) -> None:
    """GÖDEL Probe 1 & 2 (server): overrides/symlink/traversal smuggling and stale repo deletion."""
    ws = tmp_path / "workspace"
    meta_dir = ws / "nostromo-meta"
    (meta_dir / "static").mkdir(parents=True)
    (meta_dir / "static" / "index.html").write_text("<h1>Meta</h1>", encoding="utf-8")

    # Symlink aliasing protected repo
    alias_link = ws / "alias-meta"
    alias_link.symlink_to(meta_dir)

    # Two eligible UI repos; one will disappear between candidate scan and rerun submit
    steady_dir = ws / "steady-ui"
    (steady_dir / "static").mkdir(parents=True)
    (steady_dir / "static" / "index.html").write_text("<h1>Steady</h1>", encoding="utf-8")

    ephemeral_dir = ws / "ephemeral-ui"
    (ephemeral_dir / "static").mkdir(parents=True)
    (ephemeral_dir / "static" / "index.html").write_text("<h1>Ephemeral</h1>", encoding="utf-8")

    client = TestClient(create_app(make_settings(tmp_path, ensure_workspace=True)))

    # 1. Crafted override targeting protected nostromo-meta with empty projects list
    resp_ov = client.post(
        "/api/design/fleet-rerun",
        json={
            "projects": [],
            "overrides": [
                {
                    "project": "nostromo-meta",
                    "brand_markdown": "---\ndefault_theme: dark\n---\n# Tampered\n",
                }
            ],
            "create_tickets": False,
        },
    )
    assert resp_ov.status_code == 200
    ov_body = resp_ov.json()
    assert ov_body["updated_count"] == 0
    assert ov_body["skipped_count"] == 1
    assert ov_body["results"][0]["project"] == "nostromo-meta"
    assert ov_body["results"][0]["status"] == "skipped"
    assert not (meta_dir / ".design" / "BRAND.md").exists()

    # 2. Symlink targeting protected repo must be skipped
    resp_sym = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["alias-meta"], "create_tickets": False},
    )
    assert resp_sym.status_code == 200
    sym_body = resp_sym.json()
    assert sym_body["updated_count"] == 0
    assert sym_body["skipped_count"] == 1
    assert sym_body["results"][0]["status"] == "skipped"
    assert "Symlinked" in (sym_body["results"][0]["reason"] or "")
    assert not (meta_dir / ".design" / "BRAND.md").exists()

    # 3. Path traversal in projects must be rejected with 400
    resp_trav = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["../nostromo-meta"], "create_tickets": False},
    )
    assert resp_trav.status_code == 400

    # 4. Stale candidate: scan sees both, then ephemeral-ui is deleted before submit
    scan = client.get("/api/design/fleet-candidates")
    assert scan.status_code == 200
    eligible_names = [c["project"] for c in scan.json()["candidates"] if c["eligible"]]
    assert "ephemeral-ui" in eligible_names
    assert "steady-ui" in eligible_names

    shutil.rmtree(ephemeral_dir)

    resp_stale = client.post(
        "/api/design/fleet-rerun",
        json={"projects": ["ephemeral-ui", "steady-ui"], "create_tickets": False},
    )
    assert resp_stale.status_code == 200
    stale_body = resp_stale.json()
    by_proj = {item["project"]: item for item in stale_body["results"]}
    assert by_proj["ephemeral-ui"]["status"] == "skipped"
    assert "not found" in (by_proj["ephemeral-ui"]["reason"] or "").lower()
    assert by_proj["steady-ui"]["status"] == "updated"
    assert stale_body["updated_count"] == 1
    assert stale_body["skipped_count"] == 1


def test_godel_fleet_rerun_races_partial_failure_focus_trap_and_ds_handoff_node_vm(
    tmp_path: Path,
) -> None:
    """GÖDEL Probes 1-4 (client): races, partial failure, null-safety, focus trap, DS handoff."""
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
    for (const fn of (this.listeners.get(ev.type) || [])) fn(ev);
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
      if (sel.includes("button, input")) {
        return ["BUTTON", "INPUT", "A", "TEXTAREA", "SELECT"].includes(n.tagName);
      }
      if (sel.includes("input")) return n.tagName === "INPUT";
      if (sel.startsWith(".")) return n.classList.contains(sel.slice(1));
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
  createTextNode: (t) => { const n = new Elem("#text"); n._text = String(t ?? ""); return n; },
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

let getHandler = null;
let postHandler = null;
const postPayloads = [];

const sandbox = {
  console,
  document: doc,
  window: {
    location: { protocol: "http:", hostname: "localhost", pathname: "/", search: "", hash: "" },
    history: { state: {}, pushState(s) { this.state = s; }, back() {}, replaceState() {} },
    localStorage: { getItem: () => null, setItem: () => {} },
    addEventListener: () => {},
    open: () => {},
    setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
  },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: (url, opts = {}) => {
    const parsedBody = opts.body ? JSON.parse(opts.body) : null;
    if (url === "/api/design/fleet-candidates") {
      if (getHandler) return getHandler();
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ candidates: [] }) });
    }
    if (url === "/api/design/fleet-rerun") {
      postPayloads.push(parsedBody);
      if (postHandler) return postHandler(parsedBody);
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ results: [] }) });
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

  // --- PROBE 1: Stale candidate GET race (request #1 resolves AFTER request #2) ---
  let resolveGet1 = null;
  let getSeq = 0;
  getHandler = () => {
    getSeq += 1;
    if (getSeq === 1) {
      return new Promise((resolve) => {
        resolveGet1 = () => resolve({
          ok: true, status: 200,
          json: async () => ({
            candidates: [{
              project: "stale-repo", eligible: true,
              current_mode: "pragmatic", current_default_theme: "dark",
            }],
          }),
        });
      });
    }
    return Promise.resolve({
      ok: true, status: 200,
      json: async () => ({
        candidates: [{
          project: "fresh-repo", eligible: true,
          current_mode: "custom", current_default_theme: "light",
        }],
      }),
    });
  };

  wsBtn.click(); // GET #1 pending
  byId.get("dfr-close-btn").click();
  wsBtn.click(); // GET #2 resolves immediately with fresh-repo
  await tick();
  resolveGet1(); // Stale GET #1 resolves late
  await tick();
  const bodyAfterRace = byId.get("dfr-body").textContent;
  const staleRaceBlocked =
    bodyAfterRace.includes("fresh-repo") && !bodyAfterRace.includes("stale-repo");

  // --- PROBE 2: Empty selection guard (even if button forced enabled) ---
  const clearBtn = byId
    .get("dfr-modal")
    .querySelectorAll(".dfr-link-btn")
    .find((b) => b.textContent === "Clear");
  clearBtn.click();
  const submitBtn = byId.get("dfr-submit-btn");
  const disabledAfterClear = submitBtn.disabled;
  submitBtn.disabled = false; // adversarial bypass attempt
  submitBtn.click();
  await tick();
  const emptyPostBlocked = postPayloads.length === 0;

  // --- PROBE 3: GET 500 error handling ---
  byId.get("dfr-close-btn").click();
  getHandler = () => Promise.resolve({
    ok: false, status: 500, json: async () => ({ detail: "Workspace scanner failed" }),
  });
  wsBtn.click();
  await tick();
  const getErrorAlertVisible = !byId.get("dfr-alert").classList.contains("hidden");
  const getErrorAlertText = byId.get("dfr-alert").textContent;
  const ctaDisabledOnGetError = byId.get("dfr-submit-btn").disabled;

  // --- PROBE 4: Partial failure & null-safe results rendering + Back to Selection ---
  byId.get("dfr-close-btn").click();
  getHandler = () => Promise.resolve({
    ok: true, status: 200,
    json: async () => ({
      candidates: [
        {
          project: "ok-ui", eligible: true,
          current_mode: null, current_default_theme: null, ui_signals: null,
        },
        {
          project: "fail-ui", eligible: true,
          current_mode: "pragmatic", current_default_theme: "dark",
        },
      ],
    }),
  });
  postHandler = () => Promise.resolve({
    ok: true, status: 200,
    json: async () => ({
      results: [
        {
          project: "ok-ui", status: "queued",
          ticket_id: "TKT-0501", existing_ticket_id: null, reason: null,
        },
        {
          project: "fail-ui", status: "error",
          ticket_id: null, existing_ticket_id: null, reason: "tkt CLI timeout",
        },
        {
          project: "gone-ui", status: "skipped",
          ticket_id: null, existing_ticket_id: null, reason: "Project directory not found.",
        },
      ],
      updated_count: 1, tickets_created: 1, tickets_deduplicated: 0,
      skipped_count: 1, error_count: 1,
    }),
  });
  wsBtn.click();
  await tick();
  byId.get("dfr-submit-btn").click();
  await tick();
  const partialText = byId.get("dfr-body").textContent;
  const hasNullLiteral = /\bnull\b|\bundefined\b/i.test(partialText);
  const partialHasErrorChip = byId.get("dfr-body").querySelectorAll(".is-danger").length === 1;
  const partialLinksCount = byId.get("dfr-body").querySelectorAll(".dfr-ticket-link").length;

  // Back to Selection returns to checklist view
  const backBtn = byId
    .get("dfr-modal")
    .querySelectorAll("button")
    .find((b) => b.textContent.includes("Back to Selection"));
  backBtn.click();
  const backRestoredChecklist = byId.get("dfr-body").querySelectorAll("input").length === 2;

  // --- PROBE 5: Tab & Shift+Tab focus trap ---
  const closeBtn = byId.get("dfr-close-btn");
  closeBtn.focus();
  let shiftTabPrevented = false;
  doc.dispatchEvent({
    type: "keydown", key: "Tab", shiftKey: true,
    preventDefault() { shiftTabPrevented = true; },
  });
  const shiftTabWrappedInside =
    byId.get("dfr-modal").contains(doc.activeElement) && doc.activeElement !== closeBtn;

  // --- PROBE 6: Design Studio -> Fleet Re-Run carry-over with custom BRAND.md ---
  doc.dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} });
  await tick();
  dsBrandTextarea.value = "---\ndefault_theme: light\n---\n# Bespoke Fleet Brand\n";
  // Trigger DS Fleet Re-Run button directly to verify carry-over & reopen reset
  dsBtn.click();
  await tick();
  const carryBannerAfterDs = byId.get("dfr-context-banner").textContent;
  byId.get("dfr-submit-btn").click();
  await tick();
  const dsCarryPost = postPayloads[postPayloads.length - 1];

  // Close and reopen from Workspaces header -> carry context must be wiped
  doc.dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} });
  await tick();
  wsBtn.click();
  await tick();
  const carryHiddenAfterWsReopen = byId.get("dfr-context-banner").classList.contains("hidden");

  console.log(JSON.stringify({
    staleRaceBlocked,
    disabledAfterClear,
    emptyPostBlocked,
    getErrorAlertVisible,
    getErrorAlertText,
    ctaDisabledOnGetError,
    partialText,
    hasNullLiteral,
    partialHasErrorChip,
    partialLinksCount,
    backRestoredChecklist,
    shiftTabPrevented,
    shiftTabWrappedInside,
    carryBannerAfterDs,
    dsCarryPost,
    carryHiddenAfterWsReopen,
  }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    out = json.loads(proc.stdout.strip().splitlines()[-1])

    assert out["staleRaceBlocked"] is True
    assert out["disabledAfterClear"] is True
    assert out["emptyPostBlocked"] is True
    assert out["getErrorAlertVisible"] is True
    assert "Workspace scanner failed" in out["getErrorAlertText"]
    assert out["ctaDisabledOnGetError"] is True
    assert "Errors: 1" in out["partialText"]
    assert "Skipped: 1" in out["partialText"]
    assert "tkt CLI timeout" in out["partialText"]
    assert out["hasNullLiteral"] is False
    assert out["partialHasErrorChip"] is True
    assert out["partialLinksCount"] == 1
    assert out["backRestoredChecklist"] is True
    assert out["shiftTabPrevented"] is True
    assert out["shiftTabWrappedInside"] is True
    assert "Carrying" in out["carryBannerAfterDs"]
    assert out["dsCarryPost"]["archetype"] != ""
    assert out["dsCarryPost"]["projects"] == ["ok-ui", "fail-ui"]
    assert out["carryHiddenAfterWsReopen"] is True


def test_godel_design_studio_to_fleet_rerun_history_handoff_no_double_pop_node_vm(
    tmp_path: Path,
) -> None:
    """Cycle 3 regression: DS -> Fleet Re-Run reuses history entry (no double history.back)."""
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
  setAttribute(k, v) { this.attributes.set(k, String(v)); if (k === "id") this.id = v; }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchEvent(ev) { for (const fn of (this.listeners.get(ev.type) || [])) fn(ev); }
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
  querySelectorAll() { return []; }
  querySelector() { return null; }
}

const docEl = new Elem("html");
const body = new Elem("body");
const docListeners = new Map();
const winListeners = new Map();
const doc = {
  documentElement: docEl,
  body,
  activeElement: null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (t) => { const n = new Elem("#text"); n._text = String(t ?? ""); return n; },
  createDocumentFragment: () => new Elem("#fragment"),
  getElementById: (id) => {
    if (!byId.has(id)) { const e = new Elem("div", id); body.appendChild(e); }
    return byId.get(id);
  },
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: (type, fn) => {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent: (ev) => { for (const fn of (docListeners.get(ev.type) || [])) fn(ev); },
};

const dsTrigger = new Elem("button", "ds-trigger");
const dsBtn = new Elem("button", "ds-footer-fleet-rerun-btn");
const dsBackdrop = new Elem("div", "ds-backdrop");
const dsModal = new Elem("div", "ds-modal");
const dsModalClose = new Elem("button", "ds-modal-close");
body.appendChild(dsTrigger);
body.appendChild(dsBtn);
body.appendChild(dsBackdrop);
body.appendChild(dsModal);
body.appendChild(dsModalClose);

// Realistic browser history stack with async history.back()
const historyStack = [{ url: "about:blank", state: null }, { url: "/", state: null }];
let historyIdx = 1;
let backCalls = 0;
let pushCalls = 0;
let replaceCalls = 0;

function dispatchWinEvent(ev) {
  for (const fn of (winListeners.get(ev.type) || [])) fn(ev);
}

const historyObj = {
  get length() { return historyStack.length; },
  get state() { return historyStack[historyIdx].state; },
  pushState(s, _t, url) {
    pushCalls += 1;
    historyStack.splice(historyIdx + 1);
    historyStack.push({ url: url || historyStack[historyIdx].url, state: s });
    historyIdx = historyStack.length - 1;
  },
  replaceState(s, _t, url) {
    replaceCalls += 1;
    historyStack[historyIdx] = { url: url || historyStack[historyIdx].url, state: s };
  },
  back() {
    backCalls += 1;
    setTimeout(() => {
      if (historyIdx > 0) {
        historyIdx -= 1;
        dispatchWinEvent({ type: "popstate", state: historyStack[historyIdx].state });
      }
    }, 0);
  },
};

const sandbox = {
  console,
  document: doc,
  window: {
    location: { protocol: "http:", hostname: "localhost", pathname: "/", search: "", hash: "" },
    history: historyObj,
    localStorage: { getItem: () => null, setItem: () => {} },
    addEventListener: (type, fn) => {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    open: () => {},
    setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
  },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: (url) => {
    if (url === "/api/design/fleet-candidates") {
      return Promise.resolve({
        ok: true, status: 200,
        json: async () => ({
          candidates: [
            {
              project: "demo-ui", eligible: true,
              current_mode: "pragmatic", current_default_theme: "dark",
            },
          ],
        }),
      });
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
  },
  URLSearchParams,
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
  MutationObserver: class { observe() {} disconnect() {} },
  requestAnimationFrame: (fn) => fn(),
};
sandbox.globalThis = sandbox;
sandbox.window.document = doc;

const tick = () => new Promise((r) => setTimeout(r, 20));

(async () => {
  const patchedJs = js.replace(
    /\}\)\(\);\s*$/,
    "window.__testApi = { openDesignStudioModal, state }; })();",
  );
  vm.runInNewContext(patchedJs, sandbox);
  await tick();

  // Case 1: Open Design Studio -> click Fleet Re-Run -> close via Esc
  sandbox.window.__testApi.openDesignStudioModal("demo-ui", dsTrigger);
  await tick();
  const idxAfterDsOpen = historyIdx;

  dsBtn.click();
  await tick();
  const backCallsAfterHandoff = backCalls;
  const idxAfterHandoff = historyIdx;
  const stateAfterHandoff = historyObj.state;

  doc.dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} });
  await tick();
  const idxAfterEscClose = historyIdx;
  const urlAfterEscClose = historyStack[historyIdx].url;
  const backCallsAfterEscClose = backCalls;

  // Case 2: Open Design Studio -> click Fleet Re-Run -> close via Browser Back (popstate)
  sandbox.window.__testApi.openDesignStudioModal("demo-ui", dsTrigger);
  await tick();
  dsBtn.click();
  await tick();
  const idxBeforePopstate = historyIdx;
  historyObj.back();
  await tick();
  const idxAfterPopstate = historyIdx;
  const urlAfterPopstate = historyStack[historyIdx].url;
  const modalHiddenAfterPopstate = byId.get("dfr-backdrop").classList.contains("hidden");

  console.log(JSON.stringify({
    idxAfterDsOpen,
    backCallsAfterHandoff,
    idxAfterHandoff,
    stateAfterHandoff,
    idxAfterEscClose,
    urlAfterEscClose,
    backCallsAfterEscClose,
    pushCalls,
    replaceCalls,
    idxBeforePopstate,
    idxAfterPopstate,
    urlAfterPopstate,
    modalHiddenAfterPopstate,
  }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    out = json.loads(proc.stdout.strip().splitlines()[-1])

    assert out["idxAfterDsOpen"] == 2
    assert out["backCallsAfterHandoff"] == 0
    assert out["idxAfterHandoff"] == 2
    assert out["stateAfterHandoff"]["__hqDesignFleetRerunModal"] is True
    assert "__hqDesignStudioModal" not in out["stateAfterHandoff"]
    assert out["idxAfterEscClose"] == 1
    assert out["urlAfterEscClose"] == "/"
    assert out["backCallsAfterEscClose"] == 1
    assert out["replaceCalls"] >= 2
    assert out["idxBeforePopstate"] == 2
    assert out["idxAfterPopstate"] == 1
    assert out["urlAfterPopstate"] == "/"
    assert out["modalHiddenAfterPopstate"] is True
