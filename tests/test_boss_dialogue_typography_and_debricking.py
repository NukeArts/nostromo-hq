"""Tests for TKT-0018: Boss dialogue typography, legacy de-bricking, and bare inline tokens."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
)


class _HtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map and tag != "title":
            self.title_attrs.append((tag, attr_map["title"] or ""))


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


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
    raise AssertionError("Node.js runtime not found for DOM harness verification")


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _extract_media_block(css: str, media_query: str) -> str:
    marker = f"@media {media_query}"
    start = css.index(marker)
    brace_start = css.index("{", start)
    depth = 0
    for idx in range(brace_start, len(css)):
        ch = css[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[brace_start + 1 : idx]
    raise AssertionError(f"Unbalanced braces for {marker}")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _blend_rgba_over_hex(
    rgba: tuple[int, int, int, float], bg_hex: str
) -> tuple[float, float, float]:
    r, g, b, alpha = rgba
    br, bg, bb = _hex_to_rgb(bg_hex)
    return (
        alpha * r + (1.0 - alpha) * br,
        alpha * g + (1.0 - alpha) * bg,
        alpha * b + (1.0 - alpha) * bb,
    )


def _relative_luminance_rgb(rgb: tuple[float, float, float]) -> float:
    channels = []
    for raw in rgb:
        srgb = raw / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio_rgb(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    l1 = _relative_luminance_rgb(fg)
    l2 = _relative_luminance_rgb(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_root_tokens(css: str) -> dict[str, str]:
    root_block = _extract_css_rule_block(css, ":root")
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_block))


def _build_node_dialogue_harness(app_js_path: Path, test_script: str) -> str:
    """Build a Node.js harness that loads real app.js with a spec-faithful DOM mock."""
    return (
        r"""
const fs = require("fs");
const vm = require("vm");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;

function makeTextNode(text) {
  return {
    nodeType: 3,
    nodeValue: String(text ?? ""),
    get textContent() { return this.nodeValue; },
    set textContent(v) { this.nodeValue = String(v ?? ""); },
    parentNode: null,
    parentElement: null,
  };
}

function makeFragment() {
  return {
    nodeType: 11,
    childNodes: [],
    get children() { return this.childNodes.filter((n) => n.nodeType === 1); },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const items = child.childNodes.slice();
        child.childNodes = [];
        for (const item of items) this.appendChild(item);
        return child;
      }
      child.parentNode = this;
      child.parentElement = null;
      this.childNodes.push(child);
      return child;
    },
  };
}

function makeElement(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: String(tagName || "div").toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    childNodes: [],
    parentNode: null,
    parentElement: null,
    get children() { return this.childNodes.filter((n) => n.nodeType === 1); },
    get firstChild() { return this.childNodes[0] || null; },
    get title() { return attrs.get("title") || ""; },
    set title(v) { nativeTitleAssignments += 1; attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const token of String(v || "").split(/\s+/).filter(Boolean)) classes.add(token);
    },
    get textContent() {
      return this.childNodes.map((n) => n.textContent).join("");
    },
    set textContent(v) {
      for (const c of this.childNodes) { c.parentNode = null; c.parentElement = null; }
      this.childNodes = [];
      const s = String(v ?? "");
      if (s !== "") {
        const t = makeTextNode(s);
        t.parentNode = this;
        t.parentElement = this;
        this.childNodes.push(t);
      }
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        const items = child.childNodes.slice();
        child.childNodes = [];
        for (const item of items) this.appendChild(item);
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx !== -1) this.childNodes.splice(idx, 1);
      if (child) { child.parentNode = null; child.parentElement = null; }
      return child;
    },
    replaceChild(newChild, oldChild) {
      const idx = this.childNodes.indexOf(oldChild);
      if (idx === -1) throw new Error("oldChild not found in replaceChild");
      oldChild.parentNode = null;
      oldChild.parentElement = null;
      if (newChild.nodeType === 11) {
        const items = newChild.childNodes.slice();
        newChild.childNodes = [];
        for (const item of items) { item.parentNode = this; item.parentElement = this; }
        this.childNodes.splice(idx, 1, ...items);
      } else {
        newChild.parentNode = this;
        newChild.parentElement = this;
        this.childNodes.splice(idx, 1, newChild);
      }
      return oldChild;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 0, left: 0, bottom: 20, right: 100, width: 100, height: 20 };
    },
  };
}

const byId = new Map();
function getById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, makeElement(tag, id));
  }
  return byId.get(id);
}

