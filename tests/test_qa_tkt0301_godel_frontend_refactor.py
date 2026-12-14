"""GÖDEL Check adversarial regression tests for TKT-0301 frontend complexity refactor."""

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

EXTRACTED_HELPERS = (
    "readSingleTouchPoint",
    "resetUberSwipePreview",
    "handleUberSwipeOpenTouchStart",
    "handleUberSwipeOpenTouchMove",
    "handleUberSwipeOpenTouchEnd",
    "computePassRatePercent",
    "computeFallbackTelemetryMetrics",
    "consumeInlineCodeSpan",
    "consumeInlineMarkdownLink",
    "consumeInlineEmphasis",
    "buildAdvisorMetricsRow",
    "buildAdvisorOvernightActions",
    "restoreArchivedProject",
    "permanentlyDeleteArchivedProject",
    "buildArchivedProjectCard",
)


def _run_node_harness(script: str, args: list[str]) -> dict:
    node_bin = find_node_binary()
    proc = subprocess.run(
        [node_bin, "-e", script, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout)


def test_godel_probe1_bundle_syntax_and_zero_helper_name_collisions() -> None:
    """Assembled app.js parses cleanly and each of the 15 lifted helpers is declared once."""
    bundle = read_bundled_js(STATIC_DIR)
    node_bin = find_node_binary()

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
            timeout=30,
        )
        assert proc.returncode == 0, f"Assembled app.js failed node --check:\n{proc.stderr}"
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()

    for helper in EXTRACTED_HELPERS:
        decls = list(
            re.finditer(
                rf"\b(?:async\s+)?function\s+{helper}\b|\b(?:const|let|var)\s+{helper}\b", bundle
            )
        )
        assert len(decls) == 1, (
            f"Helper {helper} expected 1 declaration in bundle, found {len(decls)}"
        )


def test_godel_probe2_swipe_open_multitouch_overlay_and_stuck_drag_recovery() -> None:
    """Runtime Node probe of uber-agent-swipe-open.js multi-touch, modal, and cancel edges."""
    swipe_path = JS_DIR / "uber-agent-swipe-open.js"
    harness = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    contains: (c) => set.has(c),
    snapshot: () => Array.from(set).sort(),
  };
}

const listeners = {};
let overlayOpen = false;
const document = {
  addEventListener: (type, fn) => { listeners[type] = fn; },
  getElementById: (id) => (
    overlayOpen && id === "project-overview-backdrop"
      ? { nodeType: 1, hidden: false, classList: makeClassList() }
      : null
  ),
};
const window = { innerWidth: 390 };
const drawerAttrs = {};
const drawer = {
  classList: makeClassList(["hidden"]),
  style: { transform: "" },
  getBoundingClientRect: () => ({ width: 390 }),
  setAttribute: (k, v) => { drawerAttrs[k] = String(v); },
};
const els = { uberAgentDrawer: drawer, uberAgentToggleBtn: {} };
const state = { uberAgent: { open: false } };
let openCalls = 0;

const api = new Function(
  "document", "window", "els", "state", "openUberAgentDrawer",
  src + "\nreturn { bindUberAgentSwipeOpenGesture, readSingleTouchPoint };"
)(
  document,
  window,
  els,
  state,
  () => { openCalls += 1; state.uberAgent.open = true; drawer.classList.remove("hidden"); }
);

const results = {};
results.nullTouch = api.readSingleTouchPoint(null);
results.twoTouches = api.readSingleTouchPoint([
  { clientX: 1, clientY: 2 },
  { clientX: 3, clientY: 4 },
]);
results.badCoord = api.readSingleTouchPoint([{ clientX: "10", clientY: 20 }]);
results.goodCoord = api.readSingleTouchPoint([{ clientX: 10, clientY: 20 }]);

api.bindUberAgentSwipeOpenGesture();

