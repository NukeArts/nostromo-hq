"""QA GÖDEL Check frontend URL normalizer, XSS, and lighting-sync tests for Design Studio."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests._qa_design_studio_helpers import _NODE_DOM_PRELUDE, _make_client
from tests._test_helpers import find_node_binary as _find_node_binary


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