const documentMock = {
  body: makeElement("body"),
  documentElement: makeElement("html"),
  activeElement: null,
  hidden: false,
  getElementById: (id) => getById(id),
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => makeElement(tag),
  createTextNode: (text) => makeTextNode(text),
  createDocumentFragment: () => makeFragment(),
  addEventListener: () => {},
  removeEventListener: () => {},
};

const windowMock = {
  document: documentMock,
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  scrollX: 0,
  scrollTo: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  matchMedia: () => ({ matches: false, addEventListener: () => {}, addListener: () => {} }),
  requestAnimationFrame: (fn) => fn(),
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  location: {
    origin: "http://127.0.0.1:8000",
    href: "http://127.0.0.1:8000/",
    pathname: "/",
    search: "",
    hash: "",
  },
  history: { replaceState: () => {} },
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }),
  getSelection: () => ({ isCollapsed: true, toString: () => "" }),
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  console,
  URL,
  URLSearchParams,
  Date,
  Math,
  RegExp,
  Map,
  Set,
  Array,
  Object,
  String,
  Number,
  Boolean,
  JSON,
  Error,
  Promise,
  performance: { now: () => Number(process.hrtime.bigint()) / 1e6 },
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
  fetch: windowMock.fetch,
  localStorage: windowMock.localStorage,
  sessionStorage: windowMock.sessionStorage,
  navigator: { clipboard: { writeText: () => Promise.resolve() } },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

let rawJs = fs.readFileSync("""
        + json.dumps(str(app_js_path))
        + r""", "utf8");
const iifeTail = /\}\)\(\);\s*$/;
if (!iifeTail.test(rawJs)) {
  throw new Error("Expected IIFE tail in app.js");
}
rawJs = rawJs.replace(
  iifeTail,
  "globalThis.__dialogueApi = {\n" +
  "  state,\n" +
  "  isLegacyDialogueBrick,\n" +
  "  parseLegacyDialogueBrick,\n" +
  "  renderLegacyDialogueBrickToFragment,\n" +
  "  classifyDialogueBareToken,\n" +
  "  highlightDialogueTechnicalTokensInElement,\n" +
  "  createClampableMarkdown,\n" +
  "  renderMarkdownToFragment,\n" +
  "};\n})();\n"
);

vm.createContext(sandbox);
vm.runInContext(rawJs, sandbox, { filename: "app.js" });

function walkAll(node, out = []) {
  if (!node) return out;
  out.push(node);
  if (Array.isArray(node.childNodes)) {
    for (const c of node.childNodes) walkAll(c, out);
  }
  return out;
}

function findElements(root, pred) {
  return walkAll(root).filter((n) => n.nodeType === 1 && pred(n));
}