// Case A: start drag -> second finger appears on touchmove (pinch) -> must cancel & hide drawer
listeners.touchstart({ touches: [{ clientX: 360, clientY: 200 }], target: {} });
listeners.touchmove({ touches: [{ clientX: 300, clientY: 202 }] });
results.duringDrag = {
  classes: drawer.classList.snapshot(),
  transform: drawer.style.transform,
};
listeners.touchmove({ touches: [{ clientX: 280, clientY: 202 }, { clientX: 100, clientY: 200 }] });
results.afterPinchAbort = {
  classes: drawer.classList.snapshot(),
  transform: drawer.style.transform,
  ariaHidden: drawerAttrs["aria-hidden"],
  openCalls,
};

// Case B: start drag -> modal opens mid-drag -> touchmove aborts cleanly
listeners.touchstart({ touches: [{ clientX: 360, clientY: 200 }], target: {} });
listeners.touchmove({ touches: [{ clientX: 310, clientY: 200 }] });
overlayOpen = true;
listeners.touchmove({ touches: [{ clientX: 250, clientY: 200 }] });
results.afterOverlayAbort = {
  classes: drawer.classList.snapshot(),
  transform: drawer.style.transform,
  openCalls,
};
overlayOpen = false;

// Case C: stuck drag (no touchend) followed by a new touchstart -> cancels previous drag first
listeners.touchstart({ touches: [{ clientX: 360, clientY: 200 }], target: {} });
listeners.touchmove({ touches: [{ clientX: 310, clientY: 200 }] });
listeners.touchstart({
  touches: [{ clientX: 360, clientY: 200 }, { clientX: 100, clientY: 100 }],
  target: {},
});
results.afterStuckDragNewStart = {
  classes: drawer.classList.snapshot(),
  transform: drawer.style.transform,
  openCalls,
};

// Case D: touchend with empty changedTouches falls back to lastDx/lastDy and commits open
listeners.touchstart({ touches: [{ clientX: 360, clientY: 200 }], target: {} });
listeners.touchmove({ touches: [{ clientX: 260, clientY: 205 }] });
listeners.touchend({ touches: [], changedTouches: [] });
results.afterCommitOpen = {
  open: state.uberAgent.open,
  openCalls,
  classes: drawer.classList.snapshot(),
  transform: drawer.style.transform,
};

console.log(JSON.stringify(results));
"""
    res = _run_node_harness(harness, [str(swipe_path)])
    assert res["nullTouch"] is None
    assert res["twoTouches"] is None
    assert res["badCoord"] is None
    assert res["goodCoord"] == {"clientX": 10, "clientY": 20}

    assert "is-dragging" in res["duringDrag"]["classes"]
    assert "hidden" not in res["duringDrag"]["classes"]
    assert res["duringDrag"]["transform"] == "translateX(330px)"

    assert res["afterPinchAbort"] == {
        "classes": ["hidden"],
        "transform": "",
        "ariaHidden": "true",
        "openCalls": 0,
    }
    assert res["afterOverlayAbort"] == {
        "classes": ["hidden"],
        "transform": "",
        "openCalls": 0,
    }
    assert res["afterStuckDragNewStart"] == {
        "classes": ["hidden"],
        "transform": "",
        "openCalls": 0,
    }
    assert res["afterCommitOpen"] == {
        "open": True,
        "openCalls": 1,
        "classes": [],
        "transform": "",
    }


def test_godel_probe3_telemetry_kpis_lazy_fallback_and_partial_payload_edges() -> None:
    """Runtime Node probe of telemetry-kpis.js: lazy fallback, null, NaN/negative clamping."""
    consts_path = JS_DIR / "constants.js"
    kpis_path = JS_DIR / "telemetry-kpis.js"
    harness = r"""
const fs = require("fs");
const src = [process.argv[1], process.argv[2]]
  .map((p) => fs.readFileSync(p, "utf8"))
  .join("\n");

const api = new Function(
  src +
    "\nreturn { computePassRatePercent, computeFallbackTelemetryMetrics," +
    " resolveOverviewTelemetryMetrics };"
)();

