"""QA GÖDEL Check frontend modal, wizard, and concurrency edge-case tests for Design Studio."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests._qa_design_studio_helpers import _NODE_DOM_PRELUDE, _make_client
from tests._test_helpers import find_node_binary as _find_node_binary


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
