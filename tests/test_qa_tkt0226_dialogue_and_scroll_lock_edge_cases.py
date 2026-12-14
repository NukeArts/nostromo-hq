"""QA GÖDEL edge-case tests for TKT-0226 (Boss dialogue builder & modal scroll lock)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from nostromo_hq.static_assets import read_assembled_index_html, read_bundled_js

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"


def _find_node_binary() -> str | None:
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
    return None


def _extract_js_function(source: str, fn_name: str) -> str:
    """Extract a balanced-brace JS function declaration from source text."""
    marker = f"function {fn_name}("
    start = source.index(marker)
    paren_start = source.index("(", start)
    paren_depth = 0
    paren_end = -1
    for idx in range(paren_start, len(source)):
        ch = source[idx]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth == 0:
                paren_end = idx
                break
    assert paren_end != -1, f"Unbalanced parameter list for {fn_name}"
    brace_start = source.index("{", paren_end)
    depth = 0
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {fn_name}")


def test_godel_probe1_build_boss_dialogue_entry_node_runtime_edge_cases() -> None:
    """Runtime VM audit of buildBossDialogueEntryNode across falsy IDs, roles, kinds, and opts."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected Node.js for GÖDEL VM verification"

    triage_src = (JS_DIR / "boss-dialogue-triage.js").read_text(encoding="utf-8")
    builder_fn = _extract_js_function(triage_src, "buildBossDialogueEntryNode")

    script = r"""
const vm = require("vm");
const assert = require("assert");

const builderSrc = process.argv[1];
const clampCalls = [];
const statusFormatCalls = [];

function makeNode(tag, className, text) {
  return {
    tag,
    className: className || "",
    text: text === undefined ? "" : String(text),
    attrs: {},
    children: [],
    setAttribute(k, v) {
      this.attrs[k] = String(v);
    },
    appendChild(child) {
      this.children.push(child);
      return child;
    },
  };
}

const sandbox = {
  MSG_CLAMP_4_LINES: 4,
  MSG_CLAMP_4_CHARS: 320,
  el(tag, className, text) {
    return makeNode(tag, className, text);
  },
  formatActorRoleLabel(role) {
    return role ? `Role:${role}` : "Role:unknown";
  },
  formatTimelineKindLabel(kind) {
    return kind ? `Kind:${kind}` : "";
  },
  formatTimestamp(ts) {
    return ts ? `TS:${ts}` : "TS:none";
  },
  formatStatusChangeContent(content) {
    statusFormatCalls.push(content);
    return `FORMATTED_STATUS(${content})`;
  },
  createClampableMarkdown(opts) {
    clampCalls.push(opts);
    return makeNode("div", opts.bodyClass, opts.text);
  },
};

vm.createContext(sandbox);
vm.runInContext(`${builderSrc}\nthis.__build = buildBossDialogueEntryNode;`, sandbox);
const build = sandbox.__build;

// 1. Falsy numeric entry.id === 0 must NOT fall back to origIdx (nullish coalescing boundary)
const liZero = build(
  { id: 42, project: "nostromo-hq" },
  { id: 0, role: "boss", kind: "comment", created_at: "2026-01-01T00:00:00Z", content: "hi" },
  99,
  { clamp: true, noteIdPrefix: "boss-msg" }
);
assert.strictEqual(liZero.className, "boss-dialogue-msg is-boss");
assert.strictEqual(liZero.attrs["data-context-entry-key"], "ticket-msg|42|0|2026-01-01T00:00:00Z");
assert.strictEqual(clampCalls[0].allowClamp, true);
assert.strictEqual(clampCalls[0].noteIdPrefix, "boss-msg");
assert.strictEqual(clampCalls[0].project, "nostromo-hq");

// 2. Null entry.id falls back to origIdx; mixed-case/padded status_change routes to formatter
const liStatus = build(
  { id: 7 },
  {
    id: null,
    role: "user",
    kind: "  STATUS_CHANGE  ",
    content: "open -> done",
    artifact_path: "SPEC.md",
  },
  5,
  { clamp: false, noteIdPrefix: "boss-modal-msg" }
);
assert.strictEqual(liStatus.className, "boss-dialogue-msg is-user");
assert.strictEqual(liStatus.attrs["data-context-entry-key"], "ticket-msg|7|5|");
assert.deepStrictEqual(statusFormatCalls, ["open -> done"]);
assert.strictEqual(clampCalls[1].text, "FORMATTED_STATUS(open -> done)");
assert.strictEqual(clampCalls[1].allowClamp, false);
assert.strictEqual(clampCalls[1].noteIdPrefix, "boss-modal-msg");
assert.strictEqual(clampCalls[1].project, "");
const leftMetaChildren = liStatus.children[0].children[0].children;
assert.strictEqual(leftMetaChildren[0].className, "badge badge-ok");
assert.strictEqual(leftMetaChildren[1].text, "Kind:  STATUS_CHANGE   · SPEC.md");

// 3. Unknown/null role and omitted options object produce clean className & default opts
const liUnknown = build(
  { id: 9, project: undefined },
  { role: null, kind: "", artifact_path: "", content: "note" },
  3
);
assert.strictEqual(liUnknown.className, "boss-dialogue-msg");
assert.strictEqual(liUnknown.attrs["data-context-entry-key"], "ticket-msg|9|3|");
const unknownMeta = liUnknown.children[0].children[0].children;
assert.strictEqual(unknownMeta.length, 1, "Empty kind & artifact_path must omit detail meta span");
assert.strictEqual(unknownMeta[0].className, "badge badge-neutral");
assert.strictEqual(clampCalls[2].allowClamp, true);
assert.strictEqual(clampCalls[2].noteIdPrefix, "boss-msg");

console.log("GODEL_PROBE1_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script, builder_fn],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 1 failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "GODEL_PROBE1_OK" in proc.stdout


def test_godel_probe2_modal_scroll_lock_hidden_attr_all_flags_and_hostile_dom() -> None:
    """Probe native hidden attr, remaining flags, null state, and partial DOM."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected Node.js for GÖDEL VM verification"

    lock_js_path = JS_DIR / "modal-scroll-lock.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const src = fs.readFileSync(process.argv[1], "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    contains(c) { return set.has(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) { set.add(c); return true; }
      set.delete(c); return false;
    },
  };
}

