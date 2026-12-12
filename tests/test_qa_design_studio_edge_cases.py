"""QA GÖDEL Check adversarial edge-case and regression tests for TKT-0055 Design Studio."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.design_studio import MAX_REF_IMAGES
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES
from nostromo_hq.config import DashboardSettings

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 32
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"VP8 " + b"\x00" * 24
GIF_BYTES = b"GIF89a" + b"\x01\x00\x01\x00\x00\x00\x00;"

_NODE_DOM_PRELUDE = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

class ClassList {
  constructor(node) { this._node = node; this._set = new Set(); }
  _syncFrom(val) {
    this._set = new Set(String(val || "").split(/\s+/).filter(Boolean));
  }
  add(...names) {
    names.forEach(n => n && this._set.add(n));
    this._node._className = [...this._set].join(" ");
  }
  remove(...names) {
    names.forEach(n => n && this._set.delete(n));
    this._node._className = [...this._set].join(" ");
  }
  toggle(name, force) {
    const on = force === undefined ? !this._set.has(name) : Boolean(force);
    if (on) this._set.add(name); else this._set.delete(name);
    this._node._className = [...this._set].join(" ");
    return on;
  }
  contains(name) { return this._set.has(name); }
}

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = new ClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {};
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollHeight = 120;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) {
    this._className = String(v || "");
    this.classList._syncFrom(this._className);
  }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  get options() { return this.children.filter(c => c.tagName === "OPTION"); }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const c of [...child.children]) this.appendChild(c);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) this.children.splice(idx, 1);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const e = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(e);
  }
  click() { this.dispatch("click"); }
  focus() { documentMock.activeElement = this; }
  querySelectorAll(sel) {
    const out = [];
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const walk = (node) => {
      for (const c of node.children || []) {
        if (cls && c.classList && c.classList.contains(cls)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
"""


def _make_client(
    tmp_path: Path,
    *,
    workspace_dir: Path | None = None,
    design_chat_runner: Any = None,
    design_chat_timeout_seconds: float = 5.0,
) -> TestClient:
    ws = workspace_dir or (tmp_path / "workspace")
    ws.mkdir(parents=True, exist_ok=True)
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=ws,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
            ),
            design_chat_runner=design_chat_runner,
            design_chat_timeout_seconds=design_chat_timeout_seconds,
        )
    )


def _find_node_binary() -> str:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


# ---------------------------------------------------------------------------
# GÖDEL Probe 1 (CRITICAL): Project Overview Modal ReferenceError on Open/Error
# ---------------------------------------------------------------------------


def test_godel_project_overview_modal_loading_error_and_nested_studio_back_swipe(
    tmp_path: Path,
) -> None:
    """Opening Project Overview modal must not throw ReferenceError in loading/error renders."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _NODE_DOM_PRELUDE
        + r"""
const neededIds = [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "project-overview-backdrop", "project-overview-modal", "project-modal-title",
  "project-modal-version-badge", "project-modal-service-badge", "project-modal-open-app",
  "project-modal-close", "project-modal-error", "project-modal-body",
  "project-modal-description", "project-modal-git-body", "project-modal-tickets-body",
  "project-modal-view-boss", "project-modal-crew-strip", "project-modal-design-strip",
  "project-modal-design-chip", "project-modal-open-design-studio", "project-modal-downloads-body",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn",
  "nostromo-tooltip",
];
for (const id of neededIds) new Elem("div", id);
byId.get("project-overview-backdrop").className = "project-modal-backdrop hidden";
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

const winListeners = new Map();
const historyStack = [{}];
const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => {
    if (!byId.has(id)) new Elem("div", id);
    return byId.get(id);
  },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => {
    const f = new Elem("fragment");
    f.nodeType = 11;
    return f;
  },
  addEventListener() {},
};

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) { historyStack[historyStack.length - 1] = st; },
    back() {
      if (historyStack.length > 1) historyStack.pop();
      for (const fn of winListeners.get("popstate") || []) {
        fn({ state: windowMock.history.state });
      }
    },
  },
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  scrollTo: () => {},
};

