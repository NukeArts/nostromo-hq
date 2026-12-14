"""QA GÖDEL Cycle 2 adversarial regression tests for TKT-0114.

Probes unstated invariants around the Cycle 2 fixes:
1. Full-document HTML tag balance, zero duplicate IDs, top-level modal stacking
   order (Refactor Report modal paints after Project Overview), static cache
   revalidation headers, and zero native `title=` tooltips in refactor surfaces.
2. Async project-switch and modal-close races in `triggerProjectRefactorAudit()`
   across late `200 OK`, late `409 Conflict`, and late network-error rejections.
3. `formatRefTicketStatus()` boundary inputs (null/empty/whitespace/acronyms/
   mixed delimiters), `runningSlot` precedence over status chips, and fallback
   formatting when `formatTicketStatusLabel` is absent.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"

_HTML_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (Path.home() / ".cache" / "uv", Path("/usr/local/bin"), Path("/usr/bin")):
        if root.exists():
            for match in sorted(root.rglob("playwright/driver/node")):
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def test_godel_c2_html_balance_stacking_order_and_tooltip_hygiene() -> None:
    """Verify full GET / HTML balance, unique IDs, modal paint order & tooltip hygiene."""
    client = TestClient(create_app())

    for path in ("/", "/static/styles.css", "/static/app.js"):
        resp = client.get(path)
        assert resp.status_code == 200
        cache_control = resp.headers.get("cache-control", "").lower()
        assert "no-cache" in cache_control, f"{path} missing no-cache header: {cache_control!r}"

    html = client.get("/").text

    class _FullDomAudit(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[tuple[str, str, set[str]]] = []
            self.unmatched: list[tuple[str, str | None]] = []
            self.ids: list[str] = []
            self.body_direct_ids: list[str] = []
            self.modal_ancestors: dict[str, list[tuple[str, str, set[str]]]] = {}
            self.native_titles_in_refactor: list[tuple[str, str]] = []
            self.refactor_path_tooltips: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = {k: (v or "") for k, v in attrs}
            elem_id = attr_map.get("id", "")
            classes = set(attr_map.get("class", "").split())

            if elem_id:
                self.ids.append(elem_id)

            if self.stack and self.stack[-1][0] == "body" and elem_id:
                self.body_direct_ids.append(elem_id)

            if elem_id in {
                "project-overview-backdrop",
                "sec-audit-backdrop",
                "design-studio-backdrop",
                "ref-audit-backdrop",
                "uber-agent-drawer",
            }:
                self.modal_ancestors[elem_id] = list(self.stack)

            in_refactor_subtree = any(
                anc_id in {"project-modal-refactor-strip", "ref-audit-backdrop"}
                for _, anc_id, _ in self.stack
            ) or elem_id in {"project-modal-refactor-strip", "ref-audit-backdrop"}

            if in_refactor_subtree and "title" in attr_map:
                self.native_titles_in_refactor.append((tag, elem_id))

            if in_refactor_subtree and "project-modal-design-path" in classes:
                self.refactor_path_tooltips.append(attr_map.get("data-tooltip", ""))

            if tag not in _HTML_VOID_TAGS:
                self.stack.append((tag, elem_id, classes))

        def handle_endtag(self, tag: str) -> None:
            if tag in _HTML_VOID_TAGS:
                return
            if not self.stack or self.stack[-1][0] != tag:
                self.unmatched.append((tag, self.stack[-1][0] if self.stack else None))
            else:
                self.stack.pop()

    parser = _FullDomAudit()
    parser.feed(html)

    assert parser.unmatched == [], f"Unmatched HTML end tags: {parser.unmatched}"
    assert parser.stack == [], f"Unclosed HTML tags at EOF: {parser.stack}"

    duplicate_ids = {k: v for k, v in Counter(parser.ids).items() if v > 1}
    assert duplicate_ids == {}, f"Duplicate DOM IDs found in GET /: {duplicate_ids}"

    for modal_id in (
        "project-overview-backdrop",
        "sec-audit-backdrop",
        "design-studio-backdrop",
        "ref-audit-backdrop",
        "uber-agent-drawer",
    ):
        ancestors = parser.modal_ancestors.get(modal_id)
        assert ancestors is not None, f"Missing #{modal_id} in GET /"
        assert [t for t, _, _ in ancestors] == ["html", "body"], (
            f"#{modal_id} must be direct <body> child, got {ancestors}"
        )
        assert not any("hidden" in cls for _, _, cls in ancestors), (
            f"#{modal_id} has a .hidden ancestor: {ancestors}"
        )

    assert parser.body_direct_ids.index("ref-audit-backdrop") > parser.body_direct_ids.index(
        "project-overview-backdrop"
    ), "Refactor Report backdrop must appear after Project Overview in DOM stacking order"
    assert parser.body_direct_ids.index("ref-audit-backdrop") > parser.body_direct_ids.index(
        "design-studio-backdrop"
    ), "Refactor Report backdrop must appear after Design Studio backdrop"

    assert parser.native_titles_in_refactor == [], (
        f"Native title= attributes leaked into refactor markup: {parser.native_titles_in_refactor}"
    )
    assert parser.refactor_path_tooltips == [".agent-board/REFACTOR_AUDIT.md"], (
        f"Expected custom data-tooltip on refactor path, got {parser.refactor_path_tooltips}"
    )


def test_godel_c2_trigger_refactor_audit_project_switch_races() -> None:
    """Verify late 200/409/error triggerProjectRefactorAudit responses cannot clobber switches."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    ref_js = STATIC_DIR / "js" / "refactor-audit.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const refSrc =
  fs.readFileSync(process.argv[1], "utf8") + "\n" + fs.readFileSync(process.argv[2], "utf8");

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeClassList() {
  const set = new Set();
  return {
    add(...xs) { for (const x of xs) set.add(x); },
    remove(...xs) { for (const x of xs) set.delete(x); },
    toggle(x, f) {
      if (f === undefined) {
        if (set.has(x)) { set.delete(x); return false; }
        set.add(x); return true;
      }
      if (f) { set.add(x); return true; }
      set.delete(x); return false;
    },
    contains(x) { return set.has(x); },
  };
}