// Scenario A: native `hidden` boolean attribute, remaining state/UI flags, and null nested objects
{
  const nativeHiddenBackdrop = {
    classList: makeClassList(["project-modal-backdrop"]),
    hidden: true,
  };
  const malformedNode = null;
  const body = { classList: makeClassList() };
  const documentElement = { classList: makeClassList() };
  const observerOpts = [];
  const callbacks = [];

  class FakeObserver {
    constructor(cb) { callbacks.push(cb); }
    observe(target, opts) { observerOpts.push({ target, opts }); }
  }

  const sandbox = {
    document: {
      body,
      documentElement,
      querySelectorAll() { return [malformedNode, nativeHiddenBackdrop]; },
    },
    MutationObserver: FakeObserver,
    state: {
      projectModalOpen: false,
      bossDialogueModalOpen: false,
      metricsReportModalOpen: false,
      archivedProjectsModalOpen: false,
      dependenciesModalOpen: false,
      usageQuotasModalOpen: false,
      designStudio: null,
      boardLightbox: null,
      uberAgent: { lightboxOpen: false },
    },
  };

  vm.createContext(sandbox);
  vm.runInContext(
    `(function () {
${src}
const secAuditUi = { modalOpen: false };
const refAuditUi = { modalOpen: false };
const depsUi = { open: false };
const usageQuotasUi = { open: false };
this.__api = {
  syncModalBodyScrollLock,
  syncModalBodyLock,
  secAuditUi,
  refAuditUi,
  depsUi,
  usageQuotasUi,
};
}).call(this);`,
    sandbox
  );

  const api = sandbox.__api;
  const assertLocked = (expected, label) => {
    assert.strictEqual(
      body.classList.contains("is-modal-open"),
      expected,
      `${label}: body.is-modal-open`
    );
    assert.strictEqual(
      body.classList.contains("has-open-modal"),
      expected,
      `${label}: body.has-open-modal`
    );
    assert.strictEqual(
      documentElement.classList.contains("is-modal-open"),
      expected,
      `${label}: html.is-modal-open`
    );
  };

  // Native hidden=true without .hidden class must stay unlocked; observer watches class + hidden
  assertLocked(false, "native hidden=true initial");
  assert.ok(
    observerOpts.some(
      (o) =>
        o.opts &&
        Array.isArray(o.opts.attributeFilter) &&
        o.opts.attributeFilter.includes("hidden")
    ),
    "MutationObserver must observe native hidden attribute"
  );

  // Flipping native hidden=false locks immediately via observer
  nativeHiddenBackdrop.hidden = false;
  callbacks[0]();
  assertLocked(true, "native hidden=false");
  nativeHiddenBackdrop.hidden = true;
  callbacks[0]();
  assertLocked(false, "native hidden=true again");

  // Every remaining flag untested by Dev
  const toggles = [
    [
      "uberAgent.lightboxOpen",
      () => { sandbox.state.uberAgent.lightboxOpen = true; },
      () => { sandbox.state.uberAgent.lightboxOpen = false; },
    ],
    [
      "secAuditUi.modalOpen",
      () => { api.secAuditUi.modalOpen = true; },
      () => { api.secAuditUi.modalOpen = false; },
    ],
    [
      "refAuditUi.modalOpen",
      () => { api.refAuditUi.modalOpen = true; },
      () => { api.refAuditUi.modalOpen = false; },
    ],
    [
      "depsUi.open",
      () => { api.depsUi.open = true; },
      () => { api.depsUi.open = false; },
    ],
    [
      "dependenciesModalOpen",
      () => { sandbox.state.dependenciesModalOpen = true; },
      () => { sandbox.state.dependenciesModalOpen = false; },
    ],
    [
      "usageQuotasUi.open",
      () => { api.usageQuotasUi.open = true; },
      () => { api.usageQuotasUi.open = false; },
    ],
    [
      "usageQuotasModalOpen",
      () => { sandbox.state.usageQuotasModalOpen = true; },
      () => { sandbox.state.usageQuotasModalOpen = false; },
    ],
  ];
  for (const [label, on, off] of toggles) {
    on();
    api.syncModalBodyScrollLock();
    assertLocked(true, `${label} on`);
    // Idempotency: repeated sync while open keeps both classes locked
    api.syncModalBodyLock();
    assertLocked(true, `${label} idempotent`);
    off();
    api.syncModalBodyScrollLock();
    assertLocked(false, `${label} off`);
  }

  // Null state must not throw
  sandbox.state = null;
  api.syncModalBodyScrollLock();
  assertLocked(false, "null state");
}