let failOverview = false;
const fetchedUrls = [];
const fetchMock = async (url) => {
  const u = String(url);
  fetchedUrls.push(u);
  if (u === "/api/projects/alpha") {
    if (failOverview) {
      return { ok: false, status: 503, json: async () => ({ detail: "Service down" }) };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "alpha",
        description: "Alpha project",
        design_mode: "custom",
        design_default_theme: "light",
        service: { status: "running", label: "Running" },
        git: { is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0 },
        tickets: {
          status: "ok", total: 0, open: 0, in_progress: 0,
          in_review: 0, blocked: 0, done: 0,
        },
        downloads: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        project: "alpha",
        mode: "custom",
        default_theme: "light",
        user_theme_switch: true,
        has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Alpha\n",
        refs: [],
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, openProjectOverviewModal, closeProjectOverviewModal,
    openDesignStudioModal, closeDesignStudioModal,
  };
})();`
);

vm.runInNewContext(instrumented, {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URL,
  URLSearchParams,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  hq.renderWorkspaces({
    status: "ok",
    total_projects: 1,
    dirty_projects: 0,
    projects: [{
      name: "alpha",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      agent_board_files: [],
      design_mode: "custom",
      design_default_theme: "light",
    }],
  });

  // 1. Open Project Overview modal — must NOT crash in renderProjectModalLoading!
  hq.openProjectOverviewModal("alpha");
  await flush();
  if (!fetchedUrls.includes("/api/projects/alpha")) {
    throw new Error("fetchProjectOverview never fetched /api/projects/alpha (crashed loading)");
  }
  if (byId.get("project-modal-design-chip").textContent !== "Custom · Light") {
    throw new Error(`Unexpected design chip: ${byId.get("project-modal-design-chip").textContent}`);
  }

  // 2. Launch Design Studio from inside Project Overview modal and verify nested Back swipe
  byId.get("project-modal-open-design-studio").click();
  await flush();
  if (!hq.state.designStudio.open || !hq.state.projectModalOpen) {
    throw new Error("Both Design Studio and Project Overview should be stacked open");
  }
  windowMock.history.back();
  if (hq.state.designStudio.open || !hq.state.projectModalOpen) {
    throw new Error("First Back swipe must close Design Studio and keep Project Overview open");
  }
  windowMock.history.back();
  if (hq.state.projectModalOpen) {
    throw new Error("Second Back swipe must close Project Overview modal");
  }

  // 3. Failed overview fetch must NOT crash in renderProjectModalError!
  failOverview = true;
  hq.openProjectOverviewModal("alpha");
  await flush();
  if (byId.get("project-modal-error").classList.contains("hidden")) {
    throw new Error("Expected project-modal-error banner to be visible on HTTP 503");
  }

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Project Overview modal crashed during loading/error render:\n"
        f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 2 (HIGH): Cross-Project Async Race in Chat / Upload / Save
# ---------------------------------------------------------------------------


def test_godel_in_flight_chat_and_save_do_not_contaminate_other_project(
    tmp_path: Path,
) -> None:
    """Late chat/save responses from Project A must never overwrite Project B's open wizard."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _NODE_DOM_PRELUDE
        + r"""
for (const id of [
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-chat-log", "ds-chat-form", "ds-chat-input", "ds-chat-send-btn",
  "ds-brief-theme-chip", "ds-brief-swatches", "ds-brief-typography",
  "ds-brief-mood", "ds-brief-rules",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn",
  "ds-footer-primary-btn", "nostromo-tooltip",
]) new Elem("div", id);
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

let resolveAlphaChat = null;
const fetchMock = async (url) => {
  const u = String(url);
  if (u === "/api/projects/alpha/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "alpha", mode: "custom", default_theme: "dark",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: dark\n---\n\n# Alpha\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/beta/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "beta", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Beta Original\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/chat") {
    return await new Promise((resolve) => { resolveAlphaChat = resolve; });
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, openDesignStudioModal, closeDesignStudioModal, sendDesignStudioChat,
  }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock, fetch: fetchMock,
  URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Open alpha, kick off slow chat request
  hq.openDesignStudioModal("alpha");
  await flush();
  const pendingChat = hq.sendDesignStudioChat("Make alpha neon orange");
  await flush();
  if (!resolveAlphaChat) throw new Error("Alpha chat fetch did not start");

  // 2. Close alpha and open beta while alpha's chat is still in flight
  hq.closeDesignStudioModal({ restoreFocus: false });
  hq.openDesignStudioModal("beta");
  await flush();

  // 3. Resolve alpha's stale chat response
  resolveAlphaChat({
    ok: true,
    status: 200,
    json: async () => ({
      reply: "ALPHA SECRET REPLY",
      used_fallback: false,
      proposal: {
        palette_hexes: ["#111111", "#222222", "#FFFFFF", "#FF6600"],
        typography: "Alpha Font",
        mood_summary: "Alpha summary",
        style_rules: ["Alpha rule"],
        default_theme: "dark",
        brand_markdown: "---\nmode: custom\ndefault_theme: dark\n---\n\n# ALPHA CONTAMINATION\n",
      },
    }),
  });
  await pendingChat;
  await flush();

  if (hq.state.designStudio.project !== "beta") {
    throw new Error("Expected active project to remain beta");
  }
  if (hq.state.designStudio.messages.length !== 0) {
    throw new Error(
      `Cross-project leak: alpha injected ${hq.state.designStudio.messages.length} msg(s) into beta`
    );
  }
  if (hq.state.designStudio.brandMarkdown.includes("ALPHA CONTAMINATION")) {
    throw new Error("Cross-project contamination: alpha brandMarkdown overwrote beta!");
  }
  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Stale async response contaminated another project:\n"
        f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 3 (HIGH): Custom Brand Save Silently Drops default_theme / mode
# ---------------------------------------------------------------------------


def test_godel_custom_brand_save_preserves_requested_default_theme_and_mode(
    tmp_path: Path,
) -> None:
    """Saving Custom mode with default_theme='light' must persist light even without frontmatter."""
    ws = tmp_path / "workspace"
    (ws / "bakery").mkdir(parents=True)
    client = _make_client(tmp_path, workspace_dir=ws)

    # 1. Custom markdown without YAML frontmatter + default_theme="light"
    r1 = client.put(
        "/api/projects/bakery/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "# Bakery Brand\n\nWarm cream parchment and espresso ink.\n",
            "create_restyle_ticket": False,
        },
    )
    assert r1.status_code == 200
    assert r1.json()["design"]["mode"] == "custom"
    assert r1.json()["design"]["default_theme"] == "light"

    # Re-read via GET /design and /api/workspaces must stay consistent
    r_get = client.get("/api/projects/bakery/design")
    assert r_get.status_code == 200
    assert r_get.json()["mode"] == "custom"
    assert r_get.json()["default_theme"] == "light"

    ws_proj = next(
        p for p in client.get("/api/workspaces").json()["projects"] if p["name"] == "bakery"
    )
    assert ws_proj["design_mode"] == "custom"
    assert ws_proj["design_default_theme"] == "light"

    # 2. Switching an existing Custom dark BRAND.md to default_theme="light" via payload
    r2 = client.put(
        "/api/projects/bakery/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "---\nmode: custom\ndefault_theme: dark\n---\n\n# Bakery Brand\n",
            "create_restyle_ticket": False,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["design"]["mode"] == "custom"
    assert r2.json()["design"]["default_theme"] == "light"


# ---------------------------------------------------------------------------
# GÖDEL Probe 4 (MEDIUM): Raw Binary Upload Bypasses Path Traversal 400 Check
# ---------------------------------------------------------------------------


def test_godel_raw_binary_upload_rejects_traversal_filename_header_with_400(
    tmp_path: Path,
) -> None:
    """AC-2: Raw binary uploads with path-traversal X-Upload-Filename must return 400."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)
    client = _make_client(tmp_path, workspace_dir=ws)

    for malicious_header in (
        "../../etc/passwd.png",
        "..%2F..%2Fsecret.png",
        "subdir/escape.png",
        "..\\..\\escape.png",
    ):
        resp = client.post(
            "/api/projects/studio/design/refs",
            content=PNG_BYTES,
            headers={
                "Content-Type": "image/png",
                "X-Upload-Filename": malicious_header,
            },
        )
        assert resp.status_code == 400, (
            f"Expected 400 for traversal X-Upload-Filename={malicious_header!r}, "
            f"got {resp.status_code}: {resp.text}"
        )


# ---------------------------------------------------------------------------
# GÖDEL Probe 5 (MEDIUM): Unrelated/Error JSON Misclassified as Valid Proposal
# ---------------------------------------------------------------------------


def test_godel_chat_parser_flags_unrelated_or_error_json_as_fallback(
    tmp_path: Path,
) -> None:
    """Unrelated/error JSON in prose or fences must trigger used_fallback=True."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    malformed_outputs = [
        'Upstream CLI failed: {"error": "rate_limit", "code": 429}',
        '```json\n{"status": "error", "detail": "quota exceeded"}\n```',
        json.dumps({"result": 'Could not complete request: {"code": 500, "msg": "boom"}'}),
    ]

    for raw_out in malformed_outputs:

        def _runner(_argv: list[str], _cwd: Path, _timeout: float, out: str = raw_out) -> str:
            return out

        client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_runner)
        resp = client.post(
            "/api/projects/studio/design/chat",
            json={
                "mood": "Dark Studio",
                "messages": [{"role": "user", "content": "Draft brief"}],
                "default_theme": "dark",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["used_fallback"] is True, (
            f"Expected used_fallback=True for non-proposal JSON output {raw_out!r}, "
            f"got reply={body['reply']!r}"
        )


# ---------------------------------------------------------------------------
# GÖDEL Probe 6 (LOW-MEDIUM): Out-of-Band Directory at .design/BRAND.md
# ---------------------------------------------------------------------------


def test_godel_brand_md_directory_anomaly_returns_400_across_all_modes(
    tmp_path: Path,
) -> None:
    """If .design/BRAND.md is a directory, all read/save endpoints must return 400 (not 500)."""
    ws = tmp_path / "workspace"
    proj = ws / "weird-brand"
    (proj / ".design" / "BRAND.md").mkdir(parents=True)

    client = _make_client(tmp_path, workspace_dir=ws)
    assert client.get("/api/projects/weird-brand/design").status_code == 400
    assert (
        client.put(
            "/api/projects/weird-brand/design/brand",
            json={"mode": "pragmatic", "default_theme": "dark"},
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/projects/weird-brand/design/brand",
            json={"mode": "pragmatic", "default_theme": "light"},
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/projects/weird-brand/design/brand",
            json={
                "mode": "custom",
                "default_theme": "dark",
                "brand_markdown": "---\nmode: custom\n---\n\n# Brand\n",
            },
        ).status_code
        == 400
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (LOW-MEDIUM): Hostless Port-Only Example URL Validation
# ---------------------------------------------------------------------------


def test_godel_chat_rejects_hostless_port_only_example_urls(tmp_path: Path) -> None:
    """Backend URL validator must require a non-empty hostname (matching frontend URL check)."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    def _runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps({"reply": "ok", "proposal": {"default_theme": "dark"}})

    client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_runner)
    for bad_url in ("http://:8080/path", "https://:443", "http:///missing-host"):
        resp = client.post(
            "/api/projects/studio/design/chat",
            json={
                "example_urls": [bad_url],
                "messages": [{"role": "user", "content": "Draft"}],
            },
        )
        assert resp.status_code == 400, (
            f"Expected 400 for hostless URL {bad_url!r}, got {resp.status_code}"
        )


# ---------------------------------------------------------------------------
# GÖDEL Probe 8 (PASSING): Exact 5 MiB Boundary, Symlink Workspace & Polyglots
# ---------------------------------------------------------------------------


def test_godel_security_boundaries_exact_5mib_symlink_workspace_and_polyglots(
    tmp_path: Path,
) -> None:
    """Verify exact 5 MiB cap, symlinked workspace escape, polyglots, and ref count cap."""
    ws = tmp_path / "workspace"
    proj = ws / "boundary-app"
    proj.mkdir(parents=True)

    # Outside workspace symlink project MUST be rejected with 404 across all endpoints
    outside_proj = tmp_path / "outside-proj"
    (outside_proj / ".design" / "refs").mkdir(parents=True)
    (outside_proj / ".design" / "BRAND.md").write_text("# Secret\n", encoding="utf-8")
    (outside_proj / ".design" / "refs" / "leak.png").write_bytes(PNG_BYTES)
    (ws / "linked-escape").symlink_to(outside_proj)

    client = _make_client(tmp_path, workspace_dir=ws)
    assert client.get("/api/projects/linked-escape/design").status_code == 404
    assert client.get("/api/projects/linked-escape/design/refs/leak.png").status_code == 404
    assert client.delete("/api/projects/linked-escape/design/refs/leak.png").status_code == 404
    assert (
        client.post(
            "/api/projects/linked-escape/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/api/projects/linked-escape/design/brand",
            json={"mode": "pragmatic", "default_theme": "light"},
        ).status_code
        == 404
    )

    # Exact 5 MiB upload succeeds (201), 5 MiB + 1 fails (400) for raw & multipart
    exact_5mib = PNG_BYTES + (b"\x00" * (MAX_UPLOAD_BYTES - len(PNG_BYTES)))
    assert len(exact_5mib) == MAX_UPLOAD_BYTES
    ok_raw = client.post(
        "/api/projects/boundary-app/design/refs",
        content=exact_5mib,
        headers={"Content-Type": "image/png", "X-Upload-Filename": "exact.png"},
    )
    assert ok_raw.status_code == 201
    assert ok_raw.json()["size_bytes"] == MAX_UPLOAD_BYTES

    ok_mp = client.post(
        "/api/projects/boundary-app/design/refs",
        files={"file": ("exact-mp.png", exact_5mib, "image/png")},
    )
    assert ok_mp.status_code == 201

    over_5mib = exact_5mib + b"\x00"
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            content=over_5mib,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            files={"file": ("over.png", over_5mib, "image/png")},
        ).status_code
        == 400
    )

    # Polyglot / unsupported format rejection (GIF89a, JPEG-as-WebP, WebP-as-PNG)
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            files={"file": ("anim.png", GIF_BYTES, "image/png")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            files={"file": ("fake.webp", JPEG_BYTES, "application/octet-stream")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            content=WEBP_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )

    # MAX_REF_IMAGES cap enforcement (fill remaining up to 24, then 25th fails 400)
    refs_dir = proj / ".design" / "refs"
    current_count = len(list(refs_dir.glob("*.png")))
    for i in range(MAX_REF_IMAGES - current_count):
        (refs_dir / f"filler-{i:02d}.png").write_bytes(PNG_BYTES)
    assert (
        client.post(
            "/api/projects/boundary-app/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 9: Malformed IPv6 / Bracket & Out-of-Range Port URLs
# ---------------------------------------------------------------------------


def test_godel_c2_chat_rejects_malformed_ipv6_and_invalid_port_urls_with_400(
    tmp_path: Path,
) -> None:
    """Malformed IPv6/bracket URLs and invalid ports must return 400, never HTTP 500 or 200."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    def _runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps({"reply": "ok", "proposal": {"default_theme": "dark"}})

    app = create_app(
        DashboardSettings(
            workspace_dir=ws,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        ),
        design_chat_runner=_runner,
        design_chat_timeout_seconds=5.0,
    )
    client = TestClient(app, raise_server_exceptions=False)

    for bad_url in (
        "http://[::1",
        "http://]invalid",
        "http://example.com:99999",
        "http://example.com:abc",
    ):
        resp = client.post(
            "/api/projects/studio/design/chat",
            json={
                "example_urls": [bad_url],
                "messages": [{"role": "user", "content": "Draft"}],
            },
        )
        assert resp.status_code == 400, (
            f"Expected 400 for malformed URL {bad_url!r}, got {resp.status_code}: {resp.text}"
        )


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 10: Cycle 2 Frontend Helpers (URL Normalizer, Frontmatter, Theme Sync)
# ---------------------------------------------------------------------------


def test_godel_c2_frontend_url_normalizer_frontmatter_xss_and_lighting_sync(
    tmp_path: Path,
) -> None:
    """Verify Cycle 2 bare-hostname normalization, XSS-safe frontmatter chips, and lighting sync."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _NODE_DOM_PRELUDE
        + r"""
for (const id of [
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-custom-theme-light", "ds-custom-theme-dark", "ds-mood-grid", "ds-vibe-input",
  "ds-brand-preview-box", "ds-brand-edit-textarea", "ds-brand-mode-preview", "ds-brand-mode-edit",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn",
  "nostromo-tooltip",
]) new Elem("div", id);
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};
const fetchMock = async () => ({
  ok: true, status: 200,
  json: async () => ({
    project: "alpha", mode: "custom", default_theme: "dark",
    user_theme_switch: true, has_brand_file: true,
    brand_markdown: [
      "---",
      "mode: custom",
      "default_theme: dark",
      "url: https://linear.app",
      "xss: <img src=x onerror=alert(1)>",
      "---",
      "",
      "# Alpha Brand",
      "",
    ].join("\n"),
    refs: [],
  }),
});

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, openDesignStudioModal, renderDesignStudioStep4,
    normalizeDesignExampleUrl, splitBrandFrontmatterForPreview,
  }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock, fetch: fetchMock,
  URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Bare hostname URL normalization and strict rejections
  if (hq.normalizeDesignExampleUrl("linear.app") !== "https://linear.app") {
    throw new Error("Expected linear.app to normalize to https://linear.app");
  }
  if (hq.normalizeDesignExampleUrl("linear.app/pricing") !== "https://linear.app/pricing") {
    throw new Error("Expected linear.app/pricing to normalize cleanly");
  }
  const overlongBare = `${"a".repeat(505)}.com`; // 509 chars -> 517 after https:// (> 512)
  for (const bad of [
    "javascript:alert(1)",
    "ftp://files.example.com",
    "user:pass@linear.app",
    "https://user:pass@linear.app",
    "http://:8080/path",
    "linear.app:99999",
    "not a url",
    "localhost",
    overlongBare,
  ]) {
    const res = hq.normalizeDesignExampleUrl(bad);
    if (res !== null) {
      throw new Error(`Expected null for invalid URL ${bad}, got ${res}`);
    }
  }

  // 2. Open existing custom dark project, toggle Step 1 Light, check frontmatter chip strip
  hq.openDesignStudioModal("alpha");
  await flush();
  byId.get("ds-custom-theme-light").click();
  if (hq.state.designStudio.customDefaultTheme !== "light") {
    throw new Error("Expected customDefaultTheme to switch to light");
  }
  if (!hq.state.designStudio.brandMarkdown.includes("default_theme: light")) {
    throw new Error("Expected brandMarkdown frontmatter to sync default_theme: light");
  }
  if (hq.state.designStudio.proposal.default_theme !== "light") {
    throw new Error("Expected proposal.default_theme to sync to light");
  }

  hq.state.designStudio.step = 4;
  hq.state.designStudio.brandViewMode = "preview";
  hq.renderDesignStudioStep4();
  const preview = byId.get("ds-brand-preview-box");
  const strip = preview.querySelector(".ds-frontmatter-strip");
  if (!strip) throw new Error("Expected .ds-frontmatter-strip in Step 4 preview");
  const chipTexts = strip.children.map((c) => c.textContent);
  if (!chipTexts.includes("default_theme: light")) {
    throw new Error(`Missing updated theme chip: ${JSON.stringify(chipTexts)}`);
  }
  if (!chipTexts.includes("url: https://linear.app")) {
    throw new Error(`Colon inside frontmatter value truncated: ${JSON.stringify(chipTexts)}`);
  }
  // Ensure XSS payload is plain text, never injected element
  const xssChip = strip.children.find((c) => c.textContent.startsWith("xss:"));
  if (!xssChip || xssChip.children.length !== 0) {
    throw new Error("XSS payload in frontmatter must stay plain text");
  }

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 10b: Bare host:port Normalization Dead-Regex Defect
# ---------------------------------------------------------------------------


def test_godel_c2_frontend_bare_host_with_port_normalization(tmp_path: Path) -> None:
    """Bare domain:port inputs (e.g. linear.app:8080) must normalize cleanly to https://."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _NODE_DOM_PRELUDE
        + r"""
const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = { normalizeDesignExampleUrl }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock,
  document: documentMock,
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  URL,
  URLSearchParams,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
});

const { normalizeDesignExampleUrl } = windowMock.__hq;
const cases = [
  ["linear.app:8080", "https://linear.app:8080"],
  ["sub.domain.io:8443/pricing", "https://sub.domain.io:8443/pricing"],
];
for (const [raw, expected] of cases) {
  const actual = normalizeDesignExampleUrl(raw);
  if (actual !== expected) {
    throw new Error(`Expected normalizeDesignExampleUrl(${raw}) === ${expected}, got ${actual}`);
  }
}
process.stdout.write(JSON.stringify({ ok: true }));
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 11: Full Round-Trip Persistence, Broken Symlinks & Unicode Filenames
# ---------------------------------------------------------------------------


def test_godel_c2_round_trip_modes_dangling_symlinks_and_unicode_uploads(
    tmp_path: Path,
) -> None:
    """Verify Pragmatic/Custom round-trip, symlink isolation, and Unicode upload names."""
    ws = tmp_path / "workspace"
    proj = ws / "roundtrip-app"
    proj.mkdir(parents=True)
    client = _make_client(tmp_path, workspace_dir=ws)

    # 1. Round-trip: Pragmatic Dark -> Light -> Custom Light -> Custom Dark -> Pragmatic Dark
    assert client.get("/api/projects/roundtrip-app/design").json()["mode"] == "pragmatic"
    assert client.get("/api/projects/roundtrip-app/design").json()["default_theme"] == "dark"

    r_pl = client.put(
        "/api/projects/roundtrip-app/design/brand",
        json={"mode": "pragmatic", "default_theme": "light"},
    )
    assert r_pl.status_code == 200
    assert r_pl.json()["design"]["mode"] == "pragmatic"
    assert r_pl.json()["design"]["default_theme"] == "light"
    assert r_pl.json()["design"]["user_theme_switch"] is True
    assert (proj / ".design" / "BRAND.md").is_file()

    r_cl = client.put(
        "/api/projects/roundtrip-app/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "# Custom Bakery\n\nWarm parchment.\n",
        },
    )
    assert r_cl.status_code == 200
    assert r_cl.json()["design"]["mode"] == "custom"
    assert r_cl.json()["design"]["default_theme"] == "light"

    r_cd = client.put(
        "/api/projects/roundtrip-app/design/brand",
        json={
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": r_cl.json()["design"]["brand_markdown"],
        },
    )
    assert r_cd.status_code == 200
    assert r_cd.json()["design"]["mode"] == "custom"
    assert r_cd.json()["design"]["default_theme"] == "dark"

    r_pd = client.put(
        "/api/projects/roundtrip-app/design/brand",
        json={"mode": "pragmatic", "default_theme": "dark"},
    )
    assert r_pd.status_code == 200
    assert r_pd.json()["design"]["mode"] == "pragmatic"
    assert r_pd.json()["design"]["default_theme"] == "dark"
    assert r_pd.json()["design"]["has_brand_file"] is False
    assert not (proj / ".design" / "BRAND.md").exists()

    # 2. Unicode / emoji filename sanitization & multipart traversal rejection
    r_emoji = client.post(
        "/api/projects/roundtrip-app/design/refs",
        files={"file": ("🎨.png", PNG_BYTES, "image/png")},
    )
    assert r_emoji.status_code == 201
    assert r_emoji.json()["filename"].startswith("ref-")
    assert r_emoji.json()["filename"].endswith(".png")

    r_mp_trav = client.post(
        "/api/projects/roundtrip-app/design/refs",
        files={"file": ("../../etc/passwd.png", PNG_BYTES, "image/png")},
    )
    assert r_mp_trav.status_code == 400

    # 3. Dangling symlinks at .design/BRAND.md and .design/refs return 400 safely
    sym_proj = ws / "dangling-sym"
    (sym_proj / ".design").mkdir(parents=True)
    (sym_proj / ".design" / "BRAND.md").symlink_to(tmp_path / "does-not-exist.md")
    (sym_proj / ".design" / "refs").symlink_to(tmp_path / "missing-refs-dir")

    assert client.get("/api/projects/dangling-sym/design").status_code == 400
    assert (
        client.put(
            "/api/projects/dangling-sym/design/brand",
            json={"mode": "pragmatic", "default_theme": "dark"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/dangling-sym/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    # Passive summary endpoints must stay resilient (200 OK, fallback pragmatic/dark)
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    sym_rec = next(p for p in ws_resp.json()["projects"] if p["name"] == "dangling-sym")
    assert sym_rec["design_mode"] == "pragmatic"
    assert sym_rec["design_default_theme"] == "dark"


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 12: Poll Refresh Preservation & Stale Upload/Delete Isolation
# ---------------------------------------------------------------------------


def test_godel_c2_poll_refresh_preserves_open_wizard_and_isolates_stale_upload_delete(
    tmp_path: Path,
) -> None:
    """Dashboard poll refresh and stale Project A upload/delete must not clobber open wizard."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = (
        _NODE_DOM_PRELUDE
        + r"""
for (const id of [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-url-list", "ds-ref-grid", "ds-vibe-input",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn",
  "nostromo-tooltip",
]) new Elem("div", id);
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

let resolveAlphaUpload = null;
let resolveAlphaDelete = null;
const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  const method = (opts.method || "GET").toUpperCase();
  if (u === "/api/projects/alpha/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "alpha", mode: "custom", default_theme: "dark",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: dark\n---\n\n# Alpha\n",
        refs: [{ filename: "old.png", url: "/api/projects/alpha/design/refs/old.png" }],
      }),
    };
  }
  if (u === "/api/projects/beta/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "beta", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Beta\n",
        refs: [{ filename: "beta-keep.png", url: "/api/projects/beta/design/refs/beta-keep.png" }],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/refs" && method === "POST") {
    return await new Promise((resolve) => { resolveAlphaUpload = resolve; });
  }
  if (u === "/api/projects/alpha/design/refs/old.png" && method === "DELETE") {
    return await new Promise((resolve) => { resolveAlphaDelete = resolve; });
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

class FormDataMock {
  constructor() { this.entries = []; }
  append(k, v, n) { this.entries.push([k, v, n]); }
}

const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, renderWorkspaces, openDesignStudioModal, closeDesignStudioModal,
    uploadDesignStudioRefFiles, deleteDesignStudioRef,
  }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock, fetch: fetchMock,
  FormData: FormDataMock, URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  hq.openDesignStudioModal("alpha");
  await flush();
  hq.state.designStudio.vibeNote = "Keep my unsaved note";
  hq.state.designStudio.dirty = true;

  // Simulate background dashboard poll firing renderWorkspaces
  hq.renderWorkspaces({
    status: "ok", total_projects: 2, dirty_projects: 0,
    projects: [
      {
        name: "alpha", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "pragmatic", design_default_theme: "dark",
      },
      {
        name: "beta", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "custom", design_default_theme: "light",
      },
    ],
  });
  const dsNow = hq.state.designStudio;
  if (!dsNow.open || dsNow.vibeNote !== "Keep my unsaved note" || !dsNow.dirty) {
    throw new Error("Poll refresh clobbered open Design Studio state!");
  }

  // Kick off slow upload & delete on alpha, then switch to beta
  const uploadFile = { name: "leak.png", size: 64, type: "image/png" };
  const pendingUpload = hq.uploadDesignStudioRefFiles([uploadFile]);
  const pendingDelete = hq.deleteDesignStudioRef("old.png");
  await flush();
  if (!resolveAlphaUpload || !resolveAlphaDelete) {
    throw new Error("Expected alpha upload and delete fetches to start");
  }

  hq.closeDesignStudioModal({ restoreFocus: false });
  hq.openDesignStudioModal("beta");
  await flush();

  resolveAlphaUpload({
    ok: true, status: 201,
    json: async () => ({
      filename: "leak-1234.png",
      url: "/api/projects/alpha/design/refs/leak-1234.png",
    }),
  });
  resolveAlphaDelete({
    ok: true, status: 200,
    json: async () => ({ deleted: "old.png", refs: [] }),
  });
  await pendingUpload;
  await pendingDelete;
  await flush();

  const betaRefs = hq.state.designStudio.refs.map((r) => r.filename);
  if (betaRefs.length !== 1 || betaRefs[0] !== "beta-keep.png") {
    throw new Error(`Stale alpha upload/delete corrupted beta refs: ${JSON.stringify(betaRefs)}`);
  }
  if (hq.state.designStudio.dirty) {
    throw new Error("Stale alpha upload/delete marked beta dirty!");
  }

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


# ---------------------------------------------------------------------------
# Cycle 3 GÖDEL Probe 13: Adversarial URL Boundary & Scheme/Port Parity
# ---------------------------------------------------------------------------


def test_godel_c3_url_boundary_and_scheme_port_parity(tmp_path: Path) -> None:
    """Backend and frontend URL validators must agree on IPv6, port bounds, and digit schemes."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    def _runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps({"reply": "ok", "proposal": {"default_theme": "dark"}})

    app = create_app(
        DashboardSettings(
            workspace_dir=ws,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        ),
        design_chat_runner=_runner,
        design_chat_timeout_seconds=5.0,
    )
    client = TestClient(app, raise_server_exceptions=False)

    # Backend: adversarial ports, brackets, credentials, control chars -> 400 (never 500/200)
    for bad_url in (
        "http://example.com:-1",
        "http://example.com:80:90",
        "http://[::1]:99999/ref",
        "http://[2001:db8::1",
        "http://user@example.com",
        "http://:secret@example.com",
        "http://example.com/\x7f",
        "http://example.com/\tbad",
    ):
        resp = client.post(
            "/api/projects/studio/design/chat",
            json={
                "example_urls": [bad_url],
                "messages": [{"role": "user", "content": "Draft"}],
            },
        )
        assert resp.status_code == 400, (
            f"Expected 400 for adversarial URL {bad_url!r}, got {resp.status_code}: {resp.text}"
        )

    # Backend: valid IPv6 + port and host:port accepted -> 200
    ok_resp = client.post(
        "/api/projects/studio/design/chat",
        json={
            "example_urls": [
                "http://[::1]:8080/ref",
                "https://linear.app:8443/pricing?plan=pro",
            ],
            "messages": [{"role": "user", "content": "Draft"}],
        },
    )
    assert ok_resp.status_code == 200

    # Frontend: bare host:port with path/query, IPv4:port, IPv6, and digit-starting non-http schemes
    node_bin = _find_node_binary()
    js = client.get("/static/app.js").text
    script = (
        _NODE_DOM_PRELUDE
        + r"""
const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};
const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = { normalizeDesignExampleUrl }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock,
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const { normalizeDesignExampleUrl } = windowMock.__hq;
const validCases = [
  ["linear.app:8080/pricing?plan=pro", "https://linear.app:8080/pricing?plan=pro"],
  ["127.0.0.1:3000/ui", "https://127.0.0.1:3000/ui"],
  ["http://[::1]:8080/ref", "http://[::1]:8080/ref"],
];
for (const [raw, expected] of validCases) {
  const actual = normalizeDesignExampleUrl(raw);
  if (actual !== expected) {
    throw new Error(`Expected ${raw} -> ${expected}, got ${actual}`);
  }
}
for (const bad of [
  "javascript:1234",
  "mailto:1234@example.com",
  "data:1234,hello",
  "linear.app:65536",
  "linear.app:000000",
  "http://[::1",
  "http://example.com:-1",
]) {
  const actual = normalizeDesignExampleUrl(bad);
  if (actual !== null) {
    throw new Error(`Expected null for ${bad}, got ${actual}`);
  }
}
process.stdout.write(JSON.stringify({ ok: true }));
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


# ---------------------------------------------------------------------------
# Cycle 3 GÖDEL Probe 14: Deeply Nested / Malformed agy Output & Sanitization
# ---------------------------------------------------------------------------


def test_godel_c3_chat_parser_recursion_bound_css_injection_and_ansi_errors(
    tmp_path: Path,
) -> None:
    """Adversarial agy outputs must never recurse infinitely, leak CSS/ANSI, or crash 500."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    # 1. 10-level nested JSON envelope exceeds _depth > 4 bound cleanly -> used_fallback=True
    nested: Any = {"reply": "Too deep", "proposal": {"default_theme": "light"}}
    for _ in range(10):
        nested = {"result": json.dumps(nested)}

    def _deep_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps(nested)

    client_deep = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_deep_runner)
    r_deep = client_deep.post(
        "/api/projects/studio/design/chat",
        json={"messages": [{"role": "user", "content": "Draft"}], "default_theme": "dark"},
    )
    assert r_deep.status_code == 200
    assert r_deep.json()["used_fallback"] is True

    # 2. CSS-injection hexes, non-string fields, ANSI control chars -> sanitized cleanly
    def _dirty_proposal_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps(
            {
                "reply": "Adjusted palette.",
                "proposal": {
                    "palette_hexes": [
                        "#111111; background:url(https://evil.test)",
                        "#abc",
                        "rgb(0,0,0)",
                    ],
                    "typography": 42,
                    "mood_summary": ["unexpected-list"],
                    "style_rules": [None, 99, "Crisp\x1b[31m\n\trule"],
                    "default_theme": "neon",
                },
            }
        )

    client_dirty = _make_client(
        tmp_path, workspace_dir=ws, design_chat_runner=_dirty_proposal_runner
    )
    r_dirty = client_dirty.post(
        "/api/projects/studio/design/chat",
        json={"messages": [{"role": "user", "content": "Refine"}], "default_theme": "dark"},
    )
    assert r_dirty.status_code == 200
    prop = r_dirty.json()["proposal"]
    assert prop["palette_hexes"] == ["#111111", "#AABBCC"]
    assert prop["default_theme"] == "dark"
    assert prop["style_rules"] == ["Crisp rule"]
    assert prop["typography"]
    assert prop["mood_summary"]

    # 3. Empty stdout -> graceful fallback with synthesized BRAND.md
    client_empty = _make_client(
        tmp_path, workspace_dir=ws, design_chat_runner=lambda _a, _c, _t: "   \n  "
    )
    r_empty = client_empty.post(
        "/api/projects/studio/design/chat",
        json={"messages": [{"role": "user", "content": "Refine"}], "default_theme": "light"},
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["used_fallback"] is True
    assert "mode: custom" in r_empty.json()["proposal"]["brand_markdown"]

    # 4. Runner crash with ANSI escapes -> 502 with sanitized single-line error detail
    def _boom_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        raise RuntimeError("boom\x1b[31m\nfailed")

    client_boom = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_boom_runner)
    r_boom = client_boom.post(
        "/api/projects/studio/design/chat",
        json={"messages": [{"role": "user", "content": "Refine"}], "default_theme": "dark"},
    )
    assert r_boom.status_code == 502
    detail = r_boom.json()["detail"]
    assert "\x1b" not in detail and "\n" not in detail


# ---------------------------------------------------------------------------
# Cycle 3 GÖDEL Probe 15: File Anomalies, Internal Symlinks, Reset & Ticket Degrade
# ---------------------------------------------------------------------------


def test_godel_c3_file_anomalies_internal_symlink_reset_and_ticket_degrade(
    tmp_path: Path,
) -> None:
    """Verify non-dir .design anomalies, internal ref symlinks, reset, and ticket fallback."""
    ws = tmp_path / "workspace"

    # 1. Regular file at .design (not a directory) -> 400 on Design Studio, 200 on /api/workspaces
    file_design_proj = ws / "file-design"
    file_design_proj.mkdir(parents=True)
    (file_design_proj / ".design").write_text("not a dir", encoding="utf-8")

    # 2. Regular file at .design/refs -> 400 on ref upload/get
    file_refs_proj = ws / "file-refs"
    (file_refs_proj / ".design").mkdir(parents=True)
    (file_refs_proj / ".design" / "refs").write_text("not a dir", encoding="utf-8")

    # 3. Internal symlink inside .design/refs pointing to sibling valid PNG -> still rejected (400)
    proj = ws / "app-main"
    refs_dir = proj / ".design" / "refs"
    refs_dir.mkdir(parents=True)
    real_ref = refs_dir / "real.png"
    real_ref.write_bytes(PNG_BYTES)
    (refs_dir / "alias.png").symlink_to(real_ref)

    # Point tickets_api_url at an unreachable local port so create_restyle_ticket degrades cleanly
    app = create_app(
        DashboardSettings(
            workspace_dir=ws,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
            tickets_api_url="http://127.0.0.1:1",
            subprocess_timeout=2.0,
        )
    )
    client = TestClient(app)

    assert client.get("/api/projects/file-design/design").status_code == 400
    assert (
        client.post(
            "/api/projects/file-refs/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    rec = next(p for p in ws_resp.json()["projects"] if p["name"] == "file-design")
    assert rec["design_mode"] == "pragmatic"
    assert rec["design_default_theme"] == "dark"

    # Internal symlink hidden from listing and rejected with 400 on GET/DELETE
    design_before = client.get("/api/projects/app-main/design").json()
    assert [r["filename"] for r in design_before["refs"]] == ["real.png"]
    assert client.get("/api/projects/app-main/design/refs/alias.png").status_code == 400
    assert client.delete("/api/projects/app-main/design/refs/alias.png").status_code == 400

    # Custom save overrides conflicting pragmatic frontmatter + degrades when tickets API is down
    r_custom = client.put(
        "/api/projects/app-main/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": (
                "---\nmode: pragmatic\ndefault_theme: dark\n---\n\n"
                "- **Mode:** pragmatic\n\n# Editorial Studio\n"
            ),
            "create_restyle_ticket": True,
        },
    )
    assert r_custom.status_code == 200
    body = r_custom.json()
    assert body["design"]["mode"] == "custom"
    assert body["design"]["default_theme"] == "light"
    assert body["created_ticket"] is None
    assert body["ticket_error"]
    assert (proj / ".design" / "BRAND.md").is_file()

    # Pragmatic Dark reset deletes BRAND.md while preserving .design/refs/real.png
    r_reset = client.put(
        "/api/projects/app-main/design/brand",
        json={"mode": "pragmatic", "default_theme": "dark"},
    )
    assert r_reset.status_code == 200
    assert r_reset.json()["design"]["has_brand_file"] is False
    assert [r["filename"] for r in r_reset.json()["design"]["refs"]] == ["real.png"]
    assert not (proj / ".design" / "BRAND.md").exists()
    assert real_ref.is_file()
