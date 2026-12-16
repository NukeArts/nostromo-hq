"""Tests for the dedicated phone-friendly /agent-specs page and allowlisted info-guide API."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import STATIC_DIR, create_app
from nostromo_hq.collectors.info_guide import AGENT_SPECS_ALLOWLIST
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    STANDALONE_CSS_MODULES,
    STANDALONE_JS_MODULES,
)
from tests._test_helpers import find_node_binary

EXPECTED_FACTORY_ORDER = [
    "global-rules",
    "boss",
    "ui-designer",
    "dev",
    "qa",
    "ui-grader",
    "security-auditor",
    "refactor-auditor",
    "researcher",
    "design-system",
    "design-checkup",
    "lab-test",
]

SECURITY_HEADER_NAMES = (
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
    "Permissions-Policy",
    "Content-Security-Policy",
)


def _populate_mock_gemini_dir(tmp_path: Path, *, use_symlinks: bool = False) -> Path:
    """Create a deterministic mock ~/.gemini directory with all 12 allowlisted specs."""
    gemini_dir = tmp_path / "gemini"
    workflows_dir = gemini_dir / "workflows"
    workflows_dir.mkdir(parents=True)

    target_root = tmp_path / "nostromo-meta" / "gemini"
    if use_symlinks:
        (target_root / "workflows").mkdir(parents=True)

    for spec in AGENT_SPECS_ALLOWLIST:
        body = (
            f"# {spec.label}\n\n"
            f"Live specification for `{spec.id}`.\n\n"
            f"- Safe link: [Docs](https://example.com/{spec.id})\n"
            f"- XSS probe: <script>alert('{spec.id}')</script>\n"
        )
        if use_symlinks:
            real_file = target_root / spec.relative_path
            real_file.write_text(body, encoding="utf-8")
            link_path = gemini_dir / spec.relative_path
            link_path.symlink_to(real_file)
        else:
            file_path = gemini_dir / spec.relative_path
            file_path.write_text(body, encoding="utf-8")

    return gemini_dir


def _make_client(tmp_path: Path, gemini_dir: Path) -> TestClient:
    settings = DashboardSettings(
        gemini_dir=gemini_dir,
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_agent_specs_page_security_headers_csp_and_structure(tmp_path: Path) -> None:
    """GET /agent-specs returns 200 with identical security headers/CSP to / and expected DOM."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    with _make_client(tmp_path, gemini_dir) as client:
        index_res = client.get("/")
        specs_res = client.get("/agent-specs")

    assert index_res.status_code == 200
    assert specs_res.status_code == 200
    assert specs_res.headers.get("Cache-Control") == "no-cache"

    for header_name in SECURITY_HEADER_NAMES:
        assert specs_res.headers.get(header_name) == index_res.headers.get(header_name), (
            f"Header mismatch for {header_name}"
        )

    html = specs_res.text
    assert 'id="agent-specs-page"' in html
    assert 'id="agent-specs-strip"' in html
    assert 'id="agent-specs-reader"' in html
    assert 'id="agent-specs-reader-body"' in html
    assert 'id="agent-specs-back-link"' in html
    assert 'id="agent-specs-text-size-btn"' in html
    assert 'id="agent-specs-theme-btn"' in html
    # Zero native title="..." tooltips on custom controls
    assert " title=" not in html

    # Verify inline theme init script SHA-256 is permitted by CSP
    inline_scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
    assert len(inline_scripts) == 1
    digest = base64.b64encode(hashlib.sha256(inline_scripts[0].encode("utf-8")).digest()).decode(
        "ascii"
    )
    csp = specs_res.headers["Content-Security-Policy"]
    assert f"'sha256-{digest}'" in csp

    # Content-hash cache busting is injected on CSS and JS links
    assert re.search(r"/static/css/agent-specs-page\.css\?v=[0-9a-f]{8}", html)
    assert re.search(r"/static/js/agent-specs-page\.js\?v=[0-9a-f]{8}", html)


