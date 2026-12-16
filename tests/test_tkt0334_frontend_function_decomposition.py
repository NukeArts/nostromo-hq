"""Deterministic regression tests for TKT-0334 frontend function decomposition."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from nostromo_hq.static_assets import JS_BUNDLE_ORDER
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
JS_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js"


def _extract_js_function_lines(source: str, func_name: str) -> list[str]:
    """Return the lines of a top-level (2-space indented) JS function definition."""
    pattern = re.compile(rf"^  (?:async\s+)?function\s+{re.escape(func_name)}\s*\(", re.MULTILINE)
    match = pattern.search(source)
    assert match is not None, f"Function {func_name!r} not found"
    start_line = source[: match.start()].count("\n")
    lines = source.splitlines()
    for idx in range(start_line + 1, len(lines)):
        if lines[idx] == "  }":
            return lines[start_line : idx + 1]
    raise AssertionError(f"Could not find closing brace for {func_name!r}")


def test_six_refactored_functions_extracted_and_concise() -> None:
    """All six oversized frontend functions must be decomposed with concise bodies."""
    expectations = {
        "workspace-dirty-panel.js": (
            "buildWorkspaceDirtyPanel",
            ("buildWorkspaceDirtyActionBar", "buildWorkspaceDirtyFileList"),
        ),
        "navigation-and-refresh.js": (
            "setActiveTab",
            ("saveOutgoingTabScrollState", "restoreIncomingTabViewport"),
        ),
        "audit-loops-meta-render.js": (
            "renderAuditLoopsMeta",
            ("renderAuditLoopsEmptyState", "syncAuditLoopsFilterSwitch"),
        ),
        "dependencies-cve-render.js": (
            "renderCveStatusBar",
            ("renderCveKpiAndStatusMeta", "renderCveSeverityFilterPills"),
        ),
        "boss-ticket-detail.js": (
            "selectBossTicket",
            ("resetBossTicketDetailDomOnSwitch",),
        ),
        "uber-agent-sessions.js": (
            "renderUberSessionsList",
            ("buildUberSavedSessionRow", "buildUberIdeSessionButton"),
        ),
    }

    for filename, (main_fn, helpers) in expectations.items():
        path = JS_DIR / filename
        assert path.is_file(), f"Expected JS module missing: {filename}"
        src = path.read_text(encoding="utf-8")
        line_count = len(src.splitlines())
        assert line_count <= 800, f"{filename} exceeded 800-line budget ({line_count})"

        main_lines = _extract_js_function_lines(src, main_fn)
        assert len(main_lines) <= 120, (
            f"{filename}:{main_fn} is still oversized ({len(main_lines)} lines)"
        )
        main_body = "\n".join(main_lines)
        for helper in helpers:
            helper_lines = _extract_js_function_lines(src, helper)
            assert len(helper_lines) >= 5
            assert f"{helper}(" in main_body, f"{main_fn} must delegate to {helper}"


def test_audit_loops_meta_split_and_manifest_registered() -> None:
    """audit-loops-meta-render.js is registered in JS_BUNDLE_ORDER with headroom below 800 lines."""
    assert "audit-loops-meta-render.js" in JS_BUNDLE_ORDER
    meta_idx = JS_BUNDLE_ORDER.index("audit-loops-meta.js")
    render_idx = JS_BUNDLE_ORDER.index("audit-loops-meta-render.js")
    assert render_idx == meta_idx + 1

    meta_lines = len((JS_DIR / "audit-loops-meta.js").read_text(encoding="utf-8").splitlines())
    render_lines = len(
        (JS_DIR / "audit-loops-meta-render.js").read_text(encoding="utf-8").splitlines()
    )
    assert meta_lines <= 650, f"audit-loops-meta.js should have headroom below 800 ({meta_lines})"
    assert render_lines <= 400


def test_no_stale_expanded_dirty_projects_reference() -> None:
    """Stale state.expandedDirtyProjects must not exist anywhere in static JS."""
    for js_file in JS_DIR.glob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        assert "expandedDirtyProjects" not in src, (
            f"Stale state.expandedDirtyProjects found in {js_file.name}"
        )


def test_workspace_dirty_panel_stash_and_discard_clear_workspace_dirty_expanded() -> None:
    """Stash and Discard actions must delete state.workspaceDirtyExpanded[project]."""
    node_bin = find_node_binary()
    panel_js = (JS_DIR / "workspace-dirty-panel.js").read_text(encoding="utf-8")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const panelSrc = fs.readFileSync(0, "utf8");

function makeEl(tag, className = "", text = "") {
  const classes = new Set(String(className || "").split(/\s+/).filter(Boolean));
  const listeners = new Map();
  const attrs = new Map();
  const node = {
    tagName: String(tag).toUpperCase(),
    id: "",
    type: "",
    disabled: false,
    textContent: text,
    children: [],
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, force) => {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) || null,
    appendChild: (child) => {
      node.children.push(child);
      return child;
    },
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    async trigger(ev) {
      for (const fn of listeners.get(ev) || []) {
        await fn({ stopPropagation() {} });
      }
    },
  };
  return node;
}

function findByText(root, label) {
  if (root.textContent === label) return root;
  for (const child of root.children || []) {
    const hit = findByText(child, label);
    if (hit) return hit;
  }
  return null;
}

const fetchCalls = [];
let refreshCount = 0;

const sandbox = {
  UI_MAX_DIRTY_FILES: 2,
  TOOLTIP_MAX_DIRTY_FILES: 5,
  state: { workspaceDirtyExpanded: Object.assign(Object.create(null), { "demo-repo": true }) },
  el: makeEl,
  clearNode: (n) => { n.children = []; n.textContent = ""; },
  document: {},
  refreshDashboard: () => { refreshCount += 1; },
  fetch: async (url, opts) => {
    fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
    return {
      ok: true,
      status: 200,
      json: async () => ({ message: "Cleaned" }),
    };
  },
};

vm.runInNewContext(panelSrc + "\nthis.__exports = { buildWorkspaceDirtyPanel };", sandbox);

(async () => {
  const panel = sandbox.__exports.buildWorkspaceDirtyPanel(
    "dirty-panel-demo",
    4,
    [
      { status: "M", path: "a.py" },
      { status: "??", path: "b.py" },
      { status: "D", path: "c.py" },
    ],
    true,
    "demo-repo"
  );

  // Verify file list + overflow node are direct children of panel
  const hasUl = panel.children.some(
    (c) => c.tagName === "UL" && c.classList.contains("workspace-dirty-list")
  );
  const moreNode = panel.children.find((c) => c.classList.contains("workspace-dirty-more"));

  const stashBtn = findByText(panel, "Stash");
  await stashBtn.trigger("click");
  await new Promise((r) => setImmediate(r));
  const expandedAfterStash = Boolean(sandbox.state.workspaceDirtyExpanded["demo-repo"]);

  // Re-expand and test Discard confirmation flow
  sandbox.state.workspaceDirtyExpanded["demo-repo"] = true;
  const discardBtn = findByText(panel, "Discard");
  const confirmDiscardBtn = findByText(panel, "Confirm Discard");
  await discardBtn.trigger("click");
  await confirmDiscardBtn.trigger("click");
  await new Promise((r) => setImmediate(r));
  const expandedAfterDiscard = Boolean(sandbox.state.workspaceDirtyExpanded["demo-repo"]);

  console.log(JSON.stringify({
    hasUl,
    moreText: moreNode ? moreNode.textContent : null,
    expandedAfterStash,
    expandedAfterDiscard,
    fetchCalls,
    refreshCount,
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=panel_js,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result["hasUl"] is True
    assert result["moreText"] == "… +2 more"
    assert result["expandedAfterStash"] is False
    assert result["expandedAfterDiscard"] is False
    assert result["fetchCalls"] == [
        {"url": "/api/projects/demo-repo/git/stash", "method": "POST"},
        {"url": "/api/projects/demo-repo/git/discard", "method": "POST"},
    ]
    assert result["refreshCount"] == 2