const refNow = Date.parse("2026-12-15T00:00:00Z");

// 1. Lazy fallback: full API payload must NOT iterate runs at all.
let runsTouched = false;
const trapRuns = new Proxy([], {
  get(target, prop) {
    if (prop === Symbol.iterator || prop === "length") {
      runsTouched = true;
    }
    return Reflect.get(target, prop);
  },
});
const fullPayload = {
  runs: trapRuns,
  runs_24h: 12,
  avg_cycles: 1.5,
  qa_pass_count: 8,
  qa_fail_count: 2,
  qa_pass_rate_percent: 80,
  ui_pass_count: 4,
  ui_fail_count: 0,
  ui_pass_rate_percent: 100,
  gate_pass_count: 12,
  gate_fail_count: 2,
  gate_pass_rate_percent: 85.7,
  fails_24h: 1,
  clean_streak: 5,
  last_fail_ts: "2026-12-14T20:00:00Z",
  last_fail_role: "qa",
};
const fullMetrics = api.resolveOverviewTelemetryMetrics(fullPayload, refNow);

// 2. Explicit null rate vs omitted rate, negative clamping, float flooring, NaN fallback.
const partialPayload = {
  runs: [
    { role: "QA", status: "pass", ts: "2026-12-14T23:00:00Z" },
    { role: "UI-Grader", status: "error", ts: "2026-12-14T22:00:00Z" },
    { role: "DEV", status: "pass", ts: "2026-12-14T21:00:00Z", notes: "TKT-0301 cycle 1" },
    { role: "dev", status: "pass", ts: "2026-12-14T20:00:00Z", notes: "tkt-0301 cycle 2" },
    { role: "dev", status: "pass", ts: "2026-12-10T00:00:00Z", notes: "TKT-0299 cycle 1" },
  ],
  qa_pass_count: 2.9,
  qa_fail_count: -5,
  qa_pass_rate_percent: null,
  ui_pass_count: Number.NaN,
};
const partialMetrics = api.resolveOverviewTelemetryMetrics(partialPayload, refNow);

console.log(JSON.stringify({
  runsTouched,
  fullMetrics,
  partialMetrics,
  zeroRate: api.computePassRatePercent(0, 0),
  roundedRate: api.computePassRatePercent(2, 1),
}));
"""
    res = _run_node_harness(harness, [str(consts_path), str(kpis_path)])
    assert res["runsTouched"] is False, (
        "Lazy fallback violated: runs iterated despite complete API payload"
    )
    assert res["zeroRate"] is None
    assert res["roundedRate"] == 66.7

    pm = res["partialMetrics"]
    assert pm["qaPassCount"] == 2  # floored from 2.9
    assert pm["qaFailCount"] == 0  # clamped from -5
    assert pm["qaPassRatePercent"] is None  # explicit null preserved (not recomputed as 100)
    assert pm["uiPassCount"] == 0  # NaN fell back to runs scan
    assert pm["uiFailCount"] == 1  # "error" counted as fail
    assert pm["uiPassRatePercent"] == 0  # omitted -> computed from (0, 1)
    assert pm["gatePassCount"] == 2
    assert pm["gateFailCount"] == 1
    assert pm["gatePassRatePercent"] == 66.7
    assert pm["cleanStreak"] == 1  # first run pass, second run error
    assert pm["lastFailRole"] == "UI-Grader"
    assert pm["runs24h"] == 4
    assert pm["fails24h"] == 1
    assert pm["avgCycles"] == 1.5  # (2 + 1) / 2 tickets


def test_godel_probe4_inline_markdown_linear_time_and_state_isolation() -> None:
    """Runtime Node probe of markdown.js: emphasisState O(n) guard & cross-call isolation."""
    parser_path = JS_DIR / "markdown-parser.js"
    md_path = JS_DIR / "markdown.js"
    harness = r"""
