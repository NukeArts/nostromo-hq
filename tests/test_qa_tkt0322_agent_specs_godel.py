"""Adversarial QA GÖDEL regression tests for TKT-0322 (/agent-specs and info-guide API)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import STATIC_DIR, create_app
from nostromo_hq.collectors.info_guide import AGENT_SPECS_ALLOWLIST, MAX_SPEC_BYTES
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import find_node_binary


def _populate_mock_gemini_dir(tmp_path: Path) -> Path:
    """Create a complete mock ~/.gemini tree with all 12 allowlisted specs."""
    gemini_dir = tmp_path / "gemini"
    (gemini_dir / "workflows").mkdir(parents=True)
    for spec in AGENT_SPECS_ALLOWLIST:
        target = gemini_dir / spec.relative_path
        target.write_text(f"# {spec.label}\n\nSpec `{spec.id}`.\n", encoding="utf-8")
    return gemini_dir


def _make_client(
    tmp_path: Path,
    gemini_dir: Path,
    *,
    auth_token: str | None = None,
) -> TestClient:
    settings = DashboardSettings(
        gemini_dir=gemini_dir,
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
        auth_token=auth_token,
        allow_insecure_bind=True,
    )
    return TestClient(create_app(settings=settings))


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Filesystem, symlink-loop, size-limit & UTF-8 boundary paradoxes
# ---------------------------------------------------------------------------


def test_godel_filesystem_and_encoding_boundaries_degrade_gracefully(tmp_path: Path) -> None:
    """Symlink loops, directories, broken links, oversized & invalid UTF-8 specs never 500."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    workflows = gemini_dir / "workflows"

    # 1. Symlink loop (ELOOP): boss.md -> loop_a.md -> boss.md
    boss_path = workflows / "boss.md"
    loop_a = workflows / "loop_a.md"
    boss_path.unlink()
    boss_path.symlink_to(loop_a)
    loop_a.symlink_to(boss_path)

    # 2. Directory masquerading as a .md file: dev.md/
    dev_path = workflows / "dev.md"
    dev_path.unlink()
    dev_path.mkdir()

    # 3. Broken dangling symlink: qa.md -> missing target
    qa_path = workflows / "qa.md"
    qa_path.unlink()
    qa_path.symlink_to(tmp_path / "does-not-exist.md")

    # 4. Oversized file (MAX_SPEC_BYTES + 1): researcher.md
    (workflows / "researcher.md").write_bytes(b"a" * (MAX_SPEC_BYTES + 1))

    # 5. Exact size boundary (== MAX_SPEC_BYTES): lab-test.md (MUST succeed)
    (workflows / "lab-test.md").write_bytes(b"b" * MAX_SPEC_BYTES)

    # 6. Invalid UTF-8 bytes inside .md file: ui-grader.md
    (workflows / "ui-grader.md").write_bytes(b"\xff\xfe\x00\x01not-utf8")

    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get("/api/info-guide/specs")
        boss_res = client.get("/api/info-guide/specs/boss")
        lab_res = client.get("/api/info-guide/specs/lab-test")

    assert res.status_code == 200
    payload = res.json()
    assert payload["count"] == 12
    by_id = {item["id"]: item for item in payload["specs"]}

    for broken_id in ("boss", "dev", "qa", "researcher", "ui-grader"):
        item = by_id[broken_id]
        assert item["available"] is False, f"Expected {broken_id} to be unavailable"
        assert item["content"] == ""
        assert item["error"]
        # Never leak real filesystem paths in error messages
        assert str(tmp_path) not in item["error"]
        assert "~/.gemini/" in item["error"]

    # Exact MAX_SPEC_BYTES boundary succeeds
    assert by_id["lab-test"]["available"] is True
    assert len(by_id["lab-test"]["content"]) == MAX_SPEC_BYTES
    assert lab_res.status_code == 200
    assert lab_res.json()["available"] is True

    # Single-spec endpoint also degrades cleanly on symlink loop
    assert boss_res.status_code == 200
    assert boss_res.json()["available"] is False


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Auth, Host-header, read-only methods & slug-validation boundaries
# ---------------------------------------------------------------------------


