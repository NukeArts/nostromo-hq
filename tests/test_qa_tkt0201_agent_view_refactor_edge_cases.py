"""GÖDEL Check adversarial regression tests for TKT-0201 modular agent-view refactor."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import (
    _is_safe_manifest_entry,
    clear_static_asset_cache,
    get_bundled_css,
    get_bundled_js,
    read_assembled_index_html,
    read_bundled_js,
    render_index_html,
)
from tests._static_bundle import extract_agent_view_bundle

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"

_TOP_LEVEL_FN_RE = re.compile(r"^  function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(", re.MULTILINE)


def _find_node_binary() -> str:
    """Locate a local Node.js runtime (PATH or Playwright bundled driver)."""
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    raise AssertionError("Expected local Node.js runtime for GÖDEL Check JS probes")


def _extract_js_function(source: str, func_name: str) -> str:
    """Extract a balanced-brace JS function declaration by name."""
    marker = f"function {func_name}("
    start = source.index(marker)
    brace_start = source.index("{", start)
    depth = 0
    in_str: str | None = None
    escaped = False
    i = brace_start
    while i < len(source):
        ch = source[i]
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
        else:
            if ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return source[start : i + 1]
        i += 1
    raise AssertionError(f"Unbalanced braces for {func_name}")


def test_godel_probe1_strict_mode_standalone_js_collisions_and_html_partials_intact() -> None:
    """All 56 JS modules parse in strict mode with trailing newlines, no fn collisions, and HTML."""
    node_bin = _find_node_binary()
    all_js_files = sorted(JS_DIR.rglob("*.js"))
    assert len(all_js_files) == 62

    # 1. Trailing-newline guardrail prevents cross-module line merging in b"".join(chunks).
    missing_newline = [
        p.relative_to(JS_DIR).as_posix() for p in all_js_files if not p.read_bytes().endswith(b"\n")
    ]
    assert not missing_newline, f"JS modules missing trailing newline: {missing_newline}"

    # 2. Zero duplicate top-level function declarations across all 56 modules.
    seen_fns: dict[str, str] = {}
    collisions: list[tuple[str, str, str]] = []
    for js_path in all_js_files:
        rel = js_path.relative_to(JS_DIR).as_posix()
        for match in _TOP_LEVEL_FN_RE.finditer(js_path.read_text(encoding="utf-8")):
            fn_name = match.group(1)
            if fn_name in seen_fns:
                collisions.append((fn_name, seen_fns[fn_name], rel))
            else:
                seen_fns[fn_name] = rel
    assert not collisions, f"Duplicate top-level JS function names: {collisions}"

    # 3. Strict-mode parse check for every module (catches strict-only syntax errors).
    strict_checker = r"""