const fs = require("fs");
const src = [process.argv[1], process.argv[2]]
  .map((p) => fs.readFileSync(p, "utf8"))
  .join("\n");

function makeNode(tag, text = "") {
  return {
    tagName: tag,
    className: "",
    textContent: text,
    attrs: {},
    children: [],
    appendChild(child) {
      if (child && child.tagName === "#fragment") {
        this.children.push(...child.children);
      } else if (child) {
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
}
const document = {
  createDocumentFragment: () => makeNode("#fragment"),
  createTextNode: (t) => ({ tagName: "#text", textContent: String(t) }),
};
function el(tag, className, text) {
  const n = makeNode(tag, text === undefined ? "" : String(text));
  if (className) n.className = className;
  return n;
}
function setCustomTooltip(node, tip) { node.attrs["data-tooltip"] = tip; }

const api = new Function(
  "document", "el", "setCustomTooltip",
  src +
    "\nreturn { renderInlineMarkdown, consumeInlineCodeSpan," +
    " consumeInlineMarkdownLink, consumeInlineEmphasis };"
)(document, el, setCustomTooltip);

// 1. Adversarial unmatched emphasis floods must stay linear-time.
const t0 = Date.now();
const floodBold = api.renderInlineMarkdown("**a ".repeat(3000));
const floodItalic = api.renderInlineMarkdown("*a ".repeat(3000));
const elapsedMs = Date.now() - t0;

// 2. Subsequent call MUST still parse bold and italic (no leaked emphasisState).
const afterFlood = api.renderInlineMarkdown("**ok** and *yes*");

// 3. Nested/interleaved constructs + whitespace-only code span + unsafe link rejection + file link.
const rich = api.renderInlineMarkdown(
  "**bold ` a ` `   ` [ext](https://example.com) *em*** " +
    "[xss](javascript:alert(1)) [f](file:///tmp/demo.py#L12) ****"
);

function serialize(node) {
  if (node.tagName === "#text") return node.textContent;
  return {
    tag: node.tagName,
    cls: node.className || undefined,
    href: node.href || undefined,
    rel: node.rel || undefined,
    tip: node.attrs && node.attrs["data-tooltip"] ? node.attrs["data-tooltip"] : undefined,
    text: node.children.length === 0 ? node.textContent : undefined,
    children: node.children.length > 0 ? node.children.map(serialize) : undefined,
  };
}

console.log(JSON.stringify({
  elapsedMs,
  floodBoldChildren: floodBold.children.length,
  floodItalicChildren: floodItalic.children.length,
  afterFlood: afterFlood.children.map(serialize),
  rich: rich.children.map(serialize),
}));
"""
    res = _run_node_harness(harness, [str(parser_path), str(md_path)])
    assert res["elapsedMs"] < 1500, f"Unmatched emphasis flood took too long: {res['elapsedMs']}ms"
    assert res["floodBoldChildren"] == 1
    assert res["floodItalicChildren"] == 1

    # Verify emphasisState did not leak across calls
    assert res["afterFlood"] == [
        {"tag": "strong", "children": ["ok"]},
        " and ",
        {"tag": "em", "children": ["yes"]},
    ]

    # Verify rich nested/interleaved output
    rich = res["rich"]
    assert rich[0]["tag"] == "strong"
    strong_children = rich[0]["children"]
    assert strong_children[0] == "bold "
    assert strong_children[1] == {"tag": "code", "cls": "md-inline-code", "text": "a"}
    assert strong_children[3] == {"tag": "code", "cls": "md-inline-code", "text": "   "}
    assert strong_children[5]["tag"] == "a"
    assert strong_children[5]["href"] == "https://example.com/"
    assert strong_children[5]["rel"] == "noopener noreferrer"
    assert strong_children[7] == {"tag": "em", "children": ["em"]}

    # Disallowed javascript: URL must remain plain text (zero <a> created for it)
    assert any(isinstance(c, str) and "[xss](javascript:alert(1))" in c for c in rich)
    # File link rendered as code chip with tooltip
    file_chips = [
        c for c in rich if isinstance(c, dict) and c.get("cls") == "md-inline-code md-file-link"
    ]
    assert len(file_chips) == 1
    assert file_chips[0]["tip"] == "/tmp/demo.py#L12"
    # 4 stars remain literal plain text
    assert any(isinstance(c, str) and "****" in c for c in rich)


def test_godel_probe5_ticket_estimator_and_project_modal_runtime_contracts() -> None:
    """Runtime Node probe of ticket-estimator.js and project-modal.js helper contracts."""
    est_path = JS_DIR / "ticket-estimator.js"
    modal_path = JS_DIR / "project-modal.js"

    harness = r"""
const fs = require("fs");
const estSrc = fs.readFileSync(process.argv[1], "utf8");
const modalSrc = fs.readFileSync(process.argv[2], "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, force) => {
      const on = force === undefined ? !set.has(c) : Boolean(force);
      if (on) set.add(c); else set.delete(c);
      return on;
    },
    contains: (c) => set.has(c),
    snapshot: () => Array.from(set).sort(),
  };
}
function makeEl(tag, className = "", text = "") {
  const listeners = {};
  const node = {
    tagName: tag,
    className,
    textContent: text === undefined ? "" : String(text),
    id: "",
    type: "",
    value: "",
    disabled: false,
    classList: makeClassList(className ? className.split(/\s+/).filter(Boolean) : []),
    attrs: {},
    children: [],
    focused: false,
    appendChild(c) { if (c) this.children.push(c); return c; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn) { listeners[ev] = fn; },
    trigger(ev) { if (listeners[ev]) return listeners[ev](); },
    focus() { this.focused = true; },
  };
  return node;
}
function replaceNodeChildren(parent, ...children) {
  parent.children = children.filter(Boolean);
}
function clearNode(parent) { parent.children = []; }

// --- Part A: ticket-estimator.js ---
const advisorEl = makeEl("div", "hidden");
const estState = {
  bossTickets: [],
  bossLaunchingTicketIds: new Set(),
  bossOvernightTicketIds: new Set(),
};
let mockRunStatus = null;
const estApi = new Function(
  "el", "replaceNodeChildren", "state", "els", "getEffectiveTicketRun",
  estSrc + "\nreturn { renderBossEffortAdvisor };"
)(
  makeEl,
  replaceNodeChildren,
  estState,
  { bossEffortAdvisor: advisorEl },
  () => (mockRunStatus ? { status: mockRunStatus } : null)
);

const baseEst = {
  complexity: "high",
  est_minutes_min: 30,
  est_minutes_max: 60,
  human_benefit: "high",
  recommend_overnight: true,
  recommendation_label: "Overnight recommended",
  recommendation_reason: "Long run",
  calibration_source: "telemetry",
  sample_count: 14,
};

// 1. Recommended overnight, idle -> shows button + is-nightly-rec
estApi.renderBossEffortAdvisor({
  id: "TKT-1", status: "open", overnight: false, estimate: baseEst,
});
const recBtn = advisorEl.children[1] && advisorEl.children[1].children[0];
const estCase1 = {
  classes: advisorEl.classList.snapshot(),
  btnId: recBtn && recBtn.id,
  btnText: recBtn && recBtn.textContent,
  btnDisabled: recBtn && recBtn.disabled,
};

// 2. Busy -> button disabled + "Moving…"
estState.bossOvernightTicketIds.add("TKT-1");
estApi.renderBossEffortAdvisor({
  id: "TKT-1", status: "open", overnight: false, estimate: baseEst,
});
const busyBtn = advisorEl.children[1] && advisorEl.children[1].children[0];
const estCase2 = {
  btnText: busyBtn && busyBtn.textContent,
  btnDisabled: busyBtn && busyBtn.disabled,
};
estState.bossOvernightTicketIds.clear();

// 3. Running -> no action button rendered
mockRunStatus = "running";
estApi.renderBossEffortAdvisor({
  id: "TKT-1", status: "open", overnight: false, estimate: baseEst,
});
const estCase3 = {
  childCount: advisorEl.children.length,
  hasNightly: advisorEl.classList.contains("is-nightly-rec"),
};
mockRunStatus = null;

// 4. Already overnight -> status chip, no is-nightly-rec
estApi.renderBossEffortAdvisor({ id: "TKT-1", status: "open", overnight: true, estimate: baseEst });
const statusChip = advisorEl.children[1] && advisorEl.children[1].children[0];
const estCase4 = {
  hasNightly: advisorEl.classList.contains("is-nightly-rec"),
  chipId: statusChip && statusChip.id,
};

// 5. Done ticket -> hidden & cleared
estApi.renderBossEffortAdvisor({
  id: "TKT-1", status: "done", overnight: false, estimate: baseEst,
});
const estCase5 = { classes: advisorEl.classList.snapshot(), childCount: advisorEl.children.length };

// --- Part B: project-modal.js ---
const archivedListEl = makeEl("div");
const archivedErrEl = makeEl("div");
const notices = [];
const fetchCalls = [];
let fetchMode = "restore_500";
let refreshAllCalls = 0;

async function mockFetch(url, opts) {
  fetchCalls.push({ url, method: opts && opts.method, body: opts && opts.body });
  if (url === "/api/projects/archived") {
    return { ok: true, status: 200, json: async () => ({ items: [] }) };
  }
  if (fetchMode === "restore_500") {
    return { ok: false, status: 500, json: async () => ({ detail: "disk full" }) };
  }
  if (fetchMode === "restore_502_nonjson") {
    return { ok: false, status: 502, json: async () => { throw new Error("bad json"); } };
  }
  if (fetchMode === "delete_400") {
    return { ok: false, status: 400, json: async () => ({ detail: "name mismatch" }) };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true }) };
}

