"""Deterministic regression tests for TKT-0300: swapChildren deduplication."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import JS_BUNDLE_ORDER
from tests._test_helpers import find_node_binary

JS_DIR = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/js"

REFACTORED_MODULES: tuple[str, ...] = (
    "activity-notes.js",
    "boss-active-crews.js",
    "boss-dialogue-triage.js",
    "boss-ticket-detail.js",
    "boss-tickets.js",
    "boss-workflow-svg.js",
    "containers.js",
    "metrics-report.js",
    "ticket-estimator.js",
    "workspaces.js",
)


def test_refactored_modules_use_shared_replace_node_children() -> None:
    """None of the 10 refactored modules declare inline swapChildren closures."""
    for module_name in REFACTORED_MODULES:
        src = (JS_DIR / module_name).read_text(encoding="utf-8")
        assert "swapChildren" not in src, f"{module_name} still references swapChildren"
        assert "replaceNodeChildren(" in src, (
            f"{module_name} does not call shared replaceNodeChildren("
        )


def test_dom_utils_precedes_all_callers_in_bundle_order() -> None:
    """dom-utils.js must define replaceNodeChildren and load before all 10 callers."""
    dom_utils_src = (JS_DIR / "dom-utils.js").read_text(encoding="utf-8")
    assert "function replaceNodeChildren(" in dom_utils_src

    dom_utils_idx = JS_BUNDLE_ORDER.index("dom-utils.js")
    for module_name in REFACTORED_MODULES:
        caller_idx = JS_BUNDLE_ORDER.index(module_name)
        assert dom_utils_idx < caller_idx, (
            f"dom-utils.js ({dom_utils_idx}) must precede {module_name} ({caller_idx})"
        )


def test_replace_node_children_behavior_in_node() -> None:
    """Shared replaceNodeChildren handles replaceChildren, fallback, fragments, and tooltips."""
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
  "setActiveTooltipTrigger",
  "hideDarkTooltip",
  "const __tt = getActiveTooltipTrigger;\n"
  + src.replace(/\bactiveTooltipTrigger\b/g, "__tt()")
  + "\nreturn { clearNode, replaceNodeChildren };"
)(() => activeTooltipTrigger, (v) => { activeTooltipTrigger = v; }, hideDarkTooltip);

function makeNode(tag, { withReplaceChildren = false } = {}) {
  const node = {
    tagName: tag,
    parentNode: null,
    isConnected: true,
    children: [],
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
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

// 1. Null node is a safe no-op.
api.replaceNodeChildren(null, makeNode("SPAN"));
api.replaceNodeChildren(undefined);

// 2. Fallback path (no replaceChildren): clears old children, unwraps fragment, skips nullish.
const fallbackParent = makeNode("DIV", { withReplaceChildren: false });
const oldTipTrigger = makeNode("BUTTON");
fallbackParent.appendChild(oldTipTrigger);
activeTooltipTrigger = oldTipTrigger;

const frag = { nodeType: 11, tagName: "#FRAGMENT", children: [makeNode("A"), makeNode("B")] };
api.replaceNodeChildren(fallbackParent, null, frag, undefined, makeNode("C"));

// 3. Native replaceChildren path also cleans up detached tooltip trigger.
const nativeParent = makeNode("DIV", { withReplaceChildren: true });
const nativeTipTrigger = makeNode("BUTTON");
nativeParent.appendChild(nativeTipTrigger);
activeTooltipTrigger = nativeTipTrigger;
api.replaceNodeChildren(nativeParent, makeNode("P"));

console.log(JSON.stringify({
  fallbackTags: fallbackParent.children.map((c) => c.tagName),
  nativeTags: nativeParent.children.map((c) => c.tagName),
  tooltipHiddenCount,
}));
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
    assert data["fallbackTags"] == ["A", "B", "C"]
    assert data["nativeTags"] == ["P"]
    assert data["tooltipHiddenCount"] == 2