def test_godel_auth_host_and_readonly_method_boundaries(tmp_path: Path) -> None:
    """Auth token, Host guard, and read-only HTTP methods are enforced on /agent-specs and API."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    token = "test-qa-token-0322"
    with _make_client(tmp_path, gemini_dir, auth_token=token) as client:
        # Unauthenticated requests must be rejected with 401
        for path in ("/agent-specs", "/api/info-guide/specs", "/api/info-guide/specs/boss"):
            unauth = client.get(path)
            assert unauth.status_code == 401, f"Expected 401 on {path}"

        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/agent-specs", headers=headers).status_code == 200
        assert client.get("/api/info-guide/specs", headers=headers).status_code == 200
        assert client.get("/api/info-guide/specs/boss", headers=headers).status_code == 200

        # Invalid Host header must be rejected with 421
        bad_host = client.get("/agent-specs", headers={**headers, "Host": "evil.example.com"})
        assert bad_host.status_code == 421

        # Read-only contract: mutating methods must be rejected (405)
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            r1 = client.request(method, "/api/info-guide/specs", headers=headers)
            r2 = client.request(method, "/api/info-guide/specs/boss", headers=headers)
            assert r1.status_code == 405, f"Expected 405 for {method} /api/info-guide/specs"
            assert r2.status_code == 405, f"Expected 405 for {method} /api/info-guide/specs/boss"


@pytest.mark.parametrize(
    "bad_id",
    [
        "-leading-dash",
        "a" * 65,
        "global-rules/",
        "boss%20",
        "%2e%2e%2fGEMINI.md",
        "boss%3Fx=1",
        "global_rules",
    ],
)
def test_godel_slug_edge_cases_rejected_without_500(tmp_path: Path, bad_id: str) -> None:
    """Malformed, overlong, or encoded spec IDs return 400/404 and never 500."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    with _make_client(tmp_path, gemini_dir) as client:
        res = client.get(f"/api/info-guide/specs/{bad_id}")
    assert res.status_code in {400, 404}


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Standalone static asset wiring, CSP parity & CSS token audit
# ---------------------------------------------------------------------------


def test_godel_all_referenced_assets_serve_200_and_css_tokens_exist(tmp_path: Path) -> None:
    """Every CSS/JS asset in /agent-specs serves 200, inline script matches, and tokens exist."""
    gemini_dir = _populate_mock_gemini_dir(tmp_path)
    with _make_client(tmp_path, gemini_dir) as client:
        page_res = client.get("/agent-specs")
        assert page_res.status_code == 200
        html = page_res.text

        asset_urls = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
        assert len(asset_urls) >= 6  # 3 CSS + 3 JS
        for url in asset_urls:
            asset_res = client.get(url)
            assert asset_res.status_code == 200, f"Asset {url} returned {asset_res.status_code}"
            assert asset_res.headers.get("Cache-Control") == "no-cache"

    # Inline theme init script in agent-specs.html must stay byte-identical to index.html
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    specs_html = (STATIC_DIR / "agent-specs.html").read_text(encoding="utf-8")
    index_scripts = re.findall(r"<script>(.*?)</script>", index_html, flags=re.DOTALL)
    specs_scripts = re.findall(r"<script>(.*?)</script>", specs_html, flags=re.DOTALL)
    assert index_scripts == specs_scripts

    # Every var(--...) token used in agent-specs-page.css must be defined in tokens.css
    tokens_css = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
    page_css = (STATIC_DIR / "css" / "agent-specs-page.css").read_text(encoding="utf-8")
    defined_vars = set(re.findall(r"(--[a-z0-9-]+)\s*:", tokens_css))
    used_vars = set(re.findall(r"var\((--[a-z0-9-]+)\)", page_css))
    missing_vars = used_vars - defined_vars
    assert not missing_vars, f"Undefined CSS tokens in agent-specs-page.css: {missing_vars}"

    # Zero hover layout-shift mutations in agent-specs-page.css
    hover_blocks = re.findall(r":hover[^{]*\{([^}]*)\}", page_css, flags=re.DOTALL)
    for block in hover_blocks:
        for forbidden in ("border-width", "padding", "margin", "font-size", "display:"):
            assert forbidden not in block, f"Hover CLS risk ({forbidden}) in: {block}"


# ---------------------------------------------------------------------------
# GÖDEL Probe 4: Separate-script runtime, hashchange, Retry recovery & XSS vectors
# ---------------------------------------------------------------------------


def test_godel_js_separate_scripts_hashchange_retry_and_xss_vectors() -> None:
    """3 separate scripts support hashchange Back/Forward, Retry recovery, and block XSS."""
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
reg("agent-specs-back-link", "a");
reg("agent-specs-text-size-btn", "button");
reg("agent-specs-theme-btn", "button");
reg("agent-specs-icon-sun", "svg");
reg("agent-specs-icon-moon", "svg");
const stripEl = reg("agent-specs-strip", "div");
const errorEl = reg("agent-specs-error", "div");
errorEl.classList.add("hidden");
reg("agent-specs-reader-dot", "span");
const readerTitle = reg("agent-specs-reader-title", "h2");
reg("agent-specs-reader-source", "code");
reg("agent-specs-reader-tldr", "p");
const readerBody = reg("agent-specs-reader-body", "div");

const docEl = new MockEl("html");
docEl.setAttribute("data-theme", "dark");
const storage = new Map();
const winListeners = {};

let fetchAttempt = 0;
const xssMarkdown = [
  "# Security Probe",
  "",
  "- [DataXSS](data:text/html,<script>alert(1)</script>)",
  "- [VbsXSS](vbscript:msgbox(1))",
  "- [FileRef](file:///tmp/example-specs/boss.md)",
  "- [SafeHttps](https://example.org/docs)",
  "- <img src=x onerror=alert(1)> <svg onload=alert(1)>",
].join("\n");

