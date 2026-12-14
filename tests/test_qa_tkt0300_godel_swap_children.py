"""GÖDEL Check adversarial regression tests for TKT-0300 (swapChildren deduplication)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from nostromo_hq.static_assets import read_bundled_js
from tests._test_helpers import find_node_binary

STATIC_DIR = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static"
JS_DIR = STATIC_DIR / "js"


def test_godel_probe1_assembled_bundle_syntax_and_single_replace_node_children_def() -> None:
    """Assembled app.js parses cleanly, defines replaceNodeChildren once, and precedes all calls."""
    bundle = read_bundled_js(STATIC_DIR)
    node_bin = find_node_binary()

    # 1. Live assembled bundle must parse with zero syntax errors under Node.
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".js", encoding="utf-8", delete=False
        ) as handle:
            handle.write(bundle)
            tmp_path = Path(handle.name)
        proc = subprocess.run(
            [node_bin, "--check", str(tmp_path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        assert proc.returncode == 0, f"Assembled app.js failed node --check:\n{proc.stderr}"
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()

    # 2. Exactly one declaration of replaceNodeChildren across the entire assembled bundle
    #    (no accidental shadowing via function/const/let/var in any other module).
    decl_matches = list(
        re.finditer(r"\b(?:function|const|let|var)\s+replaceNodeChildren\b", bundle)
    )
    assert len(decl_matches) == 1, (
        f"Expected exactly 1 replaceNodeChildren declaration, found {len(decl_matches)}"
    )
    decl_pos = decl_matches[0].start()

    # 3. Every call site in the assembled bundle appears after the declaration.
    call_matches = [
        m
        for m in re.finditer(r"\breplaceNodeChildren\s*\(", bundle)
        if m.start() != decl_matches[0].start() + len("function ")
    ]
    assert len(call_matches) >= 20, f"Expected >=20 call sites, found {len(call_matches)}"
    earlier_calls = [m.start() for m in call_matches if m.start() < decl_pos]
    assert not earlier_calls, (
        f"Found replaceNodeChildren() call(s) before its declaration: {earlier_calls}"
    )


def test_godel_probe2_replace_node_children_tooltip_and_fragment_boundaries() -> None:
    """Probe sibling preservation, self-trigger, deep nesting, re-attach, and clear."""
    dom_utils_path = JS_DIR / "dom-utils.js"
    node_bin = find_node_binary()
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
let tooltipHiddenCount = 0;
let activeTooltipTrigger = null;
function hideDarkTooltip() {
  tooltipHiddenCount += 1;
  activeTooltipTrigger = null;
}
const api = new Function(
  "getActiveTooltipTrigger",
  "hideDarkTooltip",
  "const __tt = getActiveTooltipTrigger;\n"
  + src.replace(/\bactiveTooltipTrigger\b/g, "__tt()")
  + "\nreturn { clearNode, replaceNodeChildren };"
)(() => activeTooltipTrigger, hideDarkTooltip);

function makeNode(tag, { withReplaceChildren = false } = {}) {
  const node = {
    tagName: tag,
    parentNode: null,
    isConnected: true,
    children: [],
    get firstChild() { return this.children[0] || null; },
    contains(target) {
      let cur = target;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode || null;
      }
      return false;
    },
    appendChild(child) {
      if (child.parentNode && child.parentNode !== this) {
        child.parentNode.removeChild(child);
      }
      child.parentNode = this;
      child.isConnected = true;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.isConnected = false;
      }
      return child;
    },
  };
  if (withReplaceChildren) {
    node.replaceChildren = function (...items) {
      for (const old of this.children.slice()) this.removeChild(old);
      for (const item of items) {
        if (item && item.nodeType === 11 && Array.isArray(item.children)) {
          for (const kid of item.children.slice()) this.appendChild(kid);
        } else if (item !== null && item !== undefined) {
          this.appendChild(item);
        }
      }
    };
  }
  return node;
}

const results = {};

// (a) Unrelated sibling tooltip must NOT be hidden on either path.
for (const withRC of [false, true]) {
  tooltipHiddenCount = 0;
  const hostA = makeNode("DIV", { withReplaceChildren: withRC });
  const hostB = makeNode("DIV", { withReplaceChildren: withRC });
  const tipOnB = makeNode("BUTTON");
  hostB.appendChild(tipOnB);
  activeTooltipTrigger = tipOnB;
  api.replaceNodeChildren(hostA, makeNode("SPAN"));
  results[`siblingPreserved_${withRC}`] = {
    hidden: tooltipHiddenCount,
    stillActive: activeTooltipTrigger === tipOnB,
  };
}

// (b) Container-as-trigger (activeTooltipTrigger === node) must NOT be hidden.
for (const withRC of [false, true]) {
  tooltipHiddenCount = 0;
  const strip = makeNode("DIV", { withReplaceChildren: withRC });
  strip.appendChild(makeNode("SPAN"));
  activeTooltipTrigger = strip;
  api.replaceNodeChildren(strip, makeNode("EM"));
  results[`selfTriggerPreserved_${withRC}`] = {
    hidden: tooltipHiddenCount,
    stillActive: activeTooltipTrigger === strip,
  };
}

// (c) Deeply nested descendant trigger (3 levels deep) MUST be hidden even if
//     grandchild's isConnected flag was not cascaded by a minimal DOM mock.
for (const withRC of [false, true]) {
  tooltipHiddenCount = 0;
  const root = makeNode("DIV", { withReplaceChildren: withRC });
  const wrap = makeNode("DIV");
  const inner = makeNode("DIV");
  const deepTip = makeNode("BUTTON");
  inner.appendChild(deepTip);
  wrap.appendChild(inner);
  root.appendChild(wrap);
  activeTooltipTrigger = deepTip;
  api.replaceNodeChildren(root, makeNode("P"));
  results[`deepDescendantHidden_${withRC}`] = {
    hidden: tooltipHiddenCount,
    cleared: activeTooltipTrigger === null,
  };
}

// (d) Native replaceChildren path: re-attaching the active trigger keeps tooltip open.
tooltipHiddenCount = 0;
const nativeHost = makeNode("DIV", { withReplaceChildren: true });
const keptTip = makeNode("BUTTON");
nativeHost.appendChild(keptTip);
activeTooltipTrigger = keptTip;
api.replaceNodeChildren(nativeHost, keptTip, makeNode("SPAN"));
results.reattachedKeptNative = {
  hidden: tooltipHiddenCount,
  stillActive: activeTooltipTrigger === keptTip,
  childTags: nativeHost.children.map((c) => c.tagName),
};

// (e) Zero-arg clear and custom fragment tag variants (#FRAG / FRAGMENT).
const fragHost = makeNode("DIV", { withReplaceChildren: false });
const customFrag1 = { tagName: "FRAGMENT", children: [makeNode("A")] };
const customFrag2 = { tagName: "#FRAG", children: [makeNode("B"), makeNode("C")] };
api.replaceNodeChildren(fragHost, customFrag1, customFrag2);
const afterFragTags = fragHost.children.map((c) => c.tagName);
api.replaceNodeChildren(fragHost);
results.fragAndZeroArgClear = {
  afterFragTags,
  afterClearCount: fragHost.children.length,
};

console.log(JSON.stringify(results));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(dom_utils_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node harness failed:\n{proc.stderr}"
    data = json.loads(proc.stdout)

    for with_rc in ("false", "true"):
        assert data[f"siblingPreserved_{with_rc}"] == {"hidden": 0, "stillActive": True}
        assert data[f"selfTriggerPreserved_{with_rc}"] == {"hidden": 0, "stillActive": True}
        assert data[f"deepDescendantHidden_{with_rc}"] == {"hidden": 1, "cleared": True}

    assert data["reattachedKeptNative"] == {
        "hidden": 0,
        "stillActive": True,
        "childTags": ["BUTTON", "SPAN"],
    }
    assert data["fragAndZeroArgClear"] == {
        "afterFragTags": ["A", "B", "C"],
        "afterClearCount": 0,
    }


def test_godel_probe3_refactored_callers_execute_against_real_dom_utils_in_node() -> None:
    """Execute refactored activity-notes & ticket-estimator against real dom-utils.js."""
    dom_utils_path = JS_DIR / "dom-utils.js"
    activity_notes_path = JS_DIR / "activity-notes.js"
    estimator_path = JS_DIR / "ticket-estimator.js"
    node_bin = find_node_binary()
    harness = r"""
