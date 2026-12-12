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