def test_info_guide_specs_returns_all_12_in_factory_order(tmp_path: Path) -> None:
    """GET /api/info-guide/specs returns all 12 specs in exact factory order with live content."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path, use_symlinks=False)
    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get("/api/info-guide/specs")

    assert res.status_code == 200
    payload = res.json()
    assert payload["count"] == 12
    specs = payload["specs"]
    assert [item["id"] for item in specs] == EXPECTED_FACTORY_ORDER

    for item in specs:
        assert item["available"] is True
        assert item["error"] is None
        assert item["label"]
        assert item["role_color"]
        assert item["tldr"]
        assert item["source_path"].startswith("~/.gemini/")
        assert str(tmp_path) not in item["source_path"]
        assert f"Live specification for `{item['id']}`." in item["content"]


def test_info_guide_specs_resolves_symlinks_cleanly(tmp_path: Path) -> None:
    """Allowlisted symlinked specs (mirroring live ~/.gemini -> nostromo-meta) load cleanly."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path, use_symlinks=True)
    with _make_client(tmp_path, gemini_dir) as client:
        list_res = client.get("/api/info-guide/specs")
        boss_res = client.get("/api/info-guide/specs/boss")

    assert list_res.status_code == 200
    assert all(item["available"] is True for item in list_res.json()["specs"])

    assert boss_res.status_code == 200
    boss = boss_res.json()
    assert boss["id"] == "boss"
    assert boss["available"] is True
    assert boss["source_path"] == "~/.gemini/workflows/boss.md"
    assert "Live specification for `boss`." in boss["content"]


@pytest.mark.parametrize(
    ("bad_id", "expected_statuses"),
    [
        ("unknown", {404}),
        ("not-in-allowlist", {404}),
        ("..%2Fetc%2Fpasswd", {400, 404}),
        ("workflows/boss.md", {400, 404}),
        ("../../GEMINI.md", {400, 404}),
        ("BOSS", {400, 404}),
        ("boss%00.md", {400, 404}),
    ],
)
def test_info_guide_rejects_unknown_and_traversal_ids(
    tmp_path: Path,
    bad_id: str,
    expected_statuses: set[int],
) -> None:
    """Unknown or path-traversal spec IDs are rejected with HTTP 400/404."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get(f"/api/info-guide/specs/{bad_id}")

    assert res.status_code in expected_statuses
    assert "root:" not in res.text


def test_info_guide_missing_and_non_markdown_spec_graceful_fallback(tmp_path: Path) -> None:
    """Missing files, broken symlinks, or non-.md symlink targets degrade gracefully."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    # Remove dev.md
    (gemini_dir / "workflows" / "dev.md").unlink()
    # Replace qa.md with a symlink pointing to a non-.md file
    secret_txt = tmp_path / "secret.txt"
    secret_txt.write_text("SHOULD_NOT_BE_READ", encoding="utf-8")
    qa_path = gemini_dir / "workflows" / "qa.md"
    qa_path.unlink()
    qa_path.symlink_to(secret_txt)

    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get("/api/info-guide/specs")
        dev_res = client.get("/api/info-guide/specs/dev")
        qa_res = client.get("/api/info-guide/specs/qa")

    assert res.status_code == 200
    by_id = {item["id"]: item for item in res.json()["specs"]}
    assert by_id["boss"]["available"] is True
    assert by_id["dev"]["available"] is False
    assert by_id["dev"]["content"] == ""
    assert by_id["dev"]["error"]
    assert by_id["qa"]["available"] is False
    assert "SHOULD_NOT_BE_READ" not in by_id["qa"]["content"]

    assert dev_res.status_code == 200
    assert dev_res.json()["available"] is False
    assert qa_res.status_code == 200
    assert qa_res.json()["available"] is False