const fs = require("fs");
const files = JSON.parse(fs.readFileSync(0, "utf8"));
const failures = [];
for (const f of files) {
  const src = fs.readFileSync(f, "utf8");
  try {
    new Function('"use strict";\n' + src);
  } catch (err) {
    failures.push({ file: f, error: String(err) });
  }
}
if (failures.length > 0) {
  console.error(JSON.stringify(failures, null, 2));
  process.exit(1);
}
console.log(JSON.stringify({ checked: files.length }));
"""
    proc = subprocess.run(
        [node_bin, "-e", strict_checker],
        input=json.dumps([str(p) for p in all_js_files]),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Strict-mode JS parse failed:\n{proc.stderr}"
    assert json.loads(proc.stdout)["checked"] == 62

    # 4. Out-of-scope invariant: HTML partial expansion in read_assembled_index_html remains intact.
    assembled_html = read_assembled_index_html(STATIC_DIR)
    assert "<!-- @include" not in assembled_html
    assert 'id="panel-tab-dev"' in assembled_html
    assert 'id="boss-agent-core"' in assembled_html


def test_godel_probe2_nested_symlink_loops_dangling_links_css_isolation_and_atomic_inode_cache_bust(
    tmp_path: Path,
) -> None:
    """Symlink loops, dangling links, deep escapes, CSS nesting, and inode-only edits stay safe."""
    clear_static_asset_cache()

    # 1. Manifest entry sanitizer boundary matrix.
    for bad in (
        "",
        ".",
        "..",
        "./agent-view.js",
        "agent-view//scaffold.js",
        "agent-view/./scaffold.js",
        "agent-view/../agent-view.js",
        "agent-view/scaffold.js/",
        "agent-view\\scaffold.js",
        "agent-view\x00/scaffold.js",
        "/etc/passwd",
    ):
        assert not _is_safe_manifest_entry(bad, allow_nested=True), f"Should reject {bad!r}"
        assert not _is_safe_manifest_entry(bad, allow_nested=False), f"Should reject {bad!r}"
    assert _is_safe_manifest_entry("agent-view/scaffold.js", allow_nested=True)
    assert not _is_safe_manifest_entry("agent-view/scaffold.js", allow_nested=False)

    # 2. Symlink loops, dangling links, and 2-level nested directory symlink escapes.
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "leak.js").write_text("const LEAK = true;\n", encoding="utf-8")

    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    nested = js_dir / "agent-view"
    deep = nested / "deep"
    deep.mkdir(parents=True)

    scaffold_file = nested / "scaffold.js"
    artifacts_file = nested / "artifacts.js"
    scaffold_file.write_text("/*scaffold-v1*/\n", encoding="utf-8")
    artifacts_file.write_text("/*art-AAAA*/\n", encoding="utf-8")

    # Symlink loop to self & parent + dangling file/dir + 2-level escape dir
    os.symlink(nested, nested / "self-loop")
    os.symlink(js_dir, deep / "parent-loop")
    os.symlink(tmp_path / "does-not-exist.js", nested / "dangling.js")
    os.symlink(tmp_path / "does-not-exist-dir", nested / "dangling-dir")
    os.symlink(outside_dir, deep / "escape")

    res1 = get_bundled_js(static_dir)
    assert res1 is not None
    assert b"/*scaffold-v1*/\n" in res1[0]
    assert b"/*art-AAAA*/\n" in res1[0]
    assert b"LEAK" not in res1[0]

    # 3. Atomic rename replacing nested file with same size & mtime (only inode changes).
    orig_stat = artifacts_file.stat()
    replacement = nested / "artifacts.js.tmp"
    replacement.write_text("/*art-BBBB*/\n", encoding="utf-8")
    assert replacement.stat().st_size == orig_stat.st_size
    os.utime(replacement, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    os.replace(replacement, artifacts_file)
    assert artifacts_file.stat().st_ino != orig_stat.st_ino

    res2 = get_bundled_js(static_dir)
    assert res2 is not None
    assert b"/*art-BBBB*/\n" in res2[0]
    assert b"/*art-AAAA*/\n" not in res2[0]
    assert res2[1] != res1[1]

    # 4. Adding a brand-new nested JS file after cache warm busts cache immediately.
    (nested / "extra.js").write_text("/*extra-new*/\n", encoding="utf-8")
    res3 = get_bundled_js(static_dir)
    assert res3 is not None
    assert b"/*extra-new*/\n" in res3[0]
    assert res3[1] != res2[1]

    # 5. CSS allow_nested=False ignores nested CSS files completely.
    css_dir = static_dir / "css"
    (css_dir / "nested").mkdir(parents=True)
    (css_dir / "tokens-and-header.css").write_text("body { color: #fff; }\n", encoding="utf-8")
    (css_dir / "nested" / "evil.css").write_text("body { display: none; }\n", encoding="utf-8")
    css_res = get_bundled_css(static_dir)
    assert css_res is not None
    assert b"color: #fff" in css_res[0]
    assert b"display: none" not in css_res[0]

    # 6. js/ directory containing ONLY symlinks safely falls back to app.js.
    sym_only = tmp_path / "sym_only"
    (sym_only / "js").mkdir(parents=True)
    os.symlink(outside_dir / "leak.js", sym_only / "js" / "agent-view.js")
    (sym_only / "app.js").write_text("// safe fallback\n", encoding="utf-8")
    fb = get_bundled_js(sym_only)
    assert fb is not None
    assert fb[0] == b"// safe fallback\n"
    assert b"LEAK" not in fb[0]


def test_godel_probe3_modular_agent_view_dom_identity_scroll_and_frozen_workloads_invariants() -> (
    None
):
    """Modular agent-view keeps DOM identity, scroll, Raw state, and frozen workloads intact."""
    node_bin = _find_node_binary()
    js = read_bundled_js(STATIC_DIR)
    bundle = "\n\n".join(
        [
            _extract_js_function(js, "buildArtifactPreviewFingerprint"),
            extract_agent_view_bundle(js, _extract_js_function),
        ]
    )

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class FakeClassList {
  constructor(node) {
    this.node = node;
    this.set = new Set();
  }
  _syncFrom(str) {
    this.set = new Set(String(str || "").split(/\s+/).filter(Boolean));
  }
  _syncTo() {
    this.node._className = Array.from(this.set).join(" ");
  }
  add(...names) { names.forEach((n) => n && this.set.add(n)); this._syncTo(); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); this._syncTo(); }
  contains(name) { return this.set.has(name); }
  toggle(name, force) {
    const next = force === undefined ? !this.set.has(name) : Boolean(force);
    if (next) this.set.add(name); else this.set.delete(name);
    this._syncTo();
    return next;
  }
}

class FakeNode {
  constructor(tag, className = "", text = "") {
    this.tagName = String(tag).toUpperCase();
    this.nodeType = this.tagName === "#FRAGMENT" ? 11 : this.tagName === "#TEXT" ? 3 : 1;
    this.children = [];
    this.parentNode = null;
    this.attrs = Object.create(null);
    this.listeners = Object.create(null);
    this._className = "";
    this.classList = new FakeClassList(this);
    if (className) this.className = className;
    this.textContent = text;
    this.hidden = false;
    this.open = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.scrollTop = 0;
    this.scrollLeft = 0;
  }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); this.classList._syncFrom(this._className); }
  get childNodes() { return this.children; }
  get firstChild() { return this.children[0] || null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  click() {
    (this.listeners.click || []).forEach((fn) => fn({ target: this, preventDefault() {} }));
  }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const kid of child.children.slice()) this.appendChild(kid);
      child.children = [];
      return child;
    }
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  insertBefore(newNode, refNode) {
    if (newNode.nodeType === 11) {
      for (const kid of newNode.children.slice()) this.insertBefore(kid, refNode);
      newNode.children = [];
      return newNode;
    }
    if (newNode.parentNode) newNode.parentNode.removeChild(newNode);
    const idx = refNode ? this.children.indexOf(refNode) : -1;
    newNode.parentNode = this;
    if (idx >= 0) this.children.splice(idx, 0, newNode);
    else this.children.push(newNode);
    return newNode;
  }
  replaceChildren(...nodes) {
    for (const c of this.children) c.parentNode = null;
    this.children = [];
    for (const n of nodes) this.appendChild(n);
  }
  replaceWith(nextNode) {
    const p = this.parentNode;
    if (!p) return;
    const idx = p.children.indexOf(this);
    if (idx < 0) return;
    if (nextNode.parentNode) nextNode.parentNode.removeChild(nextNode);
    this.parentNode = null;
    nextNode.parentNode = p;
    p.children[idx] = nextNode;
  }
  _matches(sel) {
    if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
    return this.tagName === sel.toUpperCase();
  }
  querySelector(sel) {
    for (const c of this.children) {
      if (c._matches(sel)) return c;
      const deep = c.querySelector(sel);
      if (deep) return deep;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    for (const c of this.children) {
      if (c._matches(sel)) out.push(c);
      out.push(...c.querySelectorAll(sel));
    }
    return out;
  }
}

const container = new FakeNode("div", "agent-container");
const tabPanel = new FakeNode("div", "tab-panel");
const tabBadge = new FakeNode("span", "badge");

const state = {
  activeTab: "dev",
  latestAgentByRole: Object.create(null),
  workloadLatestAgentPayloads: Object.create(null),
  workloadScrollTop: Object.create(null),
  workloadFrozen: Object.create(null),
  agentActiveView: Object.create(null),
  selectedArtifactProject: Object.create(null),
  artifactPreviewMode: Object.create(null),
  artifactScreenshotsExpanded: Object.create(null),
  agentRunsExpanded: Object.create(null),
  textSize: "standard",
};

const ctx = {
  document: {
    createDocumentFragment: () => new FakeNode("#FRAGMENT"),
    createTextNode: (t) => new FakeNode("#TEXT", "", t),
  },
  state,
  els: {
    agentContainers: { dev: container },
    tabPanels: { dev: tabPanel },
    tabStatusBadges: { dev: tabBadge },
  },
  DEFAULT_AGENT_RUNS_LIMIT: 5,
  NOTE_CLAMP_1_LINES: 1,
  NOTE_CLAMP_1_CHARS: 140,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 220,
  el: (tag, cls, text) => new FakeNode(tag, cls || "", text || ""),
  clearNode: (n) => n.replaceChildren(),
  replaceNodeChildren: (n, ...kids) => n.replaceChildren(...kids),
  setCustomTooltip: () => {},
  formatTimestamp: (ts) => String(ts || ""),
  formatPercent: (v) => `${v}%`,
  formatBytes: (b) => `${b} B`,
  runStatusBadgeVariant: () => "ok",
  agentStatusBadgeMeta: () => ({ label: "Idle", variant: "neutral", isLive: false, title: "" }),
  formatAgentLiveContext: () => "",
  getAgentActiveView: (role) => state.agentActiveView[role] || "report",
  getAgentReportLabel: (a) => a.artifact_filename || "Report",
  getArtifactPreviewMode: (role) => state.artifactPreviewMode[role] || "rendered",
  isWorkloadScopeVisible: () => true,
  createClampableNote: ({ text, fallback }) =>
    new FakeNode("p", "note-text", text || fallback || ""),
  buildRunNoteKey: (p, r, i) => `${p}:${r.ts}:${i}`,
  buildRunSignature: (r) => `${r.ts}|${r.project}|${r.status}`,
  nextDuplicateIndex: (m, k) => { const n = m.get(k) || 0; m.set(k, n + 1); return n; },
  createWorkloadProcessItem: (d) => new FakeNode("div", "wl-item", d.cmd || "proc"),
  createWorkloadContainerItem: (d) => new FakeNode("div", "wl-item", d.name || "ctr"),
  createArtifactPreviewElement: (artifact, mode) => {
    const node = new FakeNode("div", "artifact-preview", `${mode}:${artifact.preview || ""}`);
    node.setAttribute("data-artifact-project", artifact.project || "");
    node.setAttribute("data-preview-mode", mode);
    return node;
  },
  openBoardScreenshotLightbox: () => {},
  syncAgentElapsedTicker: () => {},
  syncWorkloadAgeTicker: () => {},
  toggleHqTextSize: () => {},
  toggleWorkloadFreeze: (role) => { state.workloadFrozen[role] = !state.workloadFrozen[role]; },
  clearRecentWorkloads: () => {},
};

const bundleCode = fs.readFileSync(0, "utf8");
vm.createContext(ctx);
vm.runInContext(bundleCode, ctx);

const findModeBtn = (mode) =>
  container.querySelectorAll(".artifact-mode-btn").find(
    (b) => b.getAttribute("data-preview-mode") === mode
  );

const makeAgent = (overrides = {}) => ({
  role: "dev",
  label: "Dev",
  description: "Implementation",
  artifact_filename: "DEV_HANDOFF.md",
  is_running: false,
  total_runs: 2,
  ok_count: 1,
  pass_count: 1,
  fail_count: 0,
  other_count: 0,
  success_rate_percent: 100,
  latest_status: "pass",
  runs: [
    { ts: "2026-12-14T10:00:00Z", project: "proj-a", status: "pass", notes: "Run 1" },
    { ts: "2026-12-14T09:00:00Z", project: "proj-b", status: "ok", notes: "Run 2" },
  ],
  active_processes: [{ cmd: "pytest-run-1" }],
  active_containers: [],
  active_crews: [],
  artifacts: [
    {
      project: "proj-a",
      relative_path: ".agent-board/DEV_HANDOFF.md",
      updated_at: "2026-12-14T10:00:00Z",
      line_count: 42,
      size_bytes: 1200,
      truncated: false,
      preview: "# Handoff A v1",
      related_files: [],
    },
    {
      project: "proj-b",
      relative_path: ".agent-board/DEV_HANDOFF.md",
      updated_at: "2026-12-14T09:50:00Z",
      line_count: 30,
      size_bytes: 900,
      truncated: false,
      preview: "# Handoff B v1",
      related_files: [],
    },
  ],
  ...overrides,
});

// 1. Initial render + scroll + identical poll => strict DOM identity & scroll & header identity
ctx.renderAgentView(makeAgent());
const preview1 = container.querySelector(".artifact-preview");
const rawBtn1 = findModeBtn("raw");
assert.ok(preview1 && rawBtn1);
preview1.scrollTop = 275;
preview1.scrollLeft = 18;

ctx.renderAgentView(makeAgent());
const preview2 = container.querySelector(".artifact-preview");
const rawBtn2 = findModeBtn("raw");
assert.strictEqual(preview2, preview1, "Identical poll must reuse preview node in-place");
assert.strictEqual(preview2.scrollTop, 275);
assert.strictEqual(preview2.scrollLeft, 18);
assert.strictEqual(rawBtn2, rawBtn1, "Identical poll must not rebuild header controls");

// 2. Chrome-only change (related_files) with unchanged preview => preview node STILL reused
const chromeChanged = makeAgent();
chromeChanged.artifacts[0].related_files = ["screenshots/snap1.png"];
ctx.renderAgentView(chromeChanged);
const preview3 = container.querySelector(".artifact-preview");
assert.strictEqual(preview3, preview1, "Chrome-only update keeps preview mounted in-place");
assert.strictEqual(preview3.scrollTop, 275);
assert.ok(container.querySelector(".artifact-screenshots-disclosure"));

// 3. Content update on same project & mode => node rebuilt AND scroll restored
const contentChanged = makeAgent();
contentChanged.artifacts[0].preview = "# Handoff A v2 updated";
ctx.renderAgentView(contentChanged);
const preview4 = container.querySelector(".artifact-preview");
assert.notStrictEqual(preview4, preview1, "Changed fingerprint must rebuild preview node");
assert.strictEqual(preview4.scrollTop, 275, "ScrollTop restored across content refresh");
assert.strictEqual(preview4.scrollLeft, 18, "ScrollLeft restored across content refresh");

// 4. Raw toggle -> live poll reuses raw node -> transient error -> recovery keeps Raw
rawBtn2.click();
const rawPreview1 = container.querySelector(".artifact-preview");
assert.strictEqual(rawPreview1.getAttribute("data-preview-mode"), "raw");
rawPreview1.scrollTop = 190;

ctx.renderAgentView(contentChanged);
const rawPreview2 = container.querySelector(".artifact-preview");
assert.strictEqual(rawPreview2, rawPreview1, "Live poll reuses raw preview in-place");
assert.strictEqual(rawPreview2.scrollTop, 190);

const errored = makeAgent();
errored.artifacts[0].error = "Permission denied";
ctx.renderAgentView(errored);
assert.strictEqual(container.querySelector(".artifact-mode-btn"), null);

ctx.renderAgentView(contentChanged);
const recoveredPreview = container.querySelector(".artifact-preview");
assert.strictEqual(recoveredPreview.getAttribute("data-preview-mode"), "raw");
assert.strictEqual(findModeBtn("raw").getAttribute("aria-pressed"), "true");

// 5. Same-project click preserves scroll; different-project click resets scroll to 0
recoveredPreview.scrollTop = 210;
const projButtons = container.querySelectorAll(".artifact-project-btn");
projButtons[0].click(); // proj-a (already active)
assert.strictEqual(container.querySelector(".artifact-preview").scrollTop, 210);
projButtons[1].click(); // proj-b (switch)
const switchedPreview = container.querySelector(".artifact-preview");
assert.strictEqual(switchedPreview.getAttribute("data-artifact-project"), "proj-b");
assert.strictEqual(switchedPreview.scrollTop, 0);
assert.strictEqual(switchedPreview.scrollLeft, 0);

// 6. History view + frozen workloads DOM identity + table scroll preservation
const historyBtn = container.querySelectorAll(".agent-view-switch-btn").find(
  (b) => b.getAttribute("data-agent-view") === "history"
);
historyBtn.click();
assert.strictEqual(container._agentScaffold.latestBox.hidden, true);

const tableScroll1 = container.querySelector(".table-scroll");
const wlList = container.querySelector(".agent-workloads-list");
const frozenChildBefore = wlList.children[0];
assert.ok(tableScroll1 && wlList && frozenChildBefore);
tableScroll1.scrollTop = 220;
tableScroll1.scrollLeft = 30;
wlList.scrollTop = 140;

state.workloadFrozen.dev = true;
const newWorkloadsPayload = makeAgent({ active_processes: [{ cmd: "pytest-run-NEW" }] });
ctx.renderAgentView(newWorkloadsPayload);

const tableScroll2 = container.querySelector(".table-scroll");
assert.strictEqual(wlList.children[0], frozenChildBefore, "Frozen workloads keep DOM identity");
assert.strictEqual(wlList.scrollTop, 140, "Frozen workloads scrollTop stays untouched");
assert.strictEqual(tableScroll2.scrollTop, 220, "Table scrollTop restored across poll");
assert.strictEqual(tableScroll2.scrollLeft, 30, "Table scrollLeft restored across poll");

console.log(JSON.stringify({ ok: true }));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=bundle,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 3 Node VM failed:\n{proc.stderr}\n{proc.stdout}"
    assert json.loads(proc.stdout)["ok"] is True


def test_godel_probe4_direct_helper_contracts_and_nested_index_html_hash_bust(
    tmp_path: Path,
) -> None:
    """Extracted helpers honor default contracts; nested edits bust index.html ?v= hash."""
    node_bin = _find_node_binary()
    js = read_bundled_js(STATIC_DIR)
    bundle = extract_agent_view_bundle(js, _extract_js_function)

    # 1. Direct calls to the 3 extracted helper functions with minimal optional arguments.
    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class MinNode {
  constructor(tag, cls = "", text = "") {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attrs = Object.create(null);
    this.className = cls;
    this.textContent = text;
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.scrollTop = 0;
    this.scrollLeft = 0;
    this.classList = {
      add() {},
      remove() {},
      contains: (c) => String(this.className || "").split(/\s+/).includes(c),
      toggle() {},
    };
  }
  get childNodes() { return this.children; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] || null; }
  addEventListener() {}
  appendChild(c) { if (c) this.children.push(c); return c; }
  replaceChildren(...kids) { this.children = kids.filter(Boolean); }
  querySelector() { return null; }
}

const container = new MinNode("div");
const ctx = {
  document: { createTextNode: (t) => new MinNode("#TEXT", "", t) },
  state: {
    selectedArtifactProject: Object.create(null),
    artifactPreviewMode: Object.create(null),
    artifactScreenshotsExpanded: Object.create(null),
    agentRunsExpanded: Object.create(null),
    workloadFrozen: Object.create(null),
    workloadScrollTop: Object.create(null),
  },
  DEFAULT_AGENT_RUNS_LIMIT: 5,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 200,
  el: (t, c, x) => new MinNode(t, c, x),
  clearNode: (n) => { n.children = []; },
  replaceNodeChildren: (n, ...k) => n.replaceChildren(...k),
  getArtifactPreviewMode: () => "rendered",
  formatTimestamp: (v) => String(v || ""),
  formatBytes: (v) => `${v}B`,
  runStatusBadgeVariant: () => "neutral",
  createClampableNote: () => new MinNode("p"),
  buildRunNoteKey: () => "k",
  buildRunSignature: () => "s",
  nextDuplicateIndex: () => 0,
};

vm.createContext(ctx);
vm.runInContext(fs.readFileSync(0, "utf8"), ctx);

const agent = { role: "qa", label: "QA", artifact_filename: "QA_REPORT.md", artifacts: [] };
const refs = ctx.ensureAgentViewScaffold(container, agent, undefined);
assert.ok(refs.scaffold && refs.artifactHeader && refs.artifactBody && refs.historySub);

const artRes = ctx.renderAgentArtifactsPanel({
  agent,
  hasLiveScaffold: false,
  resetPreviewScroll: false,
  scaffold: refs.scaffold,
  artifactHeader: refs.artifactHeader,
  artifactBody: refs.artifactBody,
});
assert.strictEqual(artRes.activeArtifact, null);
assert.strictEqual(artRes.previewWasReusedInPlace, false);

ctx.renderAgentActivityAndHistory({
  ...refs,
  ...artRes,
  container,
  agent,
  hasLiveScaffold: false,
  summaryPanel: new MinNode("section"),
  historyRuns: [],
  runCount: 0,
  activeWorkloads: [],
  activeCount: 0,
  activeCrews: [],
  resetPreviewScroll: false,
});
assert.strictEqual(container.children.length, 4, "Initial root mount appends 4 panels");
console.log(JSON.stringify({ ok: true }));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=bundle,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 4 Node VM failed:\n{proc.stderr}\n{proc.stdout}"
    assert json.loads(proc.stdout)["ok"] is True

    # 2. Modifying a nested file under static/js/agent-view/ updates render_index_html ?v= hash.
    clear_static_asset_cache()
    static_copy = tmp_path / "static_copy"
    (static_copy / "js" / "agent-view").mkdir(parents=True)
    (static_copy / "partials").mkdir(parents=True)
    (static_copy / "partials" / "body.html").write_text("<main>ok</main>\n", encoding="utf-8")
    (static_copy / "index.html").write_text(
        '<!-- @include partials/body.html --><script src="/static/app.js"></script>\n',
        encoding="utf-8",
    )
    history_js = static_copy / "js" / "agent-view" / "history.js"
    history_js.write_text(
        "function renderAgentActivityAndHistory() { return 1; }\n", encoding="utf-8"
    )

    html1 = render_index_html(static_copy)
    bundled1 = get_bundled_js(static_copy)
    assert bundled1 is not None
    assert f"/static/app.js?v={bundled1[1]}" in html1
    assert "<main>ok</main>" in html1

    history_js.write_text(
        "function renderAgentActivityAndHistory() { return 2; /* updated */ }\n",
        encoding="utf-8",
    )
    st = history_js.stat()
    os.utime(history_js, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))

    html2 = render_index_html(static_copy)
    bundled2 = get_bundled_js(static_copy)
    assert bundled2 is not None
    assert bundled2[1] != bundled1[1]
    assert f"/static/app.js?v={bundled2[1]}" in html2
    assert f"/static/app.js?v={bundled1[1]}" not in html2