const ctx = {
  location: { hash: "#  BOSS  ", pathname: "/agent-specs", search: "" },
  history: { replaceState() {} },
  localStorage: {
    getItem(k) { return storage.has(k) ? storage.get(k) : null; },
    setItem(k, v) { storage.set(k, String(v)); },
  },
  addEventListener(type, fn) {
    if (!winListeners[type]) winListeners[type] = [];
    winListeners[type].push(fn);
  },
  fetch: async () => {
    fetchAttempt += 1;
    if (fetchAttempt === 1) {
      return { ok: false, status: 503, json: async () => ({}) };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        count: 2,
        specs: [
          {
            id: "global-rules",
            label: "Global Rules",
            role_color: "global",
            tldr: "Core rules.",
            source_path: "~/.gemini/GEMINI.md",
            available: true,
            content: xssMarkdown,
            error: null,
          },
          {
            id: "boss",
            label: "Boss",
            role_color: "boss",
            tldr: "Orchestrator.",
            source_path: "~/.gemini/workflows/boss.md",
            available: fetchAttempt >= 3,
            content: fetchAttempt >= 3 ? "# Boss Live\n\nRecovered." : "",
            error:
              fetchAttempt >= 3
                ? null
                : "Specification file is unavailable (~/.gemini/workflows/boss.md).",
          },
        ],
      }),
    };
  },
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

vm.createContext(ctx);
// Evaluate as 3 separate <script defer> files, mirroring agent-specs.html
vm.runInContext(parserSrc, ctx, { filename: "markdown-parser.js" });
vm.runInContext(mdSrc, ctx, { filename: "markdown.js" });
vm.runInContext(pageSrc, ctx, { filename: "agent-specs-page.js" });

function collectNodes(node, out = []) {
  if (!node) return out;
  out.push(node);
  for (const child of (node.children || [])) collectNodes(child, out);
  return out;
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

(async () => {
  await flush();
  // Attempt 1 failed with HTTP 503 -> error banner visible + title "Unavailable"
  const afterFailHidden = errorEl.classList.contains("hidden");
  const afterFailTitle = readerTitle.textContent;
  const retryBtn1 = errorEl.children.find((c) => c.tagName === "BUTTON");

  // Click Retry -> Attempt 2 succeeds; hash "#  BOSS  " normalizes to "boss" (unavailable)
  retryBtn1.click();
  await flush();
  const afterAttempt2Title = readerTitle.textContent;
  const afterAttempt2ErrorVisible = !errorEl.classList.contains("hidden");

  // Click Retry again -> Attempt 3 returns boss available: true -> error clears
  const retryBtn2 = errorEl.children.find((c) => c.tagName === "BUTTON");
  retryBtn2.click();
  await flush();
  const afterAttempt3ErrorHidden = errorEl.classList.contains("hidden");
  const afterAttempt3Title = readerTitle.textContent;

  // Simulate browser Back/Forward hashchange to invalid hash -> falls back to global-rules
  ctx.location.hash = "#unknown-deleted-agent";
  for (const fn of (winListeners.hashchange || [])) fn({});
  const afterInvalidHashTitle = readerTitle.textContent;

  const nodes = collectNodes(readerBody);
  const dangerousTags = nodes.filter((n) => ["SCRIPT", "IMG", "SVG", "IFRAME"].includes(n.tagName));
  const anchors = nodes.filter((n) => n.tagName === "A");
  const badAnchors = anchors.filter(
    (a) => !String(a.href || "").startsWith("https://") && !String(a.href || "").startsWith("http://")
  );
  const fileChips = nodes.filter(
    (n) => n.tagName === "CODE" && String(n.className).includes("md-file-link")
  );

  process.stdout.write(JSON.stringify({
    afterFailHidden,
    afterFailTitle,
    afterAttempt2Title,
    afterAttempt2ErrorVisible,
    afterAttempt3ErrorHidden,
    afterAttempt3Title,
    afterInvalidHashTitle,
    dangerousTagCount: dangerousTags.length,
    anchorCount: anchors.length,
    badAnchorCount: badAnchors.length,
    fileChipCount: fileChips.length,
    fileChipTooltip: fileChips[0] ? fileChips[0].getAttribute("data-tooltip") : null,
  }));
})();
"""
    proc = subprocess.run(
        [str(node), "-e", script, str(js_dir)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    res = json.loads(proc.stdout)
    assert res["afterFailHidden"] is False
    assert res["afterFailTitle"] == "Unavailable"
    assert res["afterAttempt2Title"] == "Boss"
    assert res["afterAttempt2ErrorVisible"] is True
    assert res["afterAttempt3ErrorHidden"] is True
    assert res["afterAttempt3Title"] == "Boss"
    assert res["afterInvalidHashTitle"] == "Global Rules"
    assert res["dangerousTagCount"] == 0
    assert res["anchorCount"] == 1
    assert res["badAnchorCount"] == 0
    assert res["fileChipCount"] == 1
    assert res["fileChipTooltip"] == "/tmp/example-specs/boss.md"