def test_hq_header_includes_agent_specs_link_in_utility_controls(tmp_path: Path) -> None:
    """GET / renders Agent Specs link inside .header-utility-controls beside Tickets."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get("/")

    assert res.status_code == 200
    html = res.text
    util_match = re.search(
        r'<div class="header-utility-controls">(.*?)</div>\s*</div>\s*</header>',
        html,
        flags=re.DOTALL,
    )
    assert util_match is not None
    utility_block = util_match.group(1)
    assert 'id="tickets-nav-btn"' in utility_block
    assert 'id="agent-specs-nav-btn"' in utility_block
    assert 'href="/agent-specs"' in utility_block
    assert "Agent Specs" in utility_block


def test_agent_specs_static_hygiene_and_manifest_registration() -> None:
    """Static JS/CSS modules obey zero-innerHTML, zero-scroll-trap, and token-only rules."""
    assert "agent-specs-page.css" in STANDALONE_CSS_MODULES
    assert "agent-specs-page.js" in STANDALONE_JS_MODULES
    assert "agent-specs-page.css" not in CSS_BUNDLE_ORDER
    assert "agent-specs-page.js" not in JS_BUNDLE_ORDER

    js_text = (STATIC_DIR / "js" / "agent-specs-page.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "outerHTML" not in js_text
    assert "insertAdjacentHTML" not in js_text
    assert "document.write" not in js_text
    assert "renderMarkdownToFragment" in js_text
    assert 'DEFAULT_SPEC_ID = "global-rules"' in js_text
    assert "hashchange" in js_text

    css_text = (STATIC_DIR / "css" / "agent-specs-page.css").read_text(encoding="utf-8")
    assert "overflow-y: auto" not in css_text
    assert "overflow-y: scroll" not in css_text
    # Zero hard-coded hex colors in agent-specs-page.css
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", css_text) is None
    assert "repeat(2, minmax(0, 1fr))" in css_text
    assert "min-height: 44px" in css_text


def test_agent_specs_js_runtime_hash_fallback_switching_and_xss_safety() -> None:
    """Standalone JS boots cleanly, falls back on invalid hash, switches specs, and blocks XSS."""
    node = find_node_binary()
    js_dir = STATIC_DIR / "js"
    script = r"""
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const jsDir = process.argv[1];
const parserSrc = fs.readFileSync(path.join(jsDir, "markdown-parser.js"), "utf8");
const mdSrc = fs.readFileSync(path.join(jsDir, "markdown.js"), "utf8");
const pageSrc = fs.readFileSync(path.join(jsDir, "agent-specs-page.js"), "utf8");

class MockClassList {
  constructor() { this.set = new Set(); }
  add(...names) { names.forEach((n) => this.set.add(n)); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) { this.set.delete(name); return false; }
      this.set.add(name); return true;
    }
    if (force) { this.set.add(name); return true; }
    this.set.delete(name); return false;
  }
  contains(name) { return this.set.has(name); }
}