// Scenario B: hostile/partial DOM (no documentElement, no MutationObserver, no querySelectorAll)
{
  const body = { classList: makeClassList() };
  const sandbox = {
    document: { body, documentElement: null },
    state: { projectModalOpen: true },
  };
  vm.createContext(sandbox);
  vm.runInContext(
    `(function () {
${src}
this.__sync = syncModalBodyScrollLock;
}).call(this);`,
    sandbox
  );
  // initModalScrollLock returns early without querySelectorAll; explicit sync uses state
  sandbox.__sync();
  assert.strictEqual(body.classList.contains("is-modal-open"), true);
  assert.strictEqual(body.classList.contains("has-open-modal"), true);
  sandbox.state.projectModalOpen = false;
  sandbox.__sync();
  assert.strictEqual(body.classList.contains("is-modal-open"), false);
  assert.strictEqual(body.classList.contains("has-open-modal"), false);
}

console.log("GODEL_PROBE2_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(lock_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Probe 2 failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "GODEL_PROBE2_OK" in proc.stdout


class _ElementIdClassParser(HTMLParser):
    """Collect id -> set of CSS classes for every element with an id attribute."""

    def __init__(self) -> None:
        super().__init__()
        self.id_to_classes: dict[str, set[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        elem_id = attr_map.get("id")
        if elem_id:
            classes = set((attr_map.get("class") or "").split())
            self.id_to_classes[elem_id] = classes


def test_godel_probe3_assembled_html_backdrop_coverage_and_bundle_uniqueness() -> None:
    """Cross-layer check: every real HTML modal backdrop is covered & bundle has zero duplicates."""
    html = read_assembled_index_html(STATIC_DIR)
    parser = _ElementIdClassParser()
    parser.feed(html)

    lock_src = (JS_DIR / "modal-scroll-lock.js").read_text(encoding="utf-8")
    selector_classes = set(re.findall(r"\.([a-z0-9-]+)", lock_src))
    expected_selector_classes = {
        "project-modal-backdrop",
        "boss-dialogue-modal-backdrop",
        "ds-backdrop",
        "board-lightbox",
        "uber-lightbox",
    }
    assert expected_selector_classes.issubset(selector_classes)

    all_modal_backdrop_ids = (
        "project-overview-backdrop",
        "archived-projects-backdrop",
        "metrics-report-backdrop",
        "sec-audit-backdrop",
        "ref-audit-backdrop",
        "dependencies-backdrop",
        "usage-quotas-backdrop",
        "boss-dialogue-modal-backdrop",
        "design-studio-backdrop",
        "uber-agent-lightbox",
        "board-screenshot-lightbox",
    )
    for elem_id in all_modal_backdrop_ids:
        assert elem_id in parser.id_to_classes, f"Missing modal backdrop #{elem_id} in index.html"
        classes = parser.id_to_classes[elem_id]
        assert "hidden" in classes, f"Modal backdrop #{elem_id} must start hidden"
        assert classes & expected_selector_classes, (
            f"Modal backdrop #{elem_id} (classes={sorted(classes)}) is NOT matched by "
            f"modal-scroll-lock.js selector {sorted(expected_selector_classes)}"
        )

    # Assembled app.js bundle must have exactly one definition of each unified symbol
    bundle_js = read_bundled_js(STATIC_DIR)
    for fn_name in (
        "syncModalBodyScrollLock",
        "syncModalBodyLock",
        "initModalScrollLock",
        "buildBossDialogueEntryNode",
    ):
        matches = re.findall(rf"\bfunction\s+{fn_name}\s*\(", bundle_js)
        assert len(matches) == 1, (
            f"Expected exactly 1 definition of {fn_name}, found {len(matches)}"
        )

    # Zero residual manual classList mutations of modal lock classes outside modal-scroll-lock.js
    mutation_pattern = re.compile(
        r'classList\.(?:add|remove|toggle)\(\s*["\'](?:is-modal-open|has-open-modal)["\']'
    )
    for js_file in sorted(JS_DIR.rglob("*.js")):
        if js_file.name == "modal-scroll-lock.js":
            continue
        content = js_file.read_text(encoding="utf-8")
        assert not mutation_pattern.search(content), (
            f"Residual manual modal scroll-lock class mutation in {js_file.relative_to(REPO_ROOT)}"
        )