const fs = require("fs");
const domUtilsSrc = fs.readFileSync(process.argv[1], "utf8");
const activityNotesSrc = fs.readFileSync(process.argv[2], "utf8");
const estimatorSrc = fs.readFileSync(process.argv[3], "utf8");

function makeClassList() {
  const set = new Set();
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set).sort(); },
  };
}

function makeEl(tag, cls = "", text = "", { withReplaceChildren = false } = {}) {
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    parentNode: null,
    isConnected: true,
    children: [],
    dataset: {},
    classList: makeClassList(),
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (child && child.nodeType === 11 && Array.isArray(child.children)) {
        for (const kid of child.children.slice()) this.appendChild(kid);
        return child;
      }
      child.parentNode = this;
      child.isConnected = true;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.isConnected = false;
      }
      return child;
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(evt, fn) { listeners.set(evt, fn); },
    click() { const fn = listeners.get("click"); if (fn) fn({ preventDefault() {} }); },
  };
  if (withReplaceChildren) {
    node.replaceChildren = function (...items) {
      for (const old of this.children.slice()) this.removeChild(old);
      for (const item of items) {
        if (item !== null && item !== undefined) this.appendChild(item);
      }
    };
  }
  return node;
}

const state = {
  expandedNotes: new Set(),
  bossActiveTicketId: "TKT-0300",
  bossTicketDetail: null,
};
const els = {
  bossEffortAdvisor: makeEl("div", "effort-advisor", "", { withReplaceChildren: false }),
};
let activeTooltipTrigger = null;
function hideDarkTooltip() { activeTooltipTrigger = null; }
function el(tag, cls, text) { return makeEl(tag, cls || "", text || ""); }
function renderMarkdownToFragment(text) {
  const frag = { nodeType: 11, tagName: "#FRAGMENT", children: [makeEl("p", "md-p", text)] };
  return frag;
}
function isEstimateEligibleTicket(detail) {
  return Boolean(detail && detail.status === "open");
}
function normalizeClampText(text) {
  return String(text || "").trim();
}
function shouldClampText(text, maxChars, maxLines) {
  return text.length > maxChars || text.split("\n").length > maxLines;
}