class MockEl {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.className = "";
    this.classList = new MockClassList();
    this.textContent = "";
    this.children = [];
    this.attrs = {};
    this.dataset = {};
    this.listeners = {};
    this.href = "";
    this.target = "";
    this.rel = "";
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(child) {
    if (child && child.tagName === "#FRAGMENT") {
      for (const c of child.children) this.children.push(c);
    } else if (child) {
      this.children.push(child);
    }
    return child;
  }
  replaceChildren(...items) {
    this.children = [];
    for (const item of items) this.appendChild(item);
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  click() {
    for (const fn of (this.listeners.click || [])) fn({});
  }
}

const byId = new Map();
function reg(id, tag = "div") {
  const node = new MockEl(tag);
  byId.set(id, node);
  return node;
}

const body = reg("agent-specs-page", "body");
body.setAttribute("data-standalone", "agent-specs");
const backLink = reg("agent-specs-back-link", "a");
const textSizeBtn = reg("agent-specs-text-size-btn", "button");
const themeBtn = reg("agent-specs-theme-btn", "button");
reg("agent-specs-icon-sun", "svg");
reg("agent-specs-icon-moon", "svg");
const stripEl = reg("agent-specs-strip", "div");
const errorEl = reg("agent-specs-error", "div");
errorEl.classList.add("hidden");
reg("agent-specs-reader-dot", "span");
const readerTitle = reg("agent-specs-reader-title", "h2");
const readerSource = reg("agent-specs-reader-source", "code");
const readerTldr = reg("agent-specs-reader-tldr", "p");
const readerBody = reg("agent-specs-reader-body", "div");

const docEl = new MockEl("html");
docEl.setAttribute("data-theme", "dark");
const storage = new Map();
const winListeners = {};

const mockSpecs = [
  {
    id: "global-rules",
    label: "Global Rules",
    role_color: "global",
    tldr: "Core shared standards.",
    source_path: "~/.gemini/GEMINI.md",
    available: true,
    content:
      "# Global\n\nSafe [Docs](https://example.com) and bad " +
      "[XSS](javascript:alert(1)) and <script>alert(2)</script>.",
    error: null,
  },
  {
    id: "boss",
    label: "Boss",
    role_color: "boss",
    tldr: "Plans and orchestrates work.",
    source_path: "~/.gemini/workflows/boss.md",
    available: true,
    content: "# Boss\n\nOrchestrates crews.",
    error: null,
  },
];

const ctx = {
  location: { hash: "#invalid-nonexistent-spec", pathname: "/agent-specs", search: "" },
  history: {
    pushState(_s, _t, url) { ctx.location.hash = url; },
    replaceState() {},
  },
  localStorage: {
    getItem(k) { return storage.has(k) ? storage.get(k) : null; },
    setItem(k, v) { storage.set(k, String(v)); },
  },
  addEventListener(type, fn) {
    if (!winListeners[type]) winListeners[type] = [];
    winListeners[type].push(fn);
  },
  fetch: async () => ({
    ok: true,
    status: 200,
    json: async () => ({ specs: mockSpecs, count: mockSpecs.length }),
  }),
  document: {
    documentElement: docEl,
    getElementById: (id) => byId.get(id) || null,
    querySelector: () => null,
    createElement: (tag) => new MockEl(tag),
    createDocumentFragment: () => new MockEl("#FRAGMENT"),
    createTextNode: (t) => ({
      nodeType: 3,
      tagName: "#TEXT",
      textContent: String(t),
      children: [],
    }),
  },
  URL,
  Map,
  Set,
};
ctx.window = ctx;
const win = ctx;

vm.createContext(ctx);
vm.runInContext(parserSrc + "\n" + mdSrc + "\n" + pageSrc, ctx);

function collectNodes(node, out = []) {
  if (!node) return out;
  out.push(node);
  for (const child of (node.children || [])) collectNodes(child, out);
  return out;
}

setImmediate(() => {
  const initialTitle = readerTitle.textContent;
  const initialNodes = collectNodes(readerBody);
  const scriptTags = initialNodes.filter((n) => n.tagName === "SCRIPT");
  const anchors = initialNodes.filter((n) => n.tagName === "A");
  const badHrefs = anchors.filter((a) => String(a.href || "").startsWith("javascript:"));
  const safeAnchor = anchors.find((a) => a.href === "https://example.com/" || a.href === "https://example.com");

  // Click Boss button
  const bossBtn = stripEl.children.find((b) => b.dataset.specId === "boss");
  bossBtn.click();
  const afterBossHash = win.location.hash;
  const afterBossTitle = readerTitle.textContent;
  const activeCount = stripEl.children.filter((b) => b.classList.contains("is-active")).length;

  // Toggle theme & text size
  themeBtn.click();
  textSizeBtn.click();

  process.stdout.write(JSON.stringify({
    initialTitle,
    scriptTagCount: scriptTags.length,
    badHrefCount: badHrefs.length,
    safeAnchorTarget: safeAnchor ? safeAnchor.target : null,
    safeAnchorRel: safeAnchor ? safeAnchor.rel : null,
    afterBossHash,
    afterBossTitle,
    activeCount,
    themeAfterToggle: docEl.getAttribute("data-theme"),
    textSizeAfterToggle: docEl.getAttribute("data-text-size"),
    backLinkHref: backLink.href,
  }));
});
"""
    proc = subprocess.run(
        [str(node), "-e", script, str(js_dir)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result["initialTitle"] == "Global Rules"
    assert result["scriptTagCount"] == 0
    assert result["badHrefCount"] == 0
    assert result["safeAnchorTarget"] == "_blank"
    assert result["safeAnchorRel"] == "noopener noreferrer"
    assert result["afterBossHash"] == "#boss"
    assert result["afterBossTitle"] == "Boss"
    assert result["activeCount"] == 1
    assert result["themeAfterToggle"] == "light"
    assert result["textSizeAfterToggle"] == "large"
    assert result["backLinkHref"] == "/?theme=light&textSize=large"