function makeElem(text = "") {
  return {
    textContent: text,
    className: "",
    disabled: false,
    classList: makeClassList(),
  };
}

async function run() {
  const fetchQueue = [];
  let refreshCount = 0;
  let intervalCalls = 0;
  let clearedIntervals = 0;

  const chip = makeElem("Not run");
  const runBtn = makeElem("Run Refactor Audit");
  const viewBtn = makeElem("View Report");

  const state = { projectModalOpen: true, projectModalProject: "proj-a" };
  const sandbox = {
    els: {
      projectModalRefChip: chip,
      projectModalRefRunBtn: runBtn,
      projectModalRefViewBtn: viewBtn,
    },
    state,
    window: {
      setInterval() { intervalCalls += 1; return intervalCalls; },
      clearInterval() { clearedIntervals += 1; },
    },
    fetch() {
      const d = deferred();
      fetchQueue.push(d);
      return d.promise;
    },
    refreshDashboard() {
      refreshCount += 1;
      return Promise.resolve();
    },
    Promise,
  };

  vm.createContext(sandbox);
  vm.runInContext(
    refSrc + "\nthis.__t = { refAuditUi, triggerProjectRefactorAudit, applyRefactorAuditStatus };",
    sandbox
  );
  const t = sandbox.__t;

  // Case 1: Start audit on proj-a, switch modal to proj-b before 200 OK resolves.
  const p1 = t.triggerProjectRefactorAudit();
  assert.strictEqual(runBtn.disabled, true);
  assert.strictEqual(runBtn.textContent, "Starting…");

  // User switches Project Overview to proj-b (which is idle).
  state.projectModalProject = "proj-b";
  t.applyRefactorAuditStatus({ running: false, report_exists: false });
  assert.strictEqual(chip.textContent, "Not run");
  assert.strictEqual(runBtn.disabled, false);
  assert.strictEqual(runBtn.textContent, "Run Refactor Audit");

  // Late 200 OK from proj-a arrives.
  fetchQueue[0].resolve({
    ok: true,
    status: 200,
    json: async () => ({ running: true, report_exists: false, project: "proj-a" }),
  });
  await p1;

  assert.strictEqual(chip.textContent, "Not run", "Stale 200 OK clobbered proj-b chip");
  assert.strictEqual(runBtn.disabled, false, "Stale 200 OK disabled proj-b button");
  assert.strictEqual(
    t.refAuditUi.pollTimer,
    null,
    "Stale 200 OK started poll timer for switched project"
  );
  assert.strictEqual(
    refreshCount,
    1,
    "Expected silent dashboard refresh on successful background start"
  );

  // Case 2: Start audit on proj-b, switch to proj-c before 409 Conflict resolves.
  const p2 = t.triggerProjectRefactorAudit();
  state.projectModalProject = "proj-c";
  t.applyRefactorAuditStatus({
    running: false,
    report_exists: true,
    severity_counts: { total: 0 },
  });
  assert.strictEqual(chip.textContent, "Clean");

  fetchQueue[1].resolve({
    ok: false,
    status: 409,
    json: async () => ({ detail: "Refactor loop already active on proj-b" }),
  });
  await p2;

  assert.strictEqual(chip.textContent, "Clean", "Stale 409 clobbered proj-c chip");
  assert.strictEqual(runBtn.disabled, false);
  assert.strictEqual(refreshCount, 1, "Failed stale 409 should not trigger dashboard refresh");

  // Case 3: Start audit on proj-c, close modal before network error rejects.
  const p3 = t.triggerProjectRefactorAudit();
  state.projectModalOpen = false;
  runBtn.disabled = true;
  runBtn.textContent = "ClosedSentinel";

  fetchQueue[2].reject(new TypeError("network down"));
  await p3;

  assert.strictEqual(
    runBtn.textContent,
    "ClosedSentinel",
    "Stale catch branch mutated button after modal closed"
  );
  assert.strictEqual(intervalCalls, 0);
  console.log("OK");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node race check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout


def test_godel_c2_ticket_status_formatting_boundaries_and_precedence() -> None:
    """Probe formatRefTicketStatus edge cases, acronym casing, live-crew & fallback paths."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js = materialized_app_js_path()
    shared_modal_js = STATIC_DIR / "js" / "audit-modal-shared.js"
    ref_js = STATIC_DIR / "js" / "refactor-audit.js"
    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const fullJs = fs.readFileSync(process.argv[1], "utf8");
const refSrc =
  fs.readFileSync(process.argv[2], "utf8") + "\n" + fs.readFileSync(process.argv[3], "utf8");

function extractBlock(startRe, endRe) {
  const sm = startRe.exec(fullJs);
  if (!sm) throw new Error("Missing start marker " + startRe);
  const rest = fullJs.slice(sm.index);
  const em = endRe.exec(rest);
  if (!em) throw new Error("Missing end marker " + endRe);
  return rest.slice(0, em.index + em[0].length);
}

const labelHelpers = extractBlock(
  /  const TICKET_STATUS_LABELS =/,
  /  function formatTicketStatusLabel\(status\) \{[\s\S]*?\n  \}/
);

class Elem {
  constructor(tag, cls = "", text = "") {
    this.tagName = String(tag).toUpperCase();
    this.className = cls;
    this.textContent = text;
    this.children = [];
    this.attrs = {};
    this.classList = { toggle() {}, add() {}, remove() {} };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
}

function collectTexts(node, out = []) {
  if (node.textContent) out.push(node.textContent);
  for (const c of node.children || []) collectTexts(c, out);
  return out;
}

// Part A: Full app helpers present (including HUMAN_LABEL_ACRONYMS + TICKET_STATUS_LABELS)
const bodyA = new Elem("div");
const sandboxA = {
  els: { refAuditBody: bodyA },
  state: { projectModalOpen: false, projectModalProject: "demo-app" },
  document: { createElement(t) { return new Elem(t); } },
  window: { setInterval() { return 1; }, clearInterval() {} },
  el(t, c, txt) { return new Elem(t, c, txt); },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...kids) { n.children = kids; },
  setCustomTooltip() {},
  hideDarkTooltip() {},
  getLiveCrewRuns() {
    return [{ ticket_key: "TKT-0201", crew_id: "Crew 1" }];
  },
  renderSecAuditMarkdown() {},
};
vm.createContext(sandboxA);
vm.runInContext(
  labelHelpers + "\n" + refSrc +
    "\nthis.__t = { refAuditUi, renderRefactorAuditModalBody, formatRefTicketStatus };",
  sandboxA
);
const tA = sandboxA.__t;

assert.strictEqual(tA.formatRefTicketStatus(null), "");
assert.strictEqual(tA.formatRefTicketStatus(undefined), "");
assert.strictEqual(tA.formatRefTicketStatus(""), "");
assert.strictEqual(tA.formatRefTicketStatus("   "), "");
assert.strictEqual(tA.formatRefTicketStatus("IN_PROGRESS"), "In Progress");
assert.strictEqual(tA.formatRefTicketStatus("  in-review  "), "In Review");
assert.strictEqual(tA.formatRefTicketStatus("in_qa"), "In QA");
assert.strictEqual(tA.formatRefTicketStatus("needs_ui_review"), "Needs UI Review");
assert.strictEqual(tA.formatRefTicketStatus("qa_failed"), "QA Failed");

tA.refAuditUi.project = "demo-app";
tA.refAuditUi.reportData = {
  project: "demo-app",
  content: "",
  severity_counts: { critical: 1, high: 2, medium: 1, low: 0, info: 0, total: 4 },
  findings: [
    {
      id: "C1",
      severity: "critical",
      title: "Live crew running finding",
      existing_ticket_id: "TKT-0201",
      existing_ticket_status: "in_progress",
    },
    {
      id: "H1",
      severity: "high",
      title: "Null status finding",
      existing_ticket_id: "TKT-0202",
      existing_ticket_status: null,
    },
    {
      id: "H2",
      severity: "high",
      title: "Whitespace status finding",
      existing_ticket_id: "TKT-0203",
      existing_ticket_status: "   ",
    },
    {
      id: "M1",
      severity: "medium",
      title: "Acronym status finding",
      existing_ticket_id: "TKT-0204",
      existing_ticket_status: "needs_qa_review",
    },
  ],
};
tA.renderRefactorAuditModalBody();
const textsA = collectTexts(bodyA);
const dumpA = JSON.stringify(textsA);

assert(textsA.includes("TKT-0201 · Crew 1 ↗"), "Live crew slot must take precedence: " + dumpA);
assert(textsA.includes("Running (Crew 1)"), "Expected live running badge: " + dumpA);
assert(
  !textsA.includes("TKT-0201 · In Progress ↗"),
  "Should not duplicate status when Crew 1 is live"
);
assert(textsA.includes("TKT-0202 ↗"), "Null status emitted trailing separator: " + dumpA);
assert(textsA.includes("TKT-0203 ↗"), "Whitespace status emitted trailing separator: " + dumpA);
assert(textsA.includes("TKT-0204 · Needs QA Review ↗"), "Acronym status failed: " + dumpA);
assert(
  !textsA.some((s) => /in_progress|needs_qa_review|·\s*↗/.test(s)),
  "Malformed chip leaked: " + dumpA
);

// Part B: Isolated fallback when formatTicketStatusLabel is unavailable
const sandboxB = {
  els: {},
  state: {},
  document: { createElement(t) { return new Elem(t); } },
  window: { setInterval() { return 1; }, clearInterval() {} },
};
vm.createContext(sandboxB);
vm.runInContext(refSrc + "\nthis.__fn = formatRefTicketStatus;", sandboxB);
assert.strictEqual(sandboxB.__fn("in_progress"), "In Progress");
assert.strictEqual(sandboxB.__fn("in-review"), "In Review");
assert.strictEqual(sandboxB.__fn("  needs__extra---spaces "), "Needs Extra Spaces");
assert.strictEqual(sandboxB.__fn(""), "");
assert.strictEqual(sandboxB.__fn(null), "");
console.log("OK");
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js), str(shared_modal_js), str(ref_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node status boundary check failed:\n{proc.stdout}\n{proc.stderr}"
    assert "OK" in proc.stdout