const api = sandbox.__dialogueApi;
"""
        + test_script
    )


def test_scoped_dialogue_css_global_contracts_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-1, AC-3.2, AC-4.3 & DES-1..DES-8: Scoped CSS, global preservation, and WCAG AA."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    # 1. Scoped #boss-dialogue-thread rules
    thread_block = _extract_css_rule_block(css, "#boss-dialogue-thread")
    assert "gap: 9px;" in thread_block

    card_block = _extract_css_rule_block(css, "#boss-dialogue-thread .boss-dialogue-msg")
    assert "padding: 12px 14px;" in card_block
    assert "gap: 7px;" in card_block

    hdr_badge_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-header .badge"
    )
    assert "font-size: 0.72rem;" in hdr_badge_block

    hdr_meta_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-header .panel-meta"
    )
    assert "font-size: 0.75rem;" in hdr_meta_block
    assert "color: var(--text-muted);" in hdr_meta_block

    body_block = _extract_css_rule_block(css, "#boss-dialogue-thread .boss-dialogue-msg-body")
    assert "font-family: var(--font-sans);" in body_block
    assert "font-size: 15px;" in body_block
    assert "line-height: 1.65;" in body_block
    assert "color: var(--text-primary);" in body_block
    assert "max-width: 100%;" in body_block

    # 68ch reading measure on prose children
    measure_selector = (
        "#boss-dialogue-thread .boss-dialogue-msg-body h1,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body h2,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body h3,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body h4,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body h5,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body h6,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body p,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body li,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body .md-blockquote"
    )
    measure_block = _extract_css_rule_block(css, measure_selector)
    assert "max-width: 68ch;" in measure_block
    assert "overflow-wrap: anywhere;" in measure_block
    assert "word-break: break-word;" in measure_block

    # Vertical rhythm: 0.65rem paragraphs/lists, 0.4rem list items, wide blocks unconstrained
    para_list_block = _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg-body p,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body ul,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body ol",
    )
    assert "margin: 0 0 0.65rem;" in para_list_block

    li_block = _extract_css_rule_block(css, "#boss-dialogue-thread .boss-dialogue-msg-body li")
    assert "margin: 0 0 0.4rem;" in li_block

    task_li_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body li.md-task-item"
    )
    assert "margin-left: -18px;" in task_li_block

    task_nested_block = _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg-body li.md-task-item > ul,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body li.md-task-item > ol",
    )
    assert "margin: 0.35rem 0 0 20px;" in task_nested_block

    wide_block = _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg-body .md-code-block,\n"
        "#boss-dialogue-thread .boss-dialogue-msg-body .md-table-wrap",
    )
    assert "max-width: 100%;" in wide_block
    assert "overflow-x: auto;" in wide_block

    # Clamped height, spotlight fade, toggle separation
    clamp_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body.md-clamped-msg"
    )
    assert "max-height: 8.6em;" in clamp_block

    spotlight_fade_block = _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg.is-spotlight-target "
        ".boss-dialogue-msg-body.md-clamped-msg::after",
    )
    assert "var(--spotlight-bg)" in spotlight_fade_block

    toggle_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .clampable-block .btn-text-toggle"
    )
    assert "margin-top: 9px;" in toggle_block

    # Scoped inline code, file-link preservation, and semantic .note-token-* colors
    inline_code_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.md-inline-code"
    )
    assert "white-space: normal;" in inline_code_block
    assert "overflow-wrap: anywhere;" in inline_code_block
    assert "word-break: break-word;" in inline_code_block

    file_link_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.md-file-link"
    )
    assert "var(--info-border)" in file_link_block

    file_link_hover_block = _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.md-file-link:hover"
    )
    assert "border-color: var(--accent);" in file_link_hover_block
    assert "background-color: var(--bg-hover);" in file_link_hover_block

    assert "color: var(--info-text);" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.note-token-ticket"
    )
    assert "color: var(--neutral-text);" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.note-token-sha"
    )
    assert "color: var(--ok-text);" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.note-token-tests"
    )
    assert "color: var(--warn-text);" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body code.note-token-tests-partial"
    )

    # Mobile <= 640px card padding and tap-target height
    mobile_css = _extract_media_block(css, "(max-width: 640px)")
    assert "padding: 10px 12px;" in _extract_css_rule_block(
        mobile_css, "#boss-dialogue-thread .boss-dialogue-msg"
    )
    mobile_toggle = _extract_css_rule_block(mobile_css, "#boss-dialogue-thread .btn-text-toggle")
    assert "min-height: 34px;" in mobile_toggle
    assert "padding: 6px 8px;" in mobile_toggle

    # 2. Global contracts outside #boss-dialogue-thread remain untouched
    global_prose = _extract_css_rule_block(css, ".md-prose")
    assert "font-size: 15px;" in global_prose
    assert "line-height: 1.65;" in global_prose
    assert "max-width: 78ch;" in _extract_css_rule_block(css, ".md-prose p")
    assert "max-width: 78ch;" in _extract_css_rule_block(css, ".md-prose li")
    assert "max-width: 78ch;" in _extract_css_rule_block(css, ".md-prose .md-blockquote")
    assert "max-width: 100%;" in _extract_css_rule_block(css, ".boss-dialogue-msg-body")
    assert "max-height: 7.8em;" in _extract_css_rule_block(css, ".md-clamped-msg")

    # 3. WCAG AA >= 4.5:1 contrast audit against both --bg-input (#0e151f) and spotlight (#1a1912)
    tokens = _parse_root_tokens(css)
    surfaces = [tokens["--bg-input"], "#1a1912"]

    for surface_hex in surfaces:
        bg_rgb = _hex_to_rgb(surface_hex)
        assert _contrast_ratio_rgb(_hex_to_rgb(tokens["--text-primary"]), bg_rgb) >= 4.5
        assert _contrast_ratio_rgb(_hex_to_rgb(tokens["--text-muted"]), bg_rgb) >= 4.5
        assert _contrast_ratio_rgb(_hex_to_rgb(tokens["--accent"]), bg_rgb) >= 4.5
        # Semantic token pills composited over card surface
        assert (
            _contrast_ratio_rgb(
                _hex_to_rgb(tokens["--info-text"]),
                _blend_rgba_over_hex((56, 189, 248, 0.10), surface_hex),
            )
            >= 4.5
        )
        assert (
            _contrast_ratio_rgb(
                _hex_to_rgb(tokens["--neutral-text"]),
                _blend_rgba_over_hex((148, 163, 184, 0.12), surface_hex),
            )
            >= 4.5
        )
        assert (
            _contrast_ratio_rgb(
                _hex_to_rgb(tokens["--ok-text"]),
                _blend_rgba_over_hex((34, 197, 94, 0.10), surface_hex),
            )
            >= 4.5
        )
        assert (
            _contrast_ratio_rgb(
                _hex_to_rgb(tokens["--warn-text"]),
                _blend_rgba_over_hex((234, 179, 8, 0.12), surface_hex),
            )
            >= 4.5
        )

    # Inline code chip & role badges
    assert (
        _contrast_ratio_rgb(_hex_to_rgb(tokens["--info-text"]), _hex_to_rgb(tokens["--bg-card"]))
        >= 4.5
    )
    for fg_tok, bg_tok in (
        ("--info-text", "--info-bg"),
        ("--ok-text", "--ok-bg"),
        ("--neutral-text", "--neutral-bg"),
    ):
        assert _contrast_ratio_rgb(_hex_to_rgb(tokens[fg_tok]), _hex_to_rgb(tokens[bg_tok])) >= 4.5


def test_static_v23_parity_security_and_node_syntax_check(tmp_path: Path) -> None:
    """AC-4 & AC-5: content-hash asset parity, no-cache headers, zero unsafe sinks, node --check."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    parser = _HtmlAuditParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attrs == [], f"Native HTML title attributes found: {parser.title_attrs}"

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(r_plain.content).hexdigest()[:8]}"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    assert css.count("{") == css.count("}") and css.count("{") > 0

    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "document.writeln",
        "DOMParser",
        "createContextualFragment",
        "new Function",
        "srcdoc",
    ):
        assert sink not in js, f"Forbidden sink {sink!r} detected in app.js"
    assert re.search(r"\beval\s*\(", js) is None
    assert re.search(r'setAttribute\s*\(\s*["\']title["\']', js) is None

    # Validate app.js syntax directly with Node.js
    node_bin = _find_node_binary()
    app_js_path = materialized_app_js_path()
    syntax = subprocess.run(
        [node_bin, "--check", str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert syntax.returncode == 0, f"node --check failed:\n{syntax.stderr}"


def test_node_dom_legacy_debricking_boundaries_and_markdown_preservation(tmp_path: Path) -> None:
    """AC-2: Legacy >220-char de-bricking, exact boundaries, Markdown preservation & clamping."""
    client = _make_client(tmp_path)
    app_js_file = tmp_path / "app.js"
    app_js_file.write_text(client.get("/static/app.js").text, encoding="utf-8")
    node_bin = _find_node_binary()

    script = r"""
const assert = require("assert");

// 1. Real-world legacy Boss planning summary (> 220 chars, 0 newlines)
const realBossBrick =
  "Boss planning pass complete (base main b7eaced, 169/169 baseline pytest). " +
  "Authored .agent-board/SPEC.md for branch task/TKT-0013-improve-activity-notes-typography: " +
  "elevates NOTES to --text-primary (0.95rem/1.55), softens timestamp/project metadata, " +
  "separates structured chips (TKT-XXXX, SHA, pass ratios), " +
  "and adds deterministic pytest + Node DOM coverage.";

assert.strictEqual(api.isLegacyDialogueBrick(realBossBrick), true);
const brickWrap = api.createClampableMarkdown({
  text: realBossBrick,
  key: "ticket-msg|18|1|2026-12-12T10:00:00Z",
});
const brickBody = brickWrap.children[0];
const topParagraphs = brickBody.children.filter((el) => el.tagName === "P");
const topLists = brickBody.children.filter((el) => el.tagName === "UL");
assert.strictEqual(topParagraphs.length, 1, "Expected 1 concise lead <p>");
assert.strictEqual(topLists.length, 1, "Expected 1 scannable <ul>");
assert.strictEqual(topLists[0].className, "md-list md-ul");

const leadText = topParagraphs[0].textContent;
assert.ok(
  leadText.includes("Boss planning pass complete (base main b7eaced, 169/169 baseline pytest).")
);

const bulletTexts = topLists[0].children.map((li) => li.textContent);
assert.ok(bulletTexts.length >= 4, `Expected >=4 bullets, got ${bulletTexts.length}`);
const combinedText = [leadText, ...bulletTexts].join(" ");
for (const requiredPhrase of [
  "Boss planning pass complete (base main b7eaced, 169/169 baseline pytest).",
  "Authored .agent-board/SPEC.md for branch task/TKT-0013-improve-activity-notes-typography",
  "elevates NOTES to --text-primary (0.95rem/1.55)",
  "softens timestamp/project metadata",
  "separates structured chips (TKT-XXXX, SHA, pass ratios)",
  "adds deterministic pytest + Node DOM coverage.",
]) {
  assert.ok(combinedText.includes(requiredPhrase), `Dropped clause: ${requiredPhrase}`);
}
for (const b of bulletTexts) {
  assert.ok(b.trim().length > 0, "Empty <li> found");
  assert.ok(!/^[:;,\s]/.test(b), `Leading punctuation debris in bullet: ${JSON.stringify(b)}`);
}

// Clamping + Show more / Show less toggle + state.expandedNotes persistence
assert.strictEqual(brickBody.classList.contains("md-clamped-msg"), true);
const toggleBtn = brickWrap.children.find((el) => el.tagName === "BUTTON");
assert.ok(toggleBtn, "Expected Show more button on long de-bricked comment");
assert.strictEqual(toggleBtn.textContent, "Show more");
assert.strictEqual(toggleBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(toggleBtn.getAttribute("aria-controls"), brickBody.id);
toggleBtn.click();
assert.strictEqual(brickBody.classList.contains("md-clamped-msg"), false);
assert.strictEqual(toggleBtn.textContent, "Show less");
assert.strictEqual(toggleBtn.getAttribute("aria-expanded"), "true");
assert.strictEqual(api.state.expandedNotes.has("ticket-msg|18|1|2026-12-12T10:00:00Z"), true);

// Re-render simulates live refresh tick -> stays expanded
const brickWrapAfterRefresh = api.createClampableMarkdown({
  text: realBossBrick,
  key: "ticket-msg|18|1|2026-12-12T10:00:00Z",
});
assert.strictEqual(brickWrapAfterRefresh.children[0].classList.contains("md-clamped-msg"), false);
assert.strictEqual(brickWrapAfterRefresh.children[1].getAttribute("aria-expanded"), "true");

// 2. Exact length boundary: 220 chars (NOT de-bricked) vs 221 chars (de-bricked)
const baseTwoSentences =
  "First planning sentence establishes the baseline context for this ticket clearly. " +
  "Second planning sentence adds follow-up scope details covering every verification step ";
const exact220 = (baseTwoSentences + "x".repeat(220)).slice(0, 219) + ".";
const exact221 = (baseTwoSentences + "x".repeat(221)).slice(0, 220) + ".";
assert.strictEqual(exact220.length, 220);
assert.strictEqual(exact221.length, 221);
assert.strictEqual(api.isLegacyDialogueBrick(exact220), false);
assert.strictEqual(api.isLegacyDialogueBrick(exact221), true);

const shortWrap = api.createClampableMarkdown({ text: exact220 });
assert.strictEqual(shortWrap.children[0].children.filter((e) => e.tagName === "UL").length, 0);
assert.strictEqual(shortWrap.children[0].children.filter((e) => e.tagName === "P").length, 1);

const long221Wrap = api.createClampableMarkdown({ text: exact221 });
assert.strictEqual(long221Wrap.children[0].children.filter((e) => e.tagName === "P").length, 1);
assert.strictEqual(long221Wrap.children[0].children.filter((e) => e.tagName === "UL").length, 1);

// 3. Semicolon brick + CRLF normalization + URL/abbreviation/nested-paren safety
const semiBrick =
  "  Summary of release checks for TKT-0018: " +
  "verified https://example.com/v1.2 docs (e.g. setup, vs. legacy); " +
  "validated i.e. balanced `a: b, c. D; e` backticks and ((nested: x, y; z. Next)) spans; " +
  "confirmed 444/444 pytest tests pass cleanly on main 611fa85.\r\n";
const semiWrap = api.createClampableMarkdown({ text: semiBrick });
const semiBody = semiWrap.children[0];
const semiList = semiBody.children.find((e) => e.tagName === "UL");
assert.ok(semiList, "Expected semicolon brick to split into list");
const semiItems = semiList.children.map((li) => li.textContent);
assert.strictEqual(
  semiItems.length,
  3,
  `Expected 3 semicolon bullets, got ${JSON.stringify(semiItems)}`
);
assert.ok(semiItems[0].includes("https://example.com/v1.2"));
assert.ok(semiItems[0].includes("(e.g. setup, vs. legacy)"));
assert.ok(semiItems[1].includes("a: b, c. D; e"));
assert.ok(semiItems[1].includes("((nested: x, y; z. Next))"));
assert.ok(semiItems[2].includes("444/444"));

// 3b. Unicode / non-ASCII semicolon & comma clauses + Unicode colon intro preserved verbatim
const unicodeBrick =
  "日本語レビュー TKT-0018 across Boss dialogue cards in src/nostromo_hq/static/app.js on branch " +
  "task/TKT-0018-improve-boss-dialogue-typography-legacy: " +
  "レイアウト確認, проверка мобильной вёрстки, " +
  "and confirmed 448/448 pytest pass cleanly on main 611fa85.";
assert.strictEqual(api.isLegacyDialogueBrick(unicodeBrick), true);
const unicodeBody = api.createClampableMarkdown({ text: unicodeBrick }).children[0];
const unicodeBullets = unicodeBody.children
  .find((e) => e.tagName === "UL")
  .children.map((li) => li.textContent);
assert.strictEqual(unicodeBullets.length, 3);
assert.ok(unicodeBody.textContent.includes("日本語レビュー"));
assert.ok(unicodeBullets[0].includes("レイアウト確認"));
assert.ok(unicodeBullets[1].includes("проверка мобильной вёрстки"));

// 4. Single long sentence with no punctuation -> no crash, renders single <p>, no empty <ul>
const unpunctuated = "word ".repeat(65).trim();
assert.ok(unpunctuated.length > 220);
const unpunctWrap = api.createClampableMarkdown({ text: unpunctuated });
assert.strictEqual(unpunctWrap.children[0].children.filter((e) => e.tagName === "P").length, 1);
assert.strictEqual(unpunctWrap.children[0].children.filter((e) => e.tagName === "UL").length, 0);

// 5. Explicit Markdown preservation (all 7 block constructs MUST bypass legacy de-bricking)
const longFiller = "Detailed explanation text ".repeat(12).trim();
const markdownSamples = [
  `${longFiller}.\n\nSecond paragraph with explicit blank line separator.`,
  `## Heading Section\n${longFiller}.`,
  `- Bullet one for ${longFiller}.\n- Bullet two item.`,
  `1. Ordered step one for ${longFiller}.\n2. Ordered step two.`,
  "```python\n# " + longFiller + "\nTKT-0018 b7eaced 169/169 --text-primary\n```",
  `> Quoted line with ${longFiller}.`,
  `${longFiller}.\n---`,
  `| Col A | Col B |\n| --- | --- |\n| ${longFiller} | ok |`,
];
for (const sample of markdownSamples) {
  assert.ok(sample.length > 220, "Markdown sample must exceed 220 chars");
  assert.strictEqual(
    api.isLegacyDialogueBrick(sample),
    false,
    `Explicit Markdown must NOT be classified as legacy brick: ${sample.slice(0, 60)}`
  );
}

// Multi-paragraph Markdown stays 2 <p> elements (never converted into synthetic <ul>)
const multiParaWrap = api.createClampableMarkdown({ text: markdownSamples[0] });
assert.strictEqual(multiParaWrap.children[0].children.filter((e) => e.tagName === "P").length, 2);
assert.strictEqual(multiParaWrap.children[0].children.filter((e) => e.tagName === "UL").length, 0);

// Heading Markdown keeps <h2>
const headingWrap = api.createClampableMarkdown({ text: markdownSamples[1] });
assert.strictEqual(headingWrap.children[0].children.filter((e) => e.tagName === "H2").length, 1);

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""

    harness = _build_node_dialogue_harness(app_js_file, script)
    result = subprocess.run(
        [node_bin, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert result.stdout.strip() == "OK"


def test_node_dom_bare_technical_tokens_exclusions_xss_and_redos(tmp_path: Path) -> None:
    """AC-3 & AC-4: All 6 bare token classes, boundary exclusions, no double-wrap, XSS & ReDoS."""
    client = _make_client(tmp_path)
    app_js_file = tmp_path / "app.js"
    app_js_file.write_text(client.get("/static/app.js").text, encoding="utf-8")
    node_bin = _find_node_binary()

    script = r"""
const assert = require("assert");

// 1. All 6 bare token classes + trailing punctuation stripping + branch precedence over TKT-XXXX
const tokenMsg =
  "Ticket TKT-0018 on branch task/TKT-0018-improve-boss-dialogue-typography-legacy. " +
  "Updated .agent-board/SPEC.md, src/nostromo_hq/static/app.js, and (tests/test_foo.py). " +
  "Uses --text-primary, --bg-input, and --accent at commit b7eaced and 611fa85. " +
  "Results: 169/169. Partial: 52/54. Zero: 0/0.";

const tokenWrap = api.createClampableMarkdown({ text: tokenMsg, enhanceDialogue: true });
const tokenBody = tokenWrap.children[0];
const codes = findElements(
  tokenBody,
  (el) => el.tagName === "CODE" || (el.tagName === "BUTTON" && el.classList.contains("note-token"))
);
const byText = new Map();
for (const c of codes) {
  byText.set(c.textContent, c.className);
}

// Ticket key (TKT-0029: interactive jump button)
assert.strictEqual(byText.get("TKT-0018"), "note-token note-token-ticket note-token-link");
// Atomic branch name (embedded TKT-0018 must NOT be split into a second ticket pill)
assert.strictEqual(
  byText.get("task/TKT-0018-improve-boss-dialogue-typography-legacy"),
  "md-inline-code"
);
const ticketPills = codes.filter((c) => c.classList.contains("note-token-ticket"));
assert.strictEqual(
  ticketPills.length,
  1,
  "Branch-embedded TKT-0018 must not split into ticket pill"
);
assert.strictEqual(ticketPills[0].tagName, "BUTTON");
// Relative repo paths (board artifacts become jump buttons; trailing punct stripped)
assert.strictEqual(
  byText.get(".agent-board/SPEC.md"),
  "note-token note-token-artifact note-token-link"
);
assert.strictEqual(byText.get("src/nostromo_hq/static/app.js"), "md-inline-code");
assert.strictEqual(byText.get("tests/test_foo.py"), "md-inline-code");
assert.ok(!byText.has(".agent-board/SPEC.md,"));
assert.ok(!byText.has("tests/test_foo.py)"));
// CSS custom properties
assert.strictEqual(byText.get("--text-primary"), "md-inline-code");
assert.strictEqual(byText.get("--bg-input"), "md-inline-code");
assert.strictEqual(byText.get("--accent"), "md-inline-code");
// 7-char mixed-hex SHAs
assert.strictEqual(byText.get("b7eaced"), "note-token note-token-sha");
assert.strictEqual(byText.get("611fa85"), "note-token note-token-sha");
// Pass & partial ratios (sentence-ending '.' kept outside <code>)
assert.strictEqual(byText.get("169/169"), "note-token note-token-tests");
assert.strictEqual(byText.get("52/54"), "note-token note-token-tests-partial");
assert.strictEqual(byText.get("0/0"), "note-token note-token-tests-partial");
assert.ok(!byText.has("169/169."));
assert.ok(!byText.has("52/54."));
assert.ok(!byText.has("0/0."));

// 2. Non-pass outcome ratios across intervening punctuation/brackets/inline tags MUST be amber
const nonPassMsg =
  "Outcomes: (169/169) failed, [12/12] skipped, 10/10: errors, " +
  "8/8 - failing, 5/5 — failed, 7/7 pytest errored, **9/9** *failed*, 4/4 *skipped*.";
const nonPassBody = api.createClampableMarkdown({ text: nonPassMsg }).children[0];
const nonPassCodes = findElements(nonPassBody, (el) => el.tagName === "CODE");
assert.strictEqual(nonPassCodes.length, 8);
for (const c of nonPassCodes) {
  assert.strictEqual(
    c.className,
    "note-token note-token-tests-partial",
    `Expected amber partial pill for ${c.textContent}, got ${c.className}`
  );
}

// Block boundary isolation: nested sub-list "failed" MUST NOT taint parent list item's pass ratio
const blockBoundaryMd = "- 169/169\n  - failed sub-check\n- [ ] **12/12** skipped in task";
const blockBoundaryBody = api.createClampableMarkdown({ text: blockBoundaryMd }).children[0];
const blockBoundaryCodes = new Map(
  findElements(blockBoundaryBody, (el) => el.tagName === "CODE").map((c) => [
    c.textContent,
    c.className,
  ])
);
assert.strictEqual(blockBoundaryCodes.get("169/169"), "note-token note-token-tests");
assert.strictEqual(blockBoundaryCodes.get("12/12"), "note-token note-token-tests-partial");

// 3. Exclusions: decimals, versions, file extensions, dates, CSS hex colors, non-SHAs, bare dashes
const exclusionMsg =
  "Ignore 1/2.5, 1.2/3.4, 1/2.py, 2026/12/12, 0.95rem/1.55, " +
  "#182231, #a1b2c3d, cabbage, 1234567, /b7eaced, -b7eaced, _b7eaced, a1b2c3d4, " +
  "b7eaced.js, foo.b7eaced, bare --, ---, -->, foo--bar.";
const exclusionBody = api.createClampableMarkdown({ text: exclusionMsg }).children[0];
const exclusionCodes = findElements(exclusionBody, (el) => el.tagName === "CODE");
const unexpectedTokens = exclusionCodes.map((c) => [c.textContent, c.className]);
assert.strictEqual(
  exclusionCodes.length,
  0,
  `Unexpected false-positive badges: ${JSON.stringify(unexpectedTokens)}`
);

// 4. Never double-wrap or mutate inside <code>, <pre>, code.md-file-link, or <a>
const protectedMd = [
  "Inline `TKT-0018 b7eaced 169/169 --text-primary` stays single code.",
  "",
  "Links [TKT-0018 src/app.js](https://example.com) and " +
    "[SPEC.md](file:///repo/.agent-board/SPEC.md) stay untouched.",
  "",
  "```txt",
  "TKT-0018 b7eaced 169/169 --text-primary src/app.js task/TKT-0018-demo",
  "```",
].join("\n");
const protectedBody = api.createClampableMarkdown({ text: protectedMd }).children[0];

// No nested <code> inside <code>, <pre>, or <a>
const allCodeEls = findElements(protectedBody, (el) => el.tagName === "CODE");
for (const codeEl of allCodeEls) {
  const nestedCodes = findElements(codeEl, (el) => el !== codeEl && el.tagName === "CODE");
  assert.strictEqual(nestedCodes.length, 0, `Nested <code> inside ${codeEl.textContent}`);
}
const preEl = findElements(protectedBody, (el) => el.tagName === "PRE")[0];
assert.ok(preEl, "Expected fenced <pre>");
assert.strictEqual(preEl.children.length, 1);
assert.strictEqual(preEl.children[0].tagName, "CODE");
assert.strictEqual(
  findElements(preEl.children[0], (el) => el !== preEl.children[0] && el.tagName === "CODE").length,
  0,
  "Tokens inside fenced code block must not be wrapped"
);
const anchorEl = findElements(protectedBody, (el) => el.tagName === "A")[0];
assert.ok(anchorEl, "Expected external <a> link");
assert.strictEqual(
  findElements(anchorEl, (el) => el.tagName === "CODE").length,
  0,
  "Tokens inside <a> link must not be wrapped"
);
const fileChip = findElements(
  protectedBody,
  (el) => el.tagName === "CODE" && el.classList.contains("md-file-link")
)[0];
assert.ok(fileChip, "Expected code.md-file-link chip");
assert.strictEqual(fileChip.textContent, "SPEC.md");

// 5. Adversarial XSS payloads in both legacy brick and Markdown stay strictly inert text
const xssBrick =
  "Security review for TKT-0018 <script>alert(1)</script> and <img src=x onerror=alert(1)>: " +
  "verified <svg onload=alert(1)> rendering, checked src/nostromo_hq/static/app.js sanitization, " +
  "and confirmed zero unsafe sinks remain across the Boss dialogue thread in commit 611fa85.";
assert.strictEqual(api.isLegacyDialogueBrick(xssBrick), true);
const xssBrickBody = api.createClampableMarkdown({ text: xssBrick }).children[0];
const dangerousTags = new Set(["SCRIPT", "IMG", "SVG", "IFRAME", "OBJECT", "EMBED"]);
assert.strictEqual(
  findElements(xssBrickBody, (el) => dangerousTags.has(el.tagName)).length,
  0,
  "XSS payload must not create dangerous elements in legacy brick"
);
assert.ok(xssBrickBody.textContent.includes("<script>alert(1)</script>"));
assert.ok(xssBrickBody.textContent.includes("<img src=x onerror=alert(1)>"));

const xssMd = "- <script>alert(1)</script>\n- <img src=x onerror=alert(1)> for TKT-0018";
const xssMdBody = api.createClampableMarkdown({ text: xssMd }).children[0];
assert.strictEqual(findElements(xssMdBody, (el) => dangerousTags.has(el.tagName)).length, 0);
assert.ok(xssMdBody.textContent.includes("<script>alert(1)</script>"));

// 6. Linear-time ReDoS check (measure process CPU time so parallel host load does not flake)
const adversarialInputs = [
  "(".repeat(2500) + ": a, b; c. D " + ")".repeat(2500),
  "`".repeat(5000) + " TKT-0018 src/app.js",
  "task/" +
    "a-".repeat(2500) +
    " --" +
    "x-".repeat(1000) +
    " " +
    "1".repeat(1000) +
    "/" +
    "2".repeat(1000),
  "169/169" + " )]}:,;–—-".repeat(600) + " passed",
];
for (const payload of adversarialInputs) {
  const cpuStart = process.cpuUsage();
  api.createClampableMarkdown({ text: payload });
  const cpuDelta = process.cpuUsage(cpuStart);
  const cpuMs = (cpuDelta.user + cpuDelta.system) / 1000;
  assert.ok(cpuMs < 250, `Adversarial input took ${cpuMs.toFixed(1)}ms CPU (>= 250ms)`);
}

assert.strictEqual(innerHtmlAssignments, 0);
assert.strictEqual(nativeTitleAssignments, 0);
process.stdout.write("OK\n");
"""

    harness = _build_node_dialogue_harness(app_js_file, script)
    result = subprocess.run(
        [node_bin, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert result.stdout.strip() == "OK"