const modalApi = new Function(
  "el", "clearNode", "els", "state", "fetch", "setNotice",
  "formatTimestamp", "formatBytes", "refreshAll",
  modalSrc +
    "\nreturn { renderArchivedProjectsList, restoreArchivedProject," +
    " permanentlyDeleteArchivedProject };"
)(
  makeEl,
  clearNode,
  { archivedProjectsList: archivedListEl, archivedProjectsError: archivedErrEl },
  { archivedProjectsCount: 0 },
  mockFetch,
  (target, msg, isErr) => { notices.push({ msg, isErr: Boolean(isErr) }); },
  (ts) => String(ts || ""),
  (b) => `${b}B`,
  () => { refreshAllCalls += 1; }
);

(async () => {
  // Empty state
  modalApi.renderArchivedProjectsList([]);
  const emptyText = archivedListEl.children[0] && archivedListEl.children[0].textContent;

  // Render card with special chars in name
  modalApi.renderArchivedProjectsList([{
    name: "my/proj #1",
    had_service: true,
    had_data_dir: true,
    archived_at: "2026-12-14T00:00:00Z",
    size_bytes: 2048,
    last_commit_sha: "abc1234",
    last_commit_subject: "init",
  }]);
  const card = archivedListEl.children[0];
  const restoreBtn = card.children[0].children[1].children[0];
  const delBtn = card.children[0].children[1].children[1];
  const confirmWrap = card.children[2];
  const input = confirmWrap.children[0];
  const confirmDelBtn = confirmWrap.children[1];
  const cancelDelBtn = confirmWrap.children[2];

  // Restore 500 -> recovers button & sets notice
  await modalApi.restoreArchivedProject("my/proj #1", restoreBtn);
  const afterRestore500 = {
    disabled: restoreBtn.disabled,
    text: restoreBtn.textContent,
    lastNotice: notices[notices.length - 1],
    lastUrl: fetchCalls[fetchCalls.length - 1].url,
  };

  // Restore 502 non-JSON -> recovers button with HTTP status message
  fetchMode = "restore_502_nonjson";
  await modalApi.restoreArchivedProject("my/proj #1", restoreBtn);
  const afterRestore502 = {
    disabled: restoreBtn.disabled,
    text: restoreBtn.textContent,
    lastNotice: notices[notices.length - 1],
  };

  // Delete confirmation gate + cancel reset
  delBtn.trigger("click");
  const openedConfirm = {
    hidden: confirmWrap.classList.contains("hidden"),
    focused: input.focused,
  };
  input.value = "my/proj";
  input.trigger("input");
  const partialDisabled = confirmDelBtn.disabled;
  input.value = "  my/proj #1  ";
  input.trigger("input");
  const exactEnabled = !confirmDelBtn.disabled;

  // Delete 400 -> recovers button & sets notice
  fetchMode = "delete_400";
  await modalApi.permanentlyDeleteArchivedProject("my/proj #1", input.value.trim(), confirmDelBtn);
  const afterDelete400 = {
    disabled: confirmDelBtn.disabled,
    text: confirmDelBtn.textContent,
    lastNotice: notices[notices.length - 1],
    lastUrl: fetchCalls[fetchCalls.length - 1].url,
  };

  // Cancel clears input, re-disables button, hides box
  cancelDelBtn.trigger("click");
  const afterCancel = {
    inputValue: input.value,
    disabled: confirmDelBtn.disabled,
    hidden: confirmWrap.classList.contains("hidden"),
  };

  // Restore 200 -> refreshes list + calls refreshAll
  fetchMode = "ok";
  await modalApi.restoreArchivedProject("my/proj #1", restoreBtn);

  console.log(JSON.stringify({
    estCase1, estCase2, estCase3, estCase4, estCase5,
    emptyText,
    afterRestore500,
    afterRestore502,
    openedConfirm,
    partialDisabled,
    exactEnabled,
    afterDelete400,
    afterCancel,
    refreshAllCalls,
    finalEmptyText: archivedListEl.children[0] && archivedListEl.children[0].textContent,
  }));
})();
"""
    res = _run_node_harness(harness, [str(est_path), str(modal_path)])

    assert res["estCase1"] == {
        "classes": ["is-nightly-rec"],
        "btnId": "boss-effort-advisor-overnight-btn",
        "btnText": "Move to Overnight",
        "btnDisabled": False,
    }
    assert res["estCase2"] == {"btnText": "Moving…", "btnDisabled": True}
    assert res["estCase3"] == {"childCount": 1, "hasNightly": True}
    assert res["estCase4"] == {"hasNightly": False, "chipId": "boss-effort-advisor-status"}
    assert res["estCase5"] == {"classes": ["hidden"], "childCount": 0}

    assert res["emptyText"] == "No archived workspace projects."
    assert res["afterRestore500"] == {
        "disabled": False,
        "text": "Restore",
        "lastNotice": {"msg": "disk full", "isErr": True},
        "lastUrl": "/api/projects/my%2Fproj%20%231/restore",
    }
    assert res["afterRestore502"] == {
        "disabled": False,
        "text": "Restore",
        "lastNotice": {"msg": "Restore failed (HTTP 502)", "isErr": True},
    }
    assert res["openedConfirm"] == {"hidden": False, "focused": True}
    assert res["partialDisabled"] is True
    assert res["exactEnabled"] is True
    assert res["afterDelete400"] == {
        "disabled": False,
        "text": "Confirm Permanent Delete",
        "lastNotice": {"msg": "name mismatch", "isErr": True},
        "lastUrl": "/api/projects/my%2Fproj%20%231/archive",
    }
    assert res["afterCancel"] == {"inputValue": "", "disabled": True, "hidden": True}
    assert res["refreshAllCalls"] == 1
    assert res["finalEmptyText"] == "No archived workspace projects."
