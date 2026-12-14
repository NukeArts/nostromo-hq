"""Adversarial GÖDEL regression tests for TKT-0204 frontend god-function refactor."""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from nostromo_hq.static_assets import read_bundled_js
from tests._test_helpers import find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
JS_DIR = REPO_ROOT / "src/nostromo_hq/static/js"
PROJECT_MODAL_JS = JS_DIR / "project-modal.js"


def _extract_function_body(src: str, name: str) -> str:
    match = re.search(rf"^  (?:async )?function {re.escape(name)}\(", src, re.M)
    assert match is not None, f"Function {name!r} not found"
    end = re.search(r"^  \}$", src[match.start() :], re.M)
    assert end is not None, f"Closing brace for {name!r} not found"
    return src[match.start() : match.start() + end.end()]


def _max_brace_depth(code: str) -> int:
    """Compute maximum curly-brace nesting depth while ignoring strings and comments."""
    depth = 0
    max_depth = 0
    i = 0
    n = len(code)
    in_single = in_double = in_template = in_line_comment = in_block_comment = False
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            i += 2 if ch == "\\" else 1
            if ch == "'":
                in_single = False
            continue
        if in_double:
            i += 2 if ch == "\\" else 1
            if ch == '"':
                in_double = False
            continue
        if in_template:
            i += 2 if ch == "\\" else 1
            if ch == "`":
                in_template = False
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "`":
            in_template = True
        elif ch == "{":
            depth += 1
            max_depth = max(max_depth, depth)
        elif ch == "}":
            depth -= 1
        i += 1
    return max_depth


