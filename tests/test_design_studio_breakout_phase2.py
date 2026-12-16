"""Deterministic unit, Node VM, and API tests for Design Studio Phase 2 (TKT-0337)."""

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
BREAKOUT_JS_PATH = STATIC_DIR / "js" / "design-studio-breakout.js"
BREAKOUT_CSS_PATH = STATIC_DIR / "css" / "design-studio-breakout.css"
MODAL_HTML_PATH = STATIC_DIR / "partials" / "modal-design-studio.html"

EXPECTED_ARCHETYPES: tuple[tuple[str, str], ...] = (
    ("swiss-hardware", "Swiss Braun/TE Hardware"),
    ("editorial-print", "Editorial Kinfolk"),
    ("neo-brutalist-poster", "Neo-Brutalist Poster"),
    ("japanese-minimal", "Japanese Wabi-Sabi"),
    ("obsidian-instrument", "Obsidian Instrument"),
    ("cassette-futurism", "Cassette Futurism"),
    ("technical-blueprint", "Architectural Blueprint"),
    ("warm-atelier", "Warm Atelier"),
)


def test_breakout_module_size_limits_and_asset_registration() -> None:
    """AC-1/AC-7: Breakout JS/CSS meet line caps and are registered in manifest order."""
    js_lines = BREAKOUT_JS_PATH.read_text(encoding="utf-8").splitlines()
    css_lines = BREAKOUT_CSS_PATH.read_text(encoding="utf-8").splitlines()
    assert len(js_lines) <= 320, f"design-studio-breakout.js has {len(js_lines)} lines (> 320)"
    assert len(css_lines) <= 220, f"design-studio-breakout.css has {len(css_lines)} lines (> 220)"

    assert "design-studio-breakout.js" in JS_BUNDLE_ORDER
    assert "design-studio-breakout.css" in CSS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("design-studio-presets.js") < JS_BUNDLE_ORDER.index(
        "design-studio-breakout.js"
    )
    assert JS_BUNDLE_ORDER.index("design-studio-breakout.js") < JS_BUNDLE_ORDER.index(
        "design-studio-launcher.js"
    )
    assert CSS_BUNDLE_ORDER.index("design-studio-mobile-sheet.css") < CSS_BUNDLE_ORDER.index(
        "design-studio-breakout.css"
    )

    bundled_js = read_bundled_js(STATIC_DIR)
    bundled_css = read_bundled_css(STATIC_DIR)
    assert "triggerDesignStudioSurpriseMe" in bundled_js
    assert ".ds-surprise-btn" in bundled_css


def test_breakout_css_zero_hardcoded_colors_no_999px_pills_and_scroll_containment() -> None:
    """AC-2/AC-6: Zero hardcoded hex/rgb colors, no 999px pills, overscroll-behavior: contain."""
    css_text = BREAKOUT_CSS_PATH.read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css_text), "Hardcoded hex found in breakout CSS"
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", css_text, re.I), (
        "Hardcoded rgb/hsl color found in breakout CSS"
    )
    assert "999px" not in css_text, "999px pill radius must not appear in breakout CSS"
    assert "overscroll-behavior: contain" in css_text
    assert "var(--ds-swatch)" in css_text

    js_text = BREAKOUT_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "wheel" not in js_text


def test_modal_html_contains_breakout_controls_without_native_titles() -> None:
    """AC-3/AC-4: Modal HTML exposes Surprise Me, 3 segmented knob groups, and brief craft line."""
    html = MODAL_HTML_PATH.read_text(encoding="utf-8")
    for elem_id in (
        'id="ds-surprise-me-btn"',
        'id="ds-active-craft-rule"',
        'id="ds-knob-boldness"',
        'id="ds-knob-layout-rhythm"',
        'id="ds-knob-surface-material"',
        'id="ds-brief-craft-direction"',
    ):
        assert elem_id in html, f"Missing {elem_id} in modal-design-studio.html"

    for token in (
        'data-ds-boldness="restrained"',
        'data-ds-boldness="distinctive"',
        'data-ds-boldness="experimental"',
        'data-ds-layout-rhythm="swiss-grid"',
        'data-ds-layout-rhythm="editorial"',
        'data-ds-layout-rhythm="tactile-bento"',
        'data-ds-layout-rhythm="instrument"',
        'data-ds-surface-material="hairline-flat"',
        'data-ds-surface-material="matte-hardware"',
        'data-ds-surface-material="layered-paper"',
        'data-ds-surface-material="brutalist-ink"',
    ):
        assert token in html, f"Missing knob option {token}"
    assert " title=" not in html


