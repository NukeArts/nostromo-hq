"""QA GÖDEL Check adversarial regression tests for Design Studio Phase 2 (TKT-0337)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.static_assets import read_bundled_css
from tests._test_helpers import FAKE_DOM_JS_PATH, contrast_ratio, make_settings
from tests._test_helpers import find_node_binary as _find_node_binary

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
TOKENS_CSS_PATH = STATIC_DIR / "css" / "tokens.css"
BREAKOUT_CSS_PATH = STATIC_DIR / "css" / "design-studio-breakout.css"
DESIGN_STUDIO_JS_FILES = (
    "design-studio-presets.js",
    "design-studio-breakout.js",
    "design-studio-launcher.js",
    "design-studio-modal.js",
    "design-studio-events.js",
)


def _extract_css_block_tokens(css_text: str, selector_regex: str) -> dict[str, str]:
    match = re.search(rf"{selector_regex}\s*\{{([^}}]*)\}}", css_text, re.DOTALL)
    assert match is not None, f"Missing CSS block for {selector_regex}"
    tokens: dict[str, str] = {}
    for var_match in re.finditer(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", match.group(1)):
        tokens[var_match.group(1)] = var_match.group(2).lower()
    return tokens


def test_godel_surprise_me_extremes_dirty_reopen_and_legacy_null_hydration(
    tmp_path: Path,
) -> None:
    """GÖDEL-1 & GÖDEL-2: Surprise Me RNG extremes, dirty reopen isolation, legacy/null axes."""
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
    this.style = {
      _props: new Map(),
      setProperty(k, v) { this._props.set(k, String(v)); this[k] = String(v); },
      getPropertyValue(k) { return this._props.get(k) || ""; },
    };
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 120;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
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
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const event = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(event);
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

const neededIds = [
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-pragmatic-preview-label", "ds-pragmatic-mini-ui",
  "ds-pragmatic-swatches", "ds-pragmatic-heading", "ds-pragmatic-desc", "ds-pragmatic-file-fact",
  "ds-pragmatic-restyle-switch", "ds-stage-step-1", "ds-active-craft-rule", "ds-surprise-me-btn",
  "ds-mood-grid", "ds-knob-boldness", "ds-knob-layout-rhythm", "ds-knob-surface-material",
  "ds-vibe-input", "ds-custom-theme-light", "ds-custom-theme-dark", "ds-stage-step-2",
  "ds-url-form", "ds-url-input", "ds-url-list", "ds-ref-dropzone", "ds-ref-file-input",
  "ds-ref-grid", "ds-stage-step-3", "ds-step3-grid", "ds-step3-tab-chat", "ds-step3-tab-brief",
  "ds-chat-log", "ds-chat-form", "ds-chat-input", "ds-chat-send-btn", "ds-brief-theme-chip",
  "ds-brief-craft-direction", "ds-brief-swatches", "ds-brief-typography", "ds-brief-mood",
  "ds-brief-rules", "ds-stage-step-4", "ds-step4-summary-meta", "ds-brand-mode-preview",
  "ds-brand-mode-edit", "ds-brand-preview-box", "ds-brand-edit-textarea",
  "ds-custom-restyle-switch", "ds-custom-restyle-sub", "ds-footer-back-btn",
  "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn", "nostromo-tooltip",
];
for (const id of neededIds) new Elem("div", id);
byId.get("ds-mode-pragmatic-dark").setAttribute("data-ds-mode", "pragmatic-dark");
byId.get("ds-mode-pragmatic-light").setAttribute("data-ds-mode", "pragmatic-light");
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
for (let s = 1; s <= 4; s += 1) {
  const b = new Elem("button");
  b.className = "ds-step-btn";
  b.setAttribute("data-ds-step", String(s));
  byId.get("ds-step-bar").appendChild(b);
}
function addKnobs(parentId, attr, values) {
  const parent = byId.get(parentId);
  for (const val of values) {
    const b = new Elem("button");
    b.className = "ds-segment-btn ds-knob-btn";
    b.setAttribute(attr, val);
    parent.appendChild(b);
  }
}
addKnobs("ds-knob-boldness", "data-ds-boldness", [
  "restrained", "distinctive", "experimental",
]);
addKnobs("ds-knob-layout-rhythm", "data-ds-layout-rhythm", [
  "swiss-grid", "editorial", "tactile-bento", "instrument",
]);
addKnobs("ds-knob-surface-material", "data-ds-surface-material", [
  "hairline-flat", "matte-hardware", "layered-paper", "brutalist-ink",
]);
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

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
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  scrollTo: () => {},
};

let designGetResponse = null;
const fetchMock = async (url) => {
  if (String(url).endsWith("/design")) {
    return { ok: true, status: 200, json: async () => designGetResponse };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, DS_MOOD_PRESETS, openDesignStudioModal, closeDesignStudioModal,
    triggerDesignStudioSurpriseMe,
  };
})();`
);

const sandboxMath = Object.create(Math);
let fixedRandomSeq = [0.0, 0.9999999999, 0.5, 0.0, 0.9999999999, 0.142857, 0.857142];
let rngIdx = 0;
sandboxMath.random = () => {
  const val = fixedRandomSeq[rngIdx % fixedRandomSeq.length];
  rngIdx += 1;
  return val;
};

vm.runInNewContext(instrumented, {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  Math: sandboxMath,
  URL,
  URLSearchParams,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((r) => setImmediate(r));

function assertExactlyOneActive(groupId, expectedAttr, expectedVal) {
  const btns = byId.get(groupId).querySelectorAll(".ds-knob-btn");
  const active = btns.filter(
    (b) => b.classList.contains("is-active") && b.getAttribute("aria-checked") === "true"
  );
  if (active.length !== 1) {
    throw new Error(`${groupId}: expected 1 active radio, got ${active.length}`);
  }
  if (active[0].getAttribute(expectedAttr) !== expectedVal) {
    throw new Error(
      `${groupId}: expected active=${expectedVal}, got ${active[0].getAttribute(expectedAttr)}`
    );
  }
}

(async () => {
  // Probe A: Legacy Phase-1 BRAND.md with legacy aliases + unknown archetype
  designGetResponse = {
    project: "legacy-app",
    mode: "custom",
    default_theme: "light",
    user_theme_switch: true,
    has_brand_file: true,
    brand_markdown: "# Legacy Brief Without Frontmatter\n\nNo YAML header at all.\n",
    refs: [],
    archetype: "soft-sculptural",
    boldness: "",
    composition: "boxless-editorial",
    layout_rhythm: null,
    surface_material: "brushed-chassis",
    typography_voice: null,
  };
  hq.openDesignStudioModal("legacy-app");
  await flush();
  if (hq.state.designStudio.archetype !== "editorial-print") {
    throw new Error(`Expected light fallback, got ${hq.state.designStudio.archetype}`);
  }
  assertExactlyOneActive("ds-knob-boldness", "data-ds-boldness", "distinctive");
  assertExactlyOneActive("ds-knob-layout-rhythm", "data-ds-layout-rhythm", "editorial");
  assertExactlyOneActive("ds-knob-surface-material", "data-ds-surface-material", "matte-hardware");

  // Probe B: Surprise Me under extreme Math.random() values (0.0 and 0.9999999999) for 30 clicks
  byId.get("ds-knob-boldness").querySelectorAll(".ds-knob-btn")[0].click(); // restrained
  for (let i = 0; i < 30; i += 1) {
    const prev = hq.state.designStudio.archetype;
    byId.get("ds-surprise-me-btn").click();
    const curr = hq.state.designStudio.archetype;
    if (curr === prev) {
      throw new Error(`Surprise Me repeated archetype ${curr} on iteration ${i}`);
    }
    if (!["distinctive", "experimental"].includes(hq.state.designStudio.boldness)) {
      throw new Error(`Surprise Me invalid boldness: ${hq.state.designStudio.boldness}`);
    }
    assertExactlyOneActive("ds-knob-boldness", "data-ds-boldness", hq.state.designStudio.boldness);
  }

  // Probe C: Dirty unsaved knob edits must NOT leak across modal close & reopen
  designGetResponse = {
    project: "alpha",
    mode: "custom",
    default_theme: "dark",
    user_theme_switch: true,
    has_brand_file: true,
    brand_markdown: [
      "---", "mode: custom", "default_theme: dark",
      "archetype: obsidian-instrument", "boldness: restrained",
      "layout_rhythm: instrument", "surface_material: matte-hardware",
      "---", "", "# Alpha", "",
    ].join("\n"),
    refs: [],
    archetype: "obsidian-instrument",
    boldness: "restrained",
    layout_rhythm: "instrument",
    surface_material: "matte-hardware",
    typography_voice: "swiss-grotesk-mono",
  };
  hq.openDesignStudioModal("alpha");
  await flush();
  // Mutate knobs heavily without saving, then close
  byId.get("ds-knob-boldness").querySelectorAll(".ds-knob-btn")[2].click(); // experimental
  byId.get("ds-knob-layout-rhythm").querySelectorAll(".ds-knob-btn")[0].click(); // swiss-grid
  byId.get("ds-knob-surface-material").querySelectorAll(".ds-knob-btn")[3].click(); // brutalist-ink
  if (!hq.state.designStudio.dirty) throw new Error("Expected dirty=true after knob edits");
  hq.closeDesignStudioModal({ restoreFocus: false });

  // Reopen same project -> saved state must be restored, dirty=false
  hq.openDesignStudioModal("alpha");
  await flush();
  if (hq.state.designStudio.dirty !== false) throw new Error("Reopen leaked dirty=true");
  assertExactlyOneActive("ds-knob-boldness", "data-ds-boldness", "restrained");
  assertExactlyOneActive("ds-knob-layout-rhythm", "data-ds-layout-rhythm", "instrument");
  assertExactlyOneActive("ds-knob-surface-material", "data-ds-surface-material", "matte-hardware");

  process.stdout.write(JSON.stringify({ ok: true, presets: hq.DS_MOOD_PRESETS }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(FAKE_DOM_JS_PATH)],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"GÖDEL Node VM failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    data = json.loads(proc.stdout)
    assert data["ok"] is True


def test_godel_dual_theme_wcag_aa_contrast_for_all_8_archetypes_and_ui_tokens() -> None:
    """GÖDEL-3: Verify >= 4.5:1 WCAG AA contrast in Light & Dark themes and all 8 palettes."""
    tokens_css = TOKENS_CSS_PATH.read_text(encoding="utf-8")
    light_tokens = _extract_css_block_tokens(tokens_css, r'html\[data-theme="light"\]')
    dark_tokens = _extract_css_block_tokens(tokens_css, r":root")

    ui_pairs = (
        ("--text-primary", "--bg-card"),
        ("--text-primary", "--bg-panel"),
        ("--text-primary", "--bg-hover"),
        ("--text-secondary", "--bg-card"),
        ("--text-secondary", "--bg-panel"),
        ("--text-secondary", "--bg-input"),
        ("--text-muted", "--bg-panel"),
        ("--info-text", "--info-bg"),
        ("--accent-ink", "--accent-strong"),
    )
    for theme_name, palette in (("light", light_tokens), ("dark", dark_tokens)):
        for fg, bg in ui_pairs:
            ratio = contrast_ratio(palette[fg], palette[bg])
            assert ratio >= 4.5, (
                f"{theme_name} theme contrast {fg} ({palette[fg]}) on {bg} ({palette[bg]}) "
                f"is {ratio:.2f}:1 (< 4.5:1)"
            )

    # Extract all 8 archetype palettes from bundled app.js via Node VM
    node_bin = _find_node_binary()
    presets_js = (STATIC_DIR / "js" / "design-studio-presets.js").read_text(encoding="utf-8")
    extract_script = (
        "const fs=require('fs'), vm=require('vm');"
        "const src=fs.readFileSync(0,'utf8') + '\\nmodule.exports = DS_MOOD_PRESETS;';"
        "const ctx={module:{exports:null}, state:{}};"
        "vm.runInNewContext(src, ctx);"
        "process.stdout.write(JSON.stringify(ctx.module.exports));"
    )
    proc = subprocess.run(
        [node_bin, "-e", extract_script],
        input=presets_js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    presets = json.loads(proc.stdout)
    assert len(presets) == 8
    for preset in presets:
        canvas, panel, ink, _accent = preset["paletteHexes"]
        assert contrast_ratio(ink, canvas) >= 4.5, f"{preset['id']} ink/canvas contrast < 4.5:1"
        assert contrast_ratio(ink, panel) >= 4.5, f"{preset['id']} ink/panel contrast < 4.5:1"

    # Swatch bar must have a subtle border frame so light swatches stay visible in Light theme
    breakout_css = BREAKOUT_CSS_PATH.read_text(encoding="utf-8")
    assert "border: 1px solid var(--border-subtle);" in breakout_css


def test_godel_scroll_containment_zero_hover_cls_and_no_wheel_hijack() -> None:
    """GÖDEL-4: Modal scroll lock, 0px hover CLS in breakout CSS, zero wheel preventDefault."""
    bundled_css = read_bundled_css(STATIC_DIR)
    assert "html.is-modal-open" in bundled_css
    assert "body.is-modal-open" in bundled_css
    assert "overscroll-behavior: contain" in bundled_css

    breakout_css = BREAKOUT_CSS_PATH.read_text(encoding="utf-8")
    hover_blocks = re.findall(r":hover[^{]*\{([^}]*)\}", breakout_css, re.DOTALL)
    forbidden_cls_props = ("border-width", "padding", "margin", "font-size", "display")
    for block in hover_blocks:
        for prop in forbidden_cls_props:
            assert not re.search(rf"\b{prop}\s*:", block), (
                f"Hover CLS violation in design-studio-breakout.css: {prop} inside :hover"
            )

    for filename in DESIGN_STUDIO_JS_FILES:
        src = (STATIC_DIR / "js" / filename).read_text(encoding="utf-8")
        assert 'addEventListener("wheel"' not in src and "addEventListener('wheel'" not in src, (
            f"Forbidden wheel listener found in {filename}"
        )


def test_godel_backend_rejects_frontmatter_injection_and_upgrades_headerless_legacy_brand(
    tmp_path: Path,
) -> None:
    """GÖDEL-5: Reject newline injection in layout_rhythm; upgrade headerless legacy BRAND.md."""
    settings = make_settings(tmp_path, ensure_workspace=True)
    project_dir = settings.workspace_dir / "legacyproj"
    design_dir = project_dir / ".design"
    design_dir.mkdir(parents=True, exist_ok=True)
    (design_dir / "BRAND.md").write_text("# Legacy Brief\n\nPlain body only.\n", encoding="utf-8")

    client = TestClient(create_app(settings))

    # 1. Reading headerless legacy BRAND.md succeeds with safe defaults
    get_resp = client.get("/api/projects/legacyproj/design")
    assert get_resp.status_code == 200
    initial = get_resp.json()
    assert initial["archetype"] == ""
    assert initial["boldness"] == "distinctive"
    assert initial["layout_rhythm"] == ""
    assert initial["surface_material"] == ""

    # 2. Newline injection in layout_rhythm must be rejected with 422
    bad_save = client.put(
        "/api/projects/legacyproj/design/brand",
        json={
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": "# Legacy Brief\n\nPlain body only.\n",
            "layout_rhythm": "swiss-grid\nmode: pragmatic",
        },
    )
    assert bad_save.status_code == 422

    # 3. Saving breakout axes onto headerless legacy BRAND.md upgrades frontmatter cleanly
    save_resp = client.put(
        "/api/projects/legacyproj/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "# Legacy Brief\n\nPlain body only.\n",
            "archetype": "warm-atelier",
            "boldness": "experimental",
            "layout_rhythm": "tactile-bento",
            "composition": "floating-object",
            "surface_material": "layered-paper",
            "typography_voice": "editorial-serif-sans",
        },
    )
    assert save_resp.status_code == 200
    saved = save_resp.json()["design"]
    assert saved["archetype"] == "warm-atelier"
    assert saved["boldness"] == "experimental"
    assert saved["layout_rhythm"] == "tactile-bento"
    assert saved["surface_material"] == "layered-paper"
    assert "archetype: warm-atelier" in saved["brand_markdown"]
    assert "Plain body only." in saved["brand_markdown"]