def test_godel_bundle_has_no_cross_file_function_collisions_and_parses_in_node(
    tmp_path: Path,
) -> None:
    """Extracted helpers in the shared IIFE bundle must not collide or break JS parsing."""
    defs: Counter[str] = Counter()
    locations: dict[str, list[str]] = {}
    for js_file in sorted(JS_DIR.rglob("*.js")):
        text = js_file.read_text(encoding="utf-8")
        for match in re.finditer(r"^  (?:async )?function ([A-Za-z0-9_$]+)\(", text, re.M):
            fn_name = match.group(1)
            defs[fn_name] += 1
            locations.setdefault(fn_name, []).append(str(js_file.relative_to(JS_DIR)))

    collisions = {name: paths for name, paths in locations.items() if len(paths) > 1}
    assert collisions == {}, f"Cross-file JS function collisions in bundle: {collisions}"

    node = find_node_binary()
    if node is None:
        pytest.skip("node binary unavailable")

    bundle_path = tmp_path / "app.js"
    bundle_path.write_text(read_bundled_js(JS_DIR.parent), encoding="utf-8")
    proc = subprocess.run(
        [node, "--check", str(bundle_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Bundled app.js failed syntax check: {proc.stderr}"


def test_godel_project_modal_runtime_archive_state_machine_and_edge_cases(tmp_path: Path) -> None:
    """Execute project-modal.js in Node to probe null inputs, unsafe URLs, and archive recovery."""
    node = find_node_binary()
    if node is None:
        pytest.skip("node binary unavailable")

    src = PROJECT_MODAL_JS.read_text(encoding="utf-8")
    harness = (
        r"""
const fs = require("fs");

function makeEl(tag, cls = "", text = "") {
  const classes = new Set(String(cls || "").split(/\s+/).filter(Boolean));
  const attrs = {};
  const listeners = {};
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    childNodes: [],
    textContent: text,
    disabled: false,
    type: "",
    href: "",
    rel: "",
    target: "",
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
    appendChild(child) {
      this.childNodes.push(child);
      return child;
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k]; },
    removeAttribute(k) { delete attrs[k]; },
    addEventListener(evt, fn) {
      (listeners[evt] = listeners[evt] || []).push(fn);
    },
    async trigger(evt) {
      for (const fn of listeners[evt] || []) {
        await fn();
      }
    },
  };
  return node;
}

const el = (tag, cls, text) => makeEl(tag, cls, text);
const clearNode = (n) => { n.childNodes = []; n.textContent = ""; };
const notices = [];
const setNotice = (_el, msg, isErr) => notices.push({ msg, isErr });
const setBadge = () => {};
const setCustomTooltip = () => {};
const renderProjectModalDocs = () => {};
const applyDesignModeChip = () => {};
const formatProjectCrewStage = (s) => String(s || "");
const formatBytes = (b) => `${Number(b) || 0} B`;
const formatTimestamp = (t) => String(t || "");
const isSafeHttpUrl = (u) => typeof u === "string" && /^https?:\/\//.test(u);
const isSafeProjectDownloadUrl = (u) => typeof u === "string" && u.startsWith("/api/projects/");
const navigateToTicketKey = async () => {};
let closedCount = 0;
let refreshCount = 0;
const refreshAll = async () => { refreshCount += 1; };

const els = {
  projectModalError: makeEl("div"),
  projectModalBody: makeEl("div"),
  projectModalTitle: makeEl("h2"),
  projectModalVersionBadge: makeEl("span"),
  projectModalServiceBadge: makeEl("span"),
  projectModalOpenApp: makeEl("a"),
  projectModalDescription: makeEl("p"),
  projectModalGitBody: makeEl("div"),
  projectModalTicketsBody: makeEl("div"),
  projectModalCrewStrip: makeEl("div"),
  projectModalDesignChip: makeEl("span"),
  projectModalDownloadsBody: makeEl("div"),
  projectModalArchiveSection: makeEl("div"),
  projectModalArchiveActions: makeEl("div"),
  archivedProjectsBtn: makeEl("button"),
  archivedProjectsCountBadge: makeEl("span"),
};

const fetchCalls = [];
let nextResponses = [];
global.fetch = async (url, opts) => {
  fetchCalls.push({ url, opts });
  const next = nextResponses.shift();
  if (next instanceof Error) throw next;
  return next || { ok: true, status: 200, json: async () => ({ projects: [] }) };
};

"""
        + src
        + r"""

closeProjectOverviewModal = () => { closedCount += 1; };

(async () => {
  // 1. Null and empty overview must not throw.
  renderProjectModalData(null);
  renderProjectModalData({});

  // 2. Downloads containing ONLY unsafe URLs must render empty fallback, not an empty <ul>.
  renderProjectModalData({
    name: "unsafe-dl",
    downloads: [
      { id: "x", filename: "evil.sh", download_url: "javascript:alert(1)" },
      { id: "y", filename: "data.bin", download_url: "data:text/plain,hi" },
    ],
  });
  const dlFirst = els.projectModalDownloadsBody.childNodes[0];

  // 3. Protected + active_crew must show Protected badge and no button.
  renderProjectModalData({
    name: "core-infra",
    protected: true,
    tickets: { active_crew: { ticket_key: "TKT-1", crew_id: "Crew 1", stage: "dev" } },
  });
  const protectedBadgeText = els.projectModalArchiveActions.childNodes[0].textContent;

  // 4. Unprotected + active_crew must disable Archive Project button.
  renderProjectModalData({
    name: "busy-proj",
    protected: false,
    tickets: { active_crew: { ticket_key: "TKT-2", crew_id: "Crew 2", stage: "qa" } },
  });
  const busyDisabled = els.projectModalArchiveActions.childNodes[0].disabled;

  // 5. Archive state-machine: Idle -> Confirm -> Cancel -> Idle -> Confirm -> 500 non-JSON ->
  //    recovers to Idle with error notice -> retry succeeds with URL-encoded special/unicode name.
  const specialName = "proj/a?b=1#c 日本語";
  renderProjectModalData({ name: specialName, protected: false, tickets: {} });
  await els.projectModalArchiveActions.childNodes[0].trigger("click");
  const confirmTexts = els.projectModalArchiveActions.childNodes.map((n) => n.textContent);
  // Click Cancel
  await els.projectModalArchiveActions.childNodes[1].trigger("click");
  const afterCancelText = els.projectModalArchiveActions.childNodes[0].textContent;

  // Click Archive Project again, then Confirm Archive with HTTP 500 non-JSON failure
  nextResponses.push({
    ok: false,
    status: 500,
    json: async () => { throw new SyntaxError("not json"); },
  });
  await els.projectModalArchiveActions.childNodes[0].trigger("click");
  await els.projectModalArchiveActions.childNodes[0].trigger("click");
  const afterErrorText = els.projectModalArchiveActions.childNodes[0].textContent;

  // Retry Confirm Archive -> succeeds
  nextResponses.push({ ok: true, status: 200, json: async () => ({ ok: true }) });
  nextResponses.push({
    ok: true,
    status: 200,
    json: async () => ({ projects: [{ name: specialName }] }),
  });
  await els.projectModalArchiveActions.childNodes[0].trigger("click");
  await els.projectModalArchiveActions.childNodes[0].trigger("click");

  console.log(JSON.stringify({
    dlTag: dlFirst.tagName,
    dlText: dlFirst.textContent,
    protectedBadgeText,
    busyDisabled,
    confirmTexts,
    afterCancelText,
    afterErrorText,
    lastNotice: notices[notices.length - 1] || null,
    archiveUrls: fetchCalls.filter((c) => c.opts && c.opts.method === "POST").map((c) => c.url),
    closedCount,
    refreshCount,
  }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    script_path = tmp_path / "probe_project_modal.js"
    script_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node, str(script_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node runtime probe failed: {proc.stderr}"
    result = json.loads(proc.stdout)
    assert result["dlTag"] == "P"
    assert result["dlText"] == "No downloadable packages"
    assert result["protectedBadgeText"] == "Protected"
    assert result["busyDisabled"] is True
    assert result["confirmTexts"] == ["Confirm Archive", "Cancel"]
    assert result["afterCancelText"] == "Archive Project"
    assert result["afterErrorText"] == "Archive Project"
    assert result["lastNotice"] == {"msg": "Archive failed (HTTP 500)", "isErr": True}
    expected_url = "/api/projects/proj%2Fa%3Fb%3D1%23c%20%E6%97%A5%E6%9C%AC%E8%AA%9E/archive"
    assert result["archiveUrls"] == [expected_url, expected_url]
    assert result["closedCount"] == 1
    assert result["refreshCount"] == 1


def test_godel_project_modal_meets_spec_size_and_nesting_depth() -> None:
    """SPEC.md requires renderProjectModalData to be <=80 lines with brace depth <=3."""
    src = PROJECT_MODAL_JS.read_text(encoding="utf-8")
    body = _extract_function_body(src, "renderProjectModalData")
    line_count = body.count("\n") + 1
    depth = _max_brace_depth(body)
    assert line_count <= 80, (
        f"renderProjectModalData is still {line_count} lines (spec target <= 80)"
    )
    assert depth <= 3, f"renderProjectModalData still has brace depth {depth} (spec target <= 3)"


@pytest.mark.parametrize(
    ("rel_path", "required_helpers"),
    [
        (
            "boss-workflow-graph.js",
            (
                "bucketWorkflowContextEntries",
                "mergeLiveRunStageHistory",
                "computeWorkflowNodeStatuses",
                "computeWorkflowBounceEdges",
            ),
        ),
        (
            "metrics-report.js",
            (
                "buildCpuMetricCard",
                "buildMemoryMetricCard",
                "buildThermalMetricCard",
                "buildDiskMetricCard",
                "buildHostMetaStrip",
            ),
        ),
        (
            "boss-ticket-detail.js",
            (
                "renderBossTicketHeaderActions",
                "renderBossTicketDescription",
                "renderBossTicketDialogueSection",
            ),
        ),
        (
            "event-bindings.js",
            (
                "bindBossFilterEvents",
                "bindModalCloseEvents",
            ),
        ),
        (
            "uber-agent-drawer.js",
            ("bindUberPopstateAndSwipeEvents",),
        ),
    ],
)
def test_godel_all_spec_remediation_targets_decomposed(
    rel_path: str, required_helpers: tuple[str, ...]
) -> None:
    """SPEC.md mandates decomposing all listed frontend god functions, not just project-modal.js."""
    src = (JS_DIR / rel_path).read_text(encoding="utf-8")
    missing = [name for name in required_helpers if not re.search(rf"function {name}\(", src)]
    assert missing == [], f"{rel_path} is missing spec-required helpers: {missing}"