def test_breakout_presets_surprise_me_knobs_reopen_and_payload_wiring_node_vm(
    tmp_path: Path,
) -> None:
    """AC-1/3/4/5/9: 8 archetypes, Surprise Me, knob persistence, payload wiring, legacy reopen."""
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
    return this._text + this.children.map(c => c.textContent || "").join("");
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

let designGetResponse = {
  project: "alpha",
  mode: "custom",
  default_theme: "light",
  user_theme_switch: true,
  has_brand_file: true,
  brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Legacy Brand\n",
  refs: [],
  archetype: null,
  boldness: null,
  layout_rhythm: null,
  surface_material: null,
  typography_voice: null,
};
let lastChatPayload = null;
let lastSavePayload = null;

const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  if (u === "/api/projects/alpha/design") {
    return { ok: true, status: 200, json: async () => designGetResponse };
  }
  if (u === "/api/projects/alpha/design/chat") {
    lastChatPayload = JSON.parse(opts.body);
    return {
      ok: true,
      status: 200,
      json: async () => ({
        reply: "Tuned direction.",
        proposal: {
          palette_hexes: ["#F4F1E8", "#FFFFFF", "#0E0E0E", "#D92B2B"],
          typography: "Syne / Space Grotesk / JetBrains Mono",
          mood_summary: "Sharp Swiss poster.",
          style_rules: ["Use razor-sharp rules"],
          default_theme: "light",
          brand_markdown: [
            "---", "mode: custom", "default_theme: light",
            "archetype: neo-brutalist-poster", "boldness: experimental",
            "layout_rhythm: swiss-grid", "surface_material: brutalist-ink",
            "---", "", "# Alpha", "",
          ].join("\n"),
        },
        used_fallback: false,
      }),
    };
  }
  if (u === "/api/projects/alpha/design/brand") {
    lastSavePayload = JSON.parse(opts.body);
    return {
      ok: true,
      status: 200,
      json: async () => ({
        design: {
          project: "alpha",
          mode: "custom",
          default_theme: lastSavePayload.default_theme,
          brand_markdown: lastSavePayload.brand_markdown,
          archetype: lastSavePayload.archetype,
          boldness: lastSavePayload.boldness,
          layout_rhythm: lastSavePayload.layout_rhythm,
          surface_material: lastSavePayload.surface_material,
          typography_voice: lastSavePayload.typography_voice,
          refs: [],
        },
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, DS_MOOD_PRESETS, openDesignStudioModal,
    closeDesignStudioModal, sendDesignStudioChat, saveDesignStudioBrand,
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
const flush = () => new Promise((r) => setImmediate(r));

(async () => {
  // 1. Open with legacy BRAND.md having null knob fields (GÖDEL null-safe hydration)
  hq.openDesignStudioModal("alpha");
  await flush();
  const cards = byId.get("ds-mood-grid").querySelectorAll(".ds-mood-card");
  if (cards.length !== 8) throw new Error(`Expected 8 cards, got ${cards.length}`);
  for (const c of cards) {
    const segs = c.querySelectorAll(".ds-mood-swatch-seg");
    if (segs.length !== 4) throw new Error("Each card must have 4 swatches");
    for (const s of segs) {
      if (!/^#[0-9A-F]{6}$/i.test(s.style.getPropertyValue("--ds-swatch"))) {
        throw new Error("Swatch must set valid --ds-swatch CSS custom property");
      }
    }
    if (c.getAttribute("title") !== null) throw new Error("Cards must not use native title");
    if (!c.getAttribute("data-tooltip")) throw new Error("Cards must set data-tooltip");
  }
  if (hq.state.designStudio.boldness !== "distinctive") {
    throw new Error(`Null boldness fallback failed: ${hq.state.designStudio.boldness}`);
  }

  // 2. Surprise Me repeated 12x: never repeats archetype, boldness distinctive|experimental
  for (let i = 0; i < 12; i += 1) {
    const before = hq.state.designStudio.archetype;
    byId.get("ds-surprise-me-btn").click();
    const after = hq.state.designStudio.archetype;
    if (after === before) throw new Error(`Surprise Me repeated same archetype: ${after}`);
    if (!["distinctive", "experimental"].includes(hq.state.designStudio.boldness)) {
      throw new Error(`Invalid Surprise Me boldness: ${hq.state.designStudio.boldness}`);
    }
    if (!byId.get("ds-active-craft-rule").textContent.trim()) {
      throw new Error("Craft rule caption did not update");
    }
  }

  // 3. Select Neo-Brutalist Poster + custom knobs and verify persistence across steps 1->4->1
  const brutalCard = cards.find(
    (c) => c.getAttribute("data-ds-archetype") === "neo-brutalist-poster"
  );
  if (!brutalCard) throw new Error("Missing neo-brutalist-poster card");
  brutalCard.click();
  byId.get("ds-knob-boldness").querySelectorAll(".ds-knob-btn")[2].click(); // experimental
  byId.get("ds-knob-layout-rhythm").querySelectorAll(".ds-knob-btn")[0].click(); // swiss-grid
  byId.get("ds-knob-surface-material").querySelectorAll(".ds-knob-btn")[3].click(); // brutalist-ink

  byId.get("ds-footer-primary-btn").click(); // Step 2
  byId.get("ds-footer-primary-btn").click(); // Step 3
  const briefLine = byId.get("ds-brief-craft-direction").textContent;
  const briefTokens = ["Neo-Brutalist Poster", "Experimental", "Swiss Grid", "Brutalist Ink"];
  if (!briefTokens.every((tok) => briefLine.includes(tok))) {
    throw new Error(`Step 3 brief craft direction mismatch: ${briefLine}`);
  }

  // 4. Send chat and verify breakout fields in POST /design/chat
  await hq.sendDesignStudioChat("Sharpen poster contrast");
  const validPayload = (p) =>
    p &&
    p.archetype === "neo-brutalist-poster" &&
    p.boldness === "experimental" &&
    p.layout_rhythm === "swiss-grid" &&
    p.surface_material === "brutalist-ink";
  if (!validPayload(lastChatPayload)) {
    throw new Error(`Chat payload missing breakout fields: ${JSON.stringify(lastChatPayload)}`);
  }

  // 5. Step 4 preview & Save brand payload
  byId.get("ds-footer-primary-btn").click(); // Step 4
  await hq.saveDesignStudioBrand();
  if (!validPayload(lastSavePayload)) {
    throw new Error(`Save payload missing breakout fields: ${JSON.stringify(lastSavePayload)}`);
  }

  // 6. Close and reopen with saved knobs -> verify clean rehydration
  hq.closeDesignStudioModal({ restoreFocus: false });
  designGetResponse = {
    project: "alpha",
    mode: "custom",
    default_theme: "dark",
    user_theme_switch: true,
    has_brand_file: true,
    brand_markdown: [
      "---", "mode: custom", "default_theme: dark",
      "archetype: cassette-futurism", "boldness: restrained",
      "layout_rhythm: instrument", "surface_material: matte-hardware",
      "---", "", "# Alpha", "",
    ].join("\n"),
    refs: [],
    archetype: "cassette-futurism",
    boldness: "restrained",
    layout_rhythm: "instrument",
    surface_material: "matte-hardware",
    typography_voice: "technical-mono",
  };
  hq.openDesignStudioModal("alpha");
  await flush();
  if (
    hq.state.designStudio.archetype !== "cassette-futurism" ||
    hq.state.designStudio.boldness !== "restrained" ||
    hq.state.designStudio.layoutRhythm !== "instrument" ||
    hq.state.designStudio.surfaceMaterial !== "matte-hardware"
  ) {
    throw new Error(`Reopen rehydration failed: ${JSON.stringify(hq.state.designStudio)}`);
  }

  process.stdout.write(JSON.stringify({ presets: hq.DS_MOOD_PRESETS }));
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
    assert proc.returncode == 0, f"Node VM failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    parsed = json.loads(proc.stdout)
    presets = parsed["presets"]
    assert [(p["id"], p["title"]) for p in presets] == list(EXPECTED_ARCHETYPES)
    for preset in presets:
        assert len(preset["paletteHexes"]) == 4
        assert all(re.fullmatch(r"#[0-9A-F]{6}", hx) for hx in preset["paletteHexes"])
        assert preset["typographyVoiceLabel"]
        assert preset["pairingSubtitle"]
        assert preset["craftRule"]
        assert preset["layoutRhythm"] in {"swiss-grid", "editorial", "tactile-bento", "instrument"}
        assert preset["surfaceMaterial"] in {
            "hairline-flat",
            "matte-hardware",
            "layered-paper",
            "brutalist-ink",
        }
        assert preset["typographyVoice"]
        assert preset["defaultTheme"] in {"dark", "light"}


def test_backend_chat_and_brand_save_roundtrip_and_legacy_compat(tmp_path: Path) -> None:
    """AC-5: Backend chat & brand save persist breakout axes and remain legacy-compatible."""
    settings = make_settings(tmp_path, ensure_workspace=True)
    (settings.workspace_dir / "alpha").mkdir(parents=True, exist_ok=True)

    captured_prompts: list[str] = []

    def _fake_runner(argv: list[str], _cwd: Path, _timeout: float) -> str:
        prompt_idx = argv.index("-p") + 1
        captured_prompts.append(argv[prompt_idx])
        return "Plain text response to verify archetype fallback synthesis."

    client = TestClient(create_app(settings, design_chat_runner=_fake_runner))

    # 1. Breakout chat request with new archetype + knobs
    chat_resp = client.post(
        "/api/projects/alpha/design/chat",
        json={
            "mood": "Architectural Blueprint",
            "archetype": "technical-blueprint",
            "boldness": "experimental",
            "layout_rhythm": "swiss-grid",
            "composition": "swiss-grid",
            "surface_material": "hairline-flat",
            "typography_voice": "technical-mono",
            "default_theme": "dark",
            "messages": [{"role": "user", "content": "Draft blueprint tokens"}],
        },
    )
    assert chat_resp.status_code == 200
    chat_body = chat_resp.json()
    assert chat_body["proposal"]["palette_hexes"] == ["#0E1726", "#142238", "#E6F0FF", "#38BDF8"]
    assert "archetype: technical-blueprint" in chat_body["proposal"]["brand_markdown"]
    assert "boldness: experimental" in chat_body["proposal"]["brand_markdown"]
    assert "layout_rhythm: swiss-grid" in chat_body["proposal"]["brand_markdown"]
    assert "surface_material: hairline-flat" in chat_body["proposal"]["brand_markdown"]
    assert "technical-blueprint" in captured_prompts[-1]

    # 2. Save custom brand with breakout knobs and verify GET roundtrip
    save_resp = client.put(
        "/api/projects/alpha/design/brand",
        json={
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": chat_body["proposal"]["brand_markdown"],
            "archetype": "technical-blueprint",
            "boldness": "experimental",
            "layout_rhythm": "swiss-grid",
            "composition": "swiss-grid",
            "surface_material": "hairline-flat",
            "typography_voice": "technical-mono",
        },
    )
    assert save_resp.status_code == 200
    saved = save_resp.json()["design"]
    assert saved["archetype"] == "technical-blueprint"
    assert saved["boldness"] == "experimental"
    assert saved["layout_rhythm"] == "swiss-grid"
    assert saved["surface_material"] == "hairline-flat"

    # 3. Legacy chat + save payloads without any breakout fields still succeed
    legacy_chat = client.post(
        "/api/projects/alpha/design/chat",
        json={"mood": "Dark Studio", "default_theme": "dark"},
    )
    assert legacy_chat.status_code == 200
    legacy_save = client.put(
        "/api/projects/alpha/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "# Legacy Brief\n\nMinimal body.\n",
        },
    )
    assert legacy_save.status_code == 200