const document = {
  createDocumentFragment() {
    return {
      nodeType: 11,
      tagName: "#FRAGMENT",
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
  getElementById() { return null; },
};
const window = { scrollX: 0, scrollY: 0 };

const api = new Function(
  "document",
  "window",
  "state",
  "els",
  "el",
  "activeTooltipTrigger",
  "hideDarkTooltip",
  "renderMarkdownToFragment",
  "isEstimateEligibleTicket",
  "normalizeClampText",
  "shouldClampText",
  "DESC_CLAMP_3_LINES",
  "DESC_CLAMP_3_CHARS",
  domUtilsSrc
  + "\n"
  + activityNotesSrc
  + "\n"
  + estimatorSrc
  + "\nreturn { applyClampToMarkdownElement, renderBossEffortAdvisor };"
)(
  document,
  window,
  state,
  els,
  el,
  activeTooltipTrigger,
  hideDarkTooltip,
  renderMarkdownToFragment,
  isEstimateEligibleTicket,
  normalizeClampText,
  shouldClampText,
  3,
  180
);

// 1. Exercise applyClampToMarkdownElement on BOTH fallback and native replaceChildren nodes.
const mdResults = {};
for (const withRC of [false, true]) {
  const bodyEl = makeEl("div", "", "", { withReplaceChildren: withRC });
  const toggleEl = makeEl("div", "", "", { withReplaceChildren: withRC });
  const opts = {
    fallback: "Empty note",
    clampClass: "md-clamped-desc",
    maxLines: 3,
    maxChars: 120,
    key: "note:1",
  };

  // Empty -> md-empty paragraph, empty toggle container
  api.applyClampToMarkdownElement(bodyEl, toggleEl, { ...opts, text: "" });
  const emptyTag = bodyEl.children[0] && bodyEl.children[0].className;
  const emptyToggleCount = toggleEl.children.length;

  // Long text -> clamped markdown + toggle button
  const longText = Array.from(
    { length: 12 },
    (_, i) => `Line ${i + 1} with markdown content`
  ).join("\n");
  api.applyClampToMarkdownElement(bodyEl, toggleEl, { ...opts, text: longText });
  const clampedCount = bodyEl.children.length;
  const toggleBtnCount = toggleEl.children.length;

  // Back to empty -> clears toggle container cleanly
  api.applyClampToMarkdownElement(bodyEl, toggleEl, { ...opts, text: "" });
  const clearedToggleCount = toggleEl.children.length;

  mdResults[`withRC_${withRC}`] = {
    emptyTag,
    emptyToggleCount,
    clampedCount,
    toggleBtnCount,
    clearedToggleCount,
  };
}

// 2. Exercise renderBossEffortAdvisor transitions (ineligible -> null estimate -> ineligible).
els.bossEffortAdvisor.appendChild(makeEl("span", "stale", "stale"));
api.renderBossEffortAdvisor({ id: "TKT-0300", status: "done" });
const afterIneligible = {
  childCount: els.bossEffortAdvisor.children.length,
  hidden: els.bossEffortAdvisor.classList.contains("hidden"),
};

els.bossEffortAdvisor.appendChild(makeEl("span", "stale2", "stale2"));
api.renderBossEffortAdvisor({ id: "TKT-0300", status: "open", estimate: null });
const afterNullEstimate = {
  childCount: els.bossEffortAdvisor.children.length,
  hidden: els.bossEffortAdvisor.classList.contains("hidden"),
};

console.log(JSON.stringify({ mdResults, afterIneligible, afterNullEstimate }));
"""
    proc = subprocess.run(
        [
            node_bin,
            "-e",
            harness,
            str(dom_utils_path),
            str(activity_notes_path),
            str(estimator_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node harness failed:\n{proc.stderr}"
    data = json.loads(proc.stdout)

    for with_rc in ("false", "true"):
        assert data["mdResults"][f"withRC_{with_rc}"] == {
            "emptyTag": "md-empty",
            "emptyToggleCount": 0,
            "clampedCount": 1,
            "toggleBtnCount": 1,
            "clearedToggleCount": 0,
        }
    assert data["afterIneligible"] == {"childCount": 0, "hidden": True}
    assert data["afterNullEstimate"] == {"childCount": 0, "hidden": True}
