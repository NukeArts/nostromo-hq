"""QA GÖDEL Check adversarial regression tests for TKT-0026 Boss merge conflict banner."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.crew import (
    MAX_FAILURE_REASON_CHARS,
    CrewManager,
    _merge_memory_and_state_run,
    _sanitize_failure_reason,
    _TrackedCrewRun,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _run_node_harness(app_js: str, harness_js: str) -> subprocess.CompletedProcess[str]:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for QA frontend adversarial probes"
    return subprocess.run(
        [node_bin, "-e", harness_js],
        input=app_js,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 1 & 2: Stale Failure Bleed, UI Rebase Merge & Re-Run Isolation
# ---------------------------------------------------------------------------


def test_qa_godel_ui_launched_rebase_conflict_merge_and_rerun_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe 1 & 2: UI-launched rebase conflict retains stage/reason; reruns never bleed."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    conflict_reason = (
        "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews "
        "(TKT-0016)): 2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), "
        "48 line(s)) — 10 hunk(s), 668 line(s) total; aborted so you can review."
    )

    # Mixed-case whitespace current_stage in state JSON must still trigger MERGE-CONFLICT preference
    mem_failed = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=7777,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:10:00+01:00",
        exit_code=2,
        current_stage="UI-GRADER-C1",
        friction_summary="Aborted: UI-GRADER-C1 exited with code 2",
        failure_reason=None,
        source="ui",
    )
    state_conflict_ws = CrewRunInfo(
        ticket_id=26,
        ticket_key="TKT-0026",
        project="nostromo-hq",
        status="failed",
        pid=7777,
        started_at="2026-12-10T03:00:00+01:00",
        finished_at="2026-12-10T03:10:00+01:00",
        exit_code=2,
        current_stage="  merge-conflict  ",
        friction_summary="Aborted: MERGE-CONFLICT exited with code 2",
        failure_reason=conflict_reason,
        source="ui",
    )
    merged = _merge_memory_and_state_run(mem_failed, state_conflict_ws)
    assert merged.current_stage == "  merge-conflict  "
    assert merged.failure_reason == conflict_reason

    # State succeeded + mem failed must NOT copy any stale state failure_reason
    state_stale_succeeded = state_conflict_ws.model_copy(
        update={"status": "succeeded", "failure_reason": "Should never leak from succeeded state"}
    )
    merged_mismatch = _merge_memory_and_state_run(mem_failed, state_stale_succeeded)
    assert merged_mismatch.failure_reason is None

    # End-to-end CrewManager.list_runs() with in-memory tracked run + persistent state JSON
    log_path = tmp_path / "TKT-0026.log"
    log_path.write_text(
        "[2026-12-10 03:00:00] === Cycle 1: UI-Grader ===\n",
        encoding="utf-8",
    )
    (state_dir / "TKT-0026.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0026",
                "project": "nostromo-hq",
                "status": "failed",
                "pid": 7777,
                "source": "ui",
                "current_stage": "MERGE-CONFLICT",
                "exit_code": 2,
                "started_at": "2026-12-10T03:00:00+01:00",
                "finished_at": "2026-12-10T03:10:00+01:00",
                "failure_reason": conflict_reason,
            }
        ),
        encoding="utf-8",
    )

    exited_proc = MagicMock()
    exited_proc.pid = 7777
    exited_proc.poll.return_value = 2

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
    )
    manager = CrewManager(settings, proc_root=proc_root)
    manager._runs.append(
        _TrackedCrewRun(
            ticket_id=26,
            ticket_key="TKT-0026",
            project="nostromo-hq",
            started_at="2026-12-10T03:00:00+01:00",
            skip_ui=False,
            log_path=log_path,
            command="nostromo-crew --ticket TKT-0026",
            process=exited_proc,
            max_cycles=3,
            crew_id="Crew 1",
            source="ui",
            ui_port=18082,
            title="Test",
            branch="feat/TKT-0026",
        )
    )

    payload = manager.list_runs()
    assert len(payload.runs) == 1
    assert payload.runs[0].status == "failed"
    assert payload.runs[0].current_stage == "MERGE-CONFLICT"
    assert payload.runs[0].failure_reason == conflict_reason

    # Now launch a fresh running rerun in memory while old failed JSON is still on disk
    live_pid = os.getpid()
    live_proc = MagicMock()
    live_proc.pid = live_pid
    live_proc.poll.return_value = None
    manager._runs.insert(
        0,
        _TrackedCrewRun(
            ticket_id=26,
            ticket_key="TKT-0026",
            project="nostromo-hq",
            started_at="2026-12-10T03:20:00+01:00",
            skip_ui=False,
            log_path=log_path,
            command="nostromo-crew --ticket TKT-0026",
            process=live_proc,
            max_cycles=3,
            crew_id="Crew 1",
            source="ui",
            ui_port=18082,
            title="Test",
            branch="feat/TKT-0026",
        ),
    )

    rerun_payload = manager.list_runs()
    # Active running run must be ordered first and carry failure_reason=None
    assert rerun_payload.runs[0].status == "running"
    assert rerun_payload.runs[0].pid == live_pid
    assert rerun_payload.runs[0].failure_reason is None

    # API parity check: /api/crew & /api/dashboard must not leak failure_reason on running/succeeded
    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _s: MetricsPayload(status="ok", source="test"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="test"),
    )
    (state_dir / "TKT-0099.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0099",
                "project": "nostromo-hq",
                "status": "succeeded",
                "current_stage": "DONE",
                "exit_code": 0,
                "started_at": "2026-12-10T01:00:00+01:00",
                "finished_at": "2026-12-10T01:30:00+01:00",
                "failure_reason": "Stale conflict on shipped ticket",
            }
        ),
        encoding="utf-8",
    )
    client = TestClient(create_app(settings))
    api_crew = {r["ticket_key"]: r for r in client.get("/api/crew").json()["runs"]}
    api_dash = {r["ticket_key"]: r for r in client.get("/api/dashboard").json()["crew"]["runs"]}
    assert api_crew["TKT-0099"]["failure_reason"] is None
    assert api_dash["TKT-0099"]["failure_reason"] is None


# ---------------------------------------------------------------------------
# GÖDEL Probe 4 (Backend): Unicode, Control Characters & Oversized Sanitization
# ---------------------------------------------------------------------------


def test_qa_godel_sanitize_failure_reason_unicode_and_control_edge_cases() -> None:
    """Probe 4 (Backend): Unicode separators, C0/DEL control chars, NBSP & 50KB cap."""
    raw = (
        "Conflict\u2028in\u2029src/nostromo_hq/__init__.py\u00a0"
        "\x00\x01\x02\x08\x0b\x0c\x0e\x1f\x7f"
        "with emoji 🚨 and `VIRTUAL_ENV=/tmp/a`"
    )
    sanitized = _sanitize_failure_reason(raw)
    assert sanitized == (
        "Conflict in src/nostromo_hq/__init__.py with emoji 🚨 and `VIRTUAL_ENV=/tmp/a`"
    )

    # Boundary: 1001 chars with trailing spaces around cut point
    padded = ("a" * 995) + "     " + ("b" * 20)
    capped = _sanitize_failure_reason(padded)
    assert capped is not None
    assert len(capped) <= MAX_FAILURE_REASON_CHARS
    assert capped.endswith("…")
    assert not capped.endswith(" …")

    # 50KB pathological input
    huge = ("x" * 100 + "\n\t\x00") * 500
    capped_huge = _sanitize_failure_reason(huge)
    assert capped_huge is not None
    assert len(capped_huge) == MAX_FAILURE_REASON_CHARS
    assert capped_huge.endswith("…")


# ---------------------------------------------------------------------------
# GÖDEL Probe 3 & 4 (Frontend): Dunder Filename Corruption & Boilerplate Skip
# ---------------------------------------------------------------------------


def test_qa_godel_comment_fallback_preserves_python_dunder_filenames(tmp_path: Path) -> None:
    """GÖDEL Defect Probe: Fallback comment parser must NOT corrupt __init__.py -> init.py."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    app_js = client.get("/static/app.js?v=20").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

const start = js.indexOf("const MERGE_CONFLICT_COMMENT_RE =");
const end = js.indexOf("function clearFallbackFrictionToggles(", start);
assert.ok(start !== -1 && end !== -1, "Could not locate fallback helpers");

const mod = { exports: {} };
vm.runInNewContext(
  `const MAX_FRICTION_FALLBACK_CHARS = 1000;\n${js.slice(start, end)}\n` +
    `module.exports = { cleanMergeConflictCommentLine, extractMergeConflictFallbackFromContext };`,
  { module: mod, exports: mod.exports }
);
const { extractMergeConflictFallbackFromContext } = mod.exports;

const detail = {
  id: 99,
  ticket_key: "TKT-0099",
  context: [
    {
      id: 1,
      role: "boss",
      kind: "comment",
      content:
        "**Merge conflict needs your review on `feat/TKT-0099-dunder`:**\n\n" +
        "- **Non-tiny merge conflict** (3 file(s) (src/nostromo_hq/__init__.py, " +
        "src/nostromo_hq/collectors/__init__.py, src/nostromo_hq/__main__.py), " +
        "backticked `__init__.py` and `tests/test__foo__bar.py`, 5 hunk(s)); aborted.\n" +
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready to re-run cleanly on top of latest `main`.",
    },
  ],
};

const extracted = extractMergeConflictFallbackFromContext(detail);
assert.ok(
  extracted.includes("src/nostromo_hq/__init__.py"),
  `Expected src/nostromo_hq/__init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("src/nostromo_hq/collectors/__init__.py"),
  `Expected src/nostromo_hq/collectors/__init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("src/nostromo_hq/__main__.py"),
  `Expected src/nostromo_hq/__main__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("`__init__.py`"),
  `Expected backticked __init__.py to stay intact, got: ${extracted}`
);
assert.ok(
  extracted.includes("`tests/test__foo__bar.py`"),
  `Expected tests/test__foo__bar.py to stay intact, got: ${extracted}`
);
assert.ok(!extracted.includes("**"), `Bold markers must be stripped: ${extracted}`);
console.log("DUNDER_FILENAMES_PRESERVED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Dunder filename regression failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "DUNDER_FILENAMES_PRESERVED" in result.stdout


def test_qa_godel_fallback_role_spoofing_boilerplate_skip_xss_and_redos(tmp_path: Path) -> None:
    """Probes 3, 4 & 5: Role/kind spoofing, boilerplate-only skip, XSS in comments, ReDoS."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    app_js = client.get("/static/app.js?v=20").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

const btStart = js.indexOf("function indexBacktickRuns(");
const btEnd = js.indexOf("function findClosingBold(", btStart);
const frStart = js.indexOf("const BOSS_FRICTION_CLAMP_CHARS =");
const frEnd = js.indexOf("function clearFallbackFrictionToggles(", frStart);
assert.ok(btStart !== -1 && btEnd !== -1 && frStart !== -1 && frEnd !== -1);

function el(tag, className, text) {
  return { tagName: tag.toUpperCase(), className, textContent: String(text ?? "") };
}
const document = {
  createDocumentFragment() {
    return { children: [], appendChild(c) { this.children.push(c); return c; } };
  },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
};

const mod = { exports: {} };
vm.runInNewContext(
  js.slice(btStart, btEnd) + "\n" +
    "const RUN_NOTE_TICKET_RE = /^TKT-\\d+$/;\n" +
    "const RUN_NOTE_SHA_RE = " +
    "/^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;\n" +
    js.slice(frStart, frEnd) + "\n" +
    "module.exports = { renderBossFrictionTokens, " +
    "extractMergeConflictFallbackFromContext, MERGE_CONFLICT_BOILERPLATE_RE };",
  { module: mod, exports: mod.exports, el, document }
);

const {
  renderBossFrictionTokens,
  extractMergeConflictFallbackFromContext,
  MERGE_CONFLICT_BOILERPLATE_RE,
} = mod.exports;

// 1. Newest boss comment is boilerplate-only; must skip it and pick prior substantive boss comment
//    while ignoring dev/qa/user/system and non-comment kinds (status_change, note)
const detailBoilerplateSkip = {
  id: 50,
  context: [
    {
      role: "BOSS ",
      kind: " COMMENT",
      content:
        "**Merge conflict needs your review on `feat/TKT-0050`:**\n" +
        "- Non-tiny merge conflict in crew.py (4 hunks, 120 lines); aborted.\n" +
        "- `main` was left completely untouched (`git rebase --abort`).",
    },
    {
      role: "boss",
      kind: "comment",
      content:
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready to re-run cleanly.",
    },
    {
      role: "boss",
      kind: "status_change",
      content: "Merge conflict status_change event must be ignored",
    },
    {
      role: "dev",
      kind: "comment",
      content: "Dev comment about merge conflict in decoy_dev.py must be ignored",
    },
    {
      role: "qa",
      kind: "comment",
      content: "QA comment about merge conflict in decoy_qa.py must be ignored",
    },
    {
      role: "user",
      kind: "comment",
      content: "User comment about merge conflict in decoy_user.py must be ignored",
    },
  ],
};
const picked = extractMergeConflictFallbackFromContext(detailBoilerplateSkip);
assert.ok(picked.includes("crew.py"), `Expected prior substantive boss comment, got: ${picked}`);
assert.ok(!picked.includes("decoy_"), `Must ignore non-boss roles: ${picked}`);
assert.ok(!picked.includes("status_change"), `Must ignore non-comment kinds: ${picked}`);

// 2. Heading-only boss conflict comment falls back cleanly to heading (without trailing colon)
const detailHeadingOnly = {
  id: 51,
  context: [
    {
      role: "boss",
      kind: "comment",
      content:
        "**Merge conflict needs your review on `feat/TKT-0051`:**\n" +
        "- `main` was left completely untouched (`git rebase --abort`).\n" +
        "- Reopen the ticket when ready.",
    },
  ],
};
const headingPicked = extractMergeConflictFallbackFromContext(detailHeadingOnly);
assert.strictEqual(headingPicked, "Merge conflict needs your review on `feat/TKT-0051`");

// 3. Oversized 50KB comment is capped at 1000 chars ending with ellipsis
const detailHuge = {
  id: 52,
  context: [
    {
      role: "boss",
      kind: "comment",
      content: "- Non-tiny merge conflict: " + "z".repeat(50000),
    },
  ],
};
const hugePicked = extractMergeConflictFallbackFromContext(detailHuge);
assert.strictEqual(hugePicked.length, 1000);
assert.ok(hugePicked.endsWith("…"));

// 4. XSS in fallback comment + truncated backtick + double backticks + blocked SHA prefixes
const xssComment = extractMergeConflictFallbackFromContext({
  id: 53,
  context: [
    {
      role: "boss",
      kind: "comment",
      content:
        "- Non-tiny merge conflict with <img src=x onerror=alert(1)> <svg onload=alert(2)> " +
        "and ``code with ` tick`` and #1a2b3c4 /1a2b3c4 foo-1a2b3c4 " +
        "foo_1a2b3c4 9085869 abcdefa 2283e07 " +
        "and truncated `VIRTUAL_ENV=/home/agent/foo.py…",
    },
  ],
});
const frag = renderBossFrictionTokens(xssComment);
const codeNodes = frag.children.filter((n) => n.tagName === "CODE");
assert.strictEqual(
  frag.children.some((n) => n.tagName === "IMG" || n.tagName === "SVG" || n.tagName === "SCRIPT"),
  false
);
const shaChips = codeNodes
  .filter((n) => n.className.includes("note-token-sha"))
  .map((n) => n.textContent);
assert.deepStrictEqual(shaChips, ["2283e07"]);
assert.ok(
  codeNodes.some((n) => n.textContent === "code with ` tick"),
  "Double backtick span must be preserved"
);
assert.ok(
  codeNodes.some((n) => n.textContent === "VIRTUAL_ENV=/home/agent/foo.py"),
  "Unbalanced trailing backtick must not suppress subsequent path chip"
);

// 5. ReDoS resistance on 50KB adversarial strings (< 250ms)
const t0 = Date.now();
renderBossFrictionTokens("a".repeat(50000) + ".py " + "git rebase" + " --flag".repeat(4000));
renderBossFrictionTokens("src/" + "a/".repeat(20000) + "!");
renderBossFrictionTokens("`".repeat(10000) + "app.js");
MERGE_CONFLICT_BOILERPLATE_RE.test("main " + "a".repeat(50000) + "x");
const elapsedMs = Date.now() - t0;
assert.ok(elapsedMs < 250, `Expected linear-time tokenization, took ${elapsedMs}ms`);

console.log("ALL_GODEL_FALLBACK_XSS_REDOS_PROBES_PASSED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Fallback/XSS/ReDoS probe failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_GODEL_FALLBACK_XSS_REDOS_PROBES_PASSED" in result.stdout


# ---------------------------------------------------------------------------
# GÖDEL Probe 5: Poll Persistence, Identical-Text Ticket Isolation & Reopen Clear
# ---------------------------------------------------------------------------


def test_qa_godel_poll_persistence_same_text_isolation_and_reopen_suppression(
    tmp_path: Path,
) -> None:
    """Probe 1 & 5: Same-text tickets isolate expand state; reopened tickets suppress stale fail."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    app_js = client.get("/static/app.js?v=20").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let nativeTitleAssignments = 0;

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get title() { return attrs.get("title") || ""; },
    set title(v) { nativeTitleAssignments += 1; attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        child.parentElement = this;
        this.children.push(child);
      }
      return child;
    },
    setAttribute(k, v) {
      if (k === "title") nativeTitleAssignments += 1;
      attrs.set(k, String(v));
      if (k === "id") this.id = String(v);
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt.type) || []) fn(evt);
    },
    click() {
      if (this.disabled) return;
      this.dispatchEvent({ type: "click", target: this, preventDefault() {} });
    },
    focus() {},
    closest() { return null; },
    getBoundingClientRect() {
      return { top: 60, left: 100, bottom: 90, right: 260, width: 160, height: 30 };
    },
  };
}

function walkNodes(root, acc = []) {
  if (!root) return acc;
  acc.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) walkNodes(c, acc);
  }
  return acc;
}

const byId = new Map();
function getOrCreateById(id) {
  if (!byId.has(id)) {
    const tag = id.endsWith("-btn") ? "button" : id.endsWith("-input") ? "textarea" : "div";
    byId.set(id, createElementMock(tag, id));
  }
  return byId.get(id);
}

const tabBtns = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const btn = createElementMock("button", `tab-${tab}`);
  btn.dataset.tab = tab;
  byId.set(btn.id, btn);
  return btn;
});
const tabPanels = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((tab) => {
  const panel = createElementMock("section", `panel-tab-${tab}`);
  byId.set(panel.id, panel);
  return panel;
});

const documentMock = {
  body: createElementMock("body"),
  documentElement: { clientWidth: 1440, clientHeight: 900, scrollWidth: 1440 },
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const c of child.children) this.children.push(c);
          child.children = [];
          return child;
        }
        if (child) this.children.push(child);
        return child;
      },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn") return tabBtns;
    if (sel === ".tab-panel") return tabPanels;
    return [];
  },
  querySelector() { return null; },
  addEventListener() {},
};

const sharedLongReason =
  "Non-tiny merge conflict against main (2283e07 feat: show active parallel crews (TKT-0016)): " +
  "2 file(s): app.js (8 hunk(s), 620 line(s)), index.html (2 hunk(s), 48 line(s)) — " +
  "10 hunk(s), 668 line(s) total; aborted so you can review.";

const ticketsById = {
  "50": {
    id: 50,
    ticket_key: "TKT-0050",
    project: "nostromo-hq",
    type: "feature",
    title: "Ticket A same reason",
    description: "A",
    status: "in_progress",
    branch: "feat/TKT-0050",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [],
  },
  "51": {
    id: 51,
    ticket_key: "TKT-0051",
    project: "nostromo-hq",
    type: "feature",
    title: "Ticket B identical reason",
    description: "B",
    status: "in_progress",
    branch: "feat/TKT-0051",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T01:05:00+01:00",
    context: [],
  },
  "52": {
    id: 52,
    ticket_key: "TKT-0052",
    project: "nostromo-hq",
    type: "feature",
    title: "Reopened ticket after stale conflict",
    description: "C",
    status: "open",
    branch: "feat/TKT-0052",
    created_at: "2026-12-10T01:00:00+01:00",
    updated_at: "2026-12-10T02:00:00+01:00",
    context: [
      {
        id: 300,
        ticket_id: 52,
        role: "boss",
        kind: "comment",
        content: "**Merge conflict needs your review:**\n- Non-tiny merge conflict in app.js",
        created_at: "2026-12-10T01:10:00+01:00",
      },
    ],
  },
};

const crewRuns = [
  {
    ticket_id: 50,
    ticket_key: "TKT-0050",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 51,
    ticket_key: "TKT-0051",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
  {
    ticket_id: 52,
    ticket_key: "TKT-0052",
    project: "nostromo-hq",
    status: "failed",
    exit_code: 2,
    started_at: "2026-12-10T01:00:00+01:00",
    finished_at: "2026-12-10T01:10:00+01:00",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Aborted: MERGE-CONFLICT exited with code 2",
    failure_reason: sharedLongReason,
    stage_history: [],
    active_roles: [],
  },
];

async function fetchMock(url) {
  const path = String(url);
  if (path.startsWith("/api/dashboard")) {
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          generated_at: "2026-12-10T03:15:00+01:00",
          git_commit: "9085869",
          metrics: { status: "ok", source: "test" },
          workspaces: { status: "ok", workspace_dir: "/tmp", projects: [] },
          telemetry: { status: "ok", telemetry_file: "/tmp/runs.jsonl", runs: [] },
          workloads: { status: "ok", user: "agent", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: {
            status: "ok",
            source: "test",
            total: 3,
            by_status: { in_progress: 2, open: 1 },
            projects: ["nostromo-hq"],
            tickets: Object.values(ticketsById).map(({ context, ...summary }) => summary),
          },
          crew: {
            status: "ok",
            active_projects: ["nostromo-hq"],
            max_concurrent_crews: 2,
            runs: crewRuns,
          },
        };
      },
    };
  }
  const m = /^\/api\/tickets\/(\d+)$/.exec(path);
  if (m && ticketsById[m[1]]) {
    return { ok: true, status: 200, async json() { return ticketsById[m[1]]; } };
  }
  return { ok: true, status: 200, async json() { return {}; } };
}

const sandbox = {
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    scrollY: 0,
    location: { hash: "#boss", pathname: "/", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    setTimeout,
    clearTimeout,
    setInterval() { return 1; },
    clearInterval() {},
    requestAnimationFrame(fn) { fn(); },
    matchMedia() { return { matches: false, addEventListener() {} }; },
    getSelection() { return { isCollapsed: true }; },
  },
  document: documentMock,
  fetch: fetchMock,
  console,
  setTimeout,
  clearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  requestAnimationFrame(fn) { fn(); },
  URLSearchParams,
  AbortController,
};
sandbox.window.document = documentMock;
sandbox.globalThis = sandbox;

async function flush() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

function findTicketButtonByKey(ticketList, key) {
  return walkNodes(ticketList).find((n) => n.tagName === "BUTTON" && n.textContent.includes(key));
}

(async () => {
  vm.runInNewContext(js, sandbox, { filename: "app.js" });
  await flush();

  const ticketList = getOrCreateById("boss-ticket-list");
  const friction = getOrCreateById("boss-crew-friction");
  const frictionText = getOrCreateById("boss-crew-friction-text");
  const frictionActions = getOrCreateById("boss-crew-friction-actions");
  const refreshBtn = getOrCreateById("refresh-btn");

  // Expand TKT-0050 and poll refresh
  findTicketButtonByKey(ticketList, "TKT-0050").click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);
  frictionActions.children[0].click();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  refreshBtn.click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), false);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "true");

  // Switch to TKT-0051 with IDENTICAL long text -> MUST start collapsed
  findTicketButtonByKey(ticketList, "TKT-0051").click();
  await flush();
  assert.strictEqual(frictionText.classList.contains("is-clamped-2"), true);
  assert.strictEqual(frictionActions.children[0].getAttribute("aria-expanded"), "false");
  assert.strictEqual(frictionActions.children[0].textContent, "Show more");

  // Switch to TKT-0052 (reopened after stale failure) -> banner MUST be hidden with 0 toggles
  findTicketButtonByKey(ticketList, "TKT-0052").click();
  await flush();
  assert.strictEqual(friction.classList.contains("hidden"), true);
  assert.strictEqual(friction.getAttribute("role"), "status");
  assert.strictEqual(frictionActions.children.length, 0);

  assert.strictEqual(innerHtmlAssignments, 0);
  assert.strictEqual(nativeTitleAssignments, 0);
  console.log("ALL_POLL_ISOLATION_AND_REOPEN_PROBES_PASSED");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Poll/isolation probe failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_POLL_ISOLATION_AND_REOPEN_PROBES_PASSED" in result.stdout


# ---------------------------------------------------------------------------
# GÖDEL Probe 6: Chip Inline Display, Focus-Visible Contrast & Mobile 390x844 Rules
# ---------------------------------------------------------------------------


def test_qa_godel_css_chip_inline_focus_contrast_and_mobile_wrap_rules(tmp_path: Path) -> None:
    """Probe 6: Inline code chips, focus-visible WCAG AA >= 4.5:1 & 390x844 wrap/tap targets."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    css = client.get("/static/styles.css?v=20").text

    # Inline code chip wrap rules prevent horizontal overflow on long unspaced VIRTUAL_ENV paths
    code_rule = re.search(r"\.crew-friction\s+\.md-inline-code\s*\{([^}]+)\}", css)
    assert code_rule is not None
    assert "overflow-wrap: anywhere;" in code_rule.group(1)
    assert "word-break: break-word;" in code_rule.group(1)

    # Focus-visible indicator contrast against both danger (#3b131b) and warn (#36290c) surfaces
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    assert _contrast_ratio(palette["--accent"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--accent"], palette["--warn-bg"]) >= 4.5

    # Mobile (@media (max-width: 640px)) vertical stacking, full body width, >=34px toggle height
    mobile_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{([\s\S]+)$", css)
    assert mobile_match is not None
    mobile_css = mobile_match.group(1)
    assert re.search(r"\.crew-friction\s*\{[^}]*flex-direction:\s*column;", mobile_css)
    assert re.search(r"\.crew-friction-body\s*\{[^}]*flex:\s*0\s+1\s+auto;", mobile_css)
    assert re.search(r"\.crew-friction-body\s*\{[^}]*width:\s*100%;", mobile_css)
    assert re.search(
        r"\.crew-friction\s+\.btn-text-toggle\s*\{[^}]*min-height:\s*34px;",
        mobile_css,
    )


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 7: Stale-PID Transition, Symlink Escape & Exact Cap
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_stale_pid_transition_symlink_escape_and_exact_cap(
    tmp_path: Path,
) -> None:
    """Cycle 2 Probe 7: Dead-PID transition keeps sanitized reason; live PID & symlink blocked."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    # Create a live PID directory in proc_root matching current process with nostromo-crew cmdline
    live_pid = os.getpid()
    (proc_root / str(live_pid)).mkdir()
    (proc_root / str(live_pid) / "stat").write_text(
        f"{live_pid} (nostromo-crew) S 1 1 1 0\n", encoding="utf-8"
    )
    (proc_root / str(live_pid) / "cmdline").write_bytes(
        b"python3\x00/home/agent/.local/bin/nostromo-crew\x00--ticket\x00TKT-0210\x00"
    )

    # 1. Dead-PID "running" JSON transitions to "failed" and preserves sanitized failure_reason
    exact_1000 = "x" * MAX_FAILURE_REASON_CHARS
    (state_dir / "TKT-0201.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0201",
                "project": "nostromo-hq",
                "status": "running",
                "pid": 99999999,
                "current_stage": "MERGE-CONFLICT",
                "started_at": "2026-12-10T01:00:00+01:00",
                "failure_reason": exact_1000,
            }
        ),
        encoding="utf-8",
    )

    # 2. Dead-PID "running" JSON with non-string failure_reason safely yields None
    for idx, bad_val in enumerate((True, 42, ["a"], {"err": "x"}, "   \x00\t\n  "), start=2):
        (state_dir / f"TKT-020{idx}.json").write_text(
            json.dumps(
                {
                    "ticket_key": f"TKT-020{idx}",
                    "project": "nostromo-hq",
                    "status": "running",
                    "pid": 99999999,
                    "current_stage": "MERGE-CONFLICT",
                    "started_at": "2026-12-10T01:00:00+01:00",
                    "failure_reason": bad_val,
                }
            ),
            encoding="utf-8",
        )

    # 3. Live-PID "running" JSON with stale failure_reason MUST force failure_reason=None
    (state_dir / "TKT-0210.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0210",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "current_stage": "DEV-C1",
                "started_at": "2026-12-10T02:00:00+01:00",
                "failure_reason": "Stale conflict must never surface while running",
            }
        ),
        encoding="utf-8",
    )

    # 4. Symlink escaping crew-state directory MUST be skipped
    escaped_file = outside_dir / "TKT-0299.json"
    escaped_file.write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0299",
                "project": "nostromo-hq",
                "status": "failed",
                "current_stage": "MERGE-CONFLICT",
                "failure_reason": "Escaped symlink secret",
            }
        ),
        encoding="utf-8",
    )
    (state_dir / "TKT-0299.json").symlink_to(escaped_file)

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=state_dir,
    )
    manager = CrewManager(settings, proc_root=proc_root)
    runs = {r.ticket_key: r for r in manager._read_state_files()}

    assert runs["TKT-0201"].status == "failed"
    assert runs["TKT-0201"].failure_reason == exact_1000
    assert len(runs["TKT-0201"].failure_reason) == MAX_FAILURE_REASON_CHARS

    for idx in range(2, 7):
        key = f"TKT-020{idx}"
        assert runs[key].status == "failed"
        assert runs[key].failure_reason is None

    assert runs["TKT-0210"].status == "running"
    assert runs["TKT-0210"].failure_reason is None

    assert "TKT-0299" not in runs


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 8: Label Precedence, Exact Clamp Boundary & Legacy DOM
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_label_precedence_clamp_boundary_and_legacy_dom_idempotency(
    tmp_path: Path,
) -> None:
    """Cycle 2 Probe 8: Label precedence paradoxes, 150/151 boundary, hash change & legacy DOM."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    app_js = client.get("/static/app.js?v=20").text

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const js = fs.readFileSync(0, "utf8");

function makeEl(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    type: "",
    children: [],
    _text: "",
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const c of String(v || "").split(/\s+/).filter(Boolean)) classes.add(c);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) { this._text = String(v ?? ""); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) this.children.push(child);
      return child;
    },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i !== -1) this.children.splice(i, 1);
      return child;
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    classList: {
      contains(c) { return classes.has(c); },
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    click() {
      for (const fn of listeners.get("click") || []) fn({ type: "click" });
    },
  };
}

const btStart = js.indexOf("function indexBacktickRuns(");
const btEnd = js.indexOf("function findClosingBold(", btStart);
const hashStart = js.indexOf("function shortHash(");
const hashEnd = js.indexOf("function buildRunSignature(", hashStart);
const frStart = js.indexOf("const BOSS_FRICTION_CLAMP_CHARS =");
const frEnd = js.indexOf("function syncBossCrewNotice(", frStart);
assert.ok(btStart !== -1 && btEnd !== -1 && hashStart !== -1 && hashEnd !== -1);
assert.ok(frStart !== -1 && frEnd !== -1);

const els = {
  bossCrewFriction: makeEl("div", "boss-crew-friction"),
  bossCrewFrictionLabel: makeEl("span", "boss-crew-friction-label"),
  bossCrewFrictionText: makeEl("span", "boss-crew-friction-text"),
  bossCrewFrictionActions: null, // Intentionally omit to test legacy DOM fallback path!
};

const documentMock = {
  getElementById() { return null; },
  createTextNode(t) { return { nodeType: 3, textContent: String(t ?? "") }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
};

function el(tag, className, text) {
  const node = makeEl(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  node._text = "";
}

const state = { expandedNotes: new Set() };
const mod = { exports: {} };
vm.runInNewContext(
  "const MAX_EXPANDED_NOTES = 200;\n" +
    "const RUN_NOTE_TICKET_RE = /^TKT-\\d+$/;\n" +
    "const RUN_NOTE_SHA_RE = " +
    "/^(?=[0-9a-f]{7}$)(?=[0-9a-f]{0,6}[0-9])(?=[0-9a-f]{0,6}[a-f])[0-9a-f]{7}$/;\n" +
    js.slice(btStart, btEnd) + "\n" +
    js.slice(hashStart, hashEnd) + "\n" +
    js.slice(frStart, frEnd) + "\n" +
    "module.exports = { renderBossCrewFriction, " +
    "renderBossFrictionTokens, cleanMergeConflictCommentLine };",
  { module: mod, exports: mod.exports, els, document: documentMock, el, clearNode, state }
);

const {
  renderBossCrewFriction,
  renderBossFrictionTokens,
  cleanMergeConflictCommentLine,
} = mod.exports;

// 1. Non-MERGE-CONFLICT stage + merge conflict text in failure_reason -> "✕ Merge Conflict"
renderBossCrewFriction(
  {
    ticket_key: "TKT-0301",
    status: "failed",
    current_stage: "DEV-C2",
    friction_summary: "Escalated: max cycles",
    failure_reason:
      "Non-tiny merge conflict against main (2283e07) in src/nostromo_hq/__init__.py.",
  },
  null
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Merge Conflict");
assert.strictEqual(els.bossCrewFriction.getAttribute("role"), "alert");
const initChips = els.bossCrewFrictionText.children
  .filter((n) => n.tagName === "CODE")
  .map((n) => n.textContent);
assert.ok(
  initChips.includes("src/nostromo_hq/__init__.py"),
  `Expected clean path without dot: ${initChips}`
);
assert.ok(
  !initChips.includes("src/nostromo_hq/__init__.py."),
  "Trailing dot must be stripped from chip"
);

// 2. Non-conflict Escalated failure with non-conflict failure_reason -> "✕ Escalated"
renderBossCrewFriction(
  {
    ticket_key: "TKT-0302",
    status: "failed",
    current_stage: "DEV-C3",
    friction_summary: "Escalated: QA failed 3 cycles",
    failure_reason: "Post-check lint failure in src/nostromo_hq/models.py",
  },
  null
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Escalated");
assert.strictEqual(
  els.bossCrewFrictionText.textContent,
  "Post-check lint failure in src/nostromo_hq/models.py"
);

// 3. Lowercase opaque friction_summary on MERGE-CONFLICT with empty context -> default fallback
renderBossCrewFriction(
  {
    ticket_key: "TKT-0303",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "aborted: merge-conflict exited with code 2",
    failure_reason: null,
  },
  { id: 303, ticket_key: "TKT-0303", context: [] }
);
assert.strictEqual(els.bossCrewFrictionLabel.textContent, "✕ Merge Conflict");
assert.ok(!/aborted:\s*merge-conflict/i.test(els.bossCrewFrictionText.textContent));
assert.ok(els.bossCrewFrictionText.textContent.includes("Merge conflict while rebasing onto main"));

// 4. Non-opaque custom friction_summary on MERGE-CONFLICT with no comment fallback -> preserved
renderBossCrewFriction(
  {
    ticket_key: "TKT-0304",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    friction_summary: "Rebase halted on src/nostromo_hq/static/app.js",
    failure_reason: null,
  },
  { id: 304, ticket_key: "TKT-0304", context: [] }
);
assert.strictEqual(
  els.bossCrewFrictionText.textContent,
  "Rebase halted on src/nostromo_hq/static/app.js"
);

// 5. Exact 150-char vs 151-char clamp boundary + legacy DOM toggle idempotency across 5 polls
const exact150 = "a".repeat(150);
renderBossCrewFriction(
  {
    ticket_key: "TKT-0305",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    failure_reason: exact150,
  },
  null
);
assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), false);
assert.strictEqual(els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON").length, 0);

const exact151 = "a".repeat(151);
for (let poll = 0; poll < 5; poll += 1) {
  renderBossCrewFriction(
    {
      ticket_key: "TKT-0305",
      status: "failed",
      current_stage: "MERGE-CONFLICT",
      failure_reason: exact151,
    },
    null
  );
  const toggles = els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON");
  assert.strictEqual(toggles.length, 1, `Poll ${poll} must not duplicate legacy toggles`);
  if (poll === 0) {
    assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), true);
    toggles[0].click(); // Expand on poll 0
  } else {
    assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), false);
  }
}

// Content hash change on same ticket resets clamp to collapsed
const newReason151 = "b".repeat(151);
renderBossCrewFriction(
  {
    ticket_key: "TKT-0305",
    status: "failed",
    current_stage: "MERGE-CONFLICT",
    failure_reason: newReason151,
  },
  null
);
assert.strictEqual(els.bossCrewFrictionText.classList.contains("is-clamped-2"), true);

// Hiding banner clears legacy toggle cleanly
renderBossCrewFriction(null, null);
assert.strictEqual(els.bossCrewFriction.classList.contains("hidden"), true);
assert.strictEqual(els.bossCrewFriction.children.filter((c) => c.tagName === "BUTTON").length, 0);

// 6. Bold-wrapped dunder path strips ** while preserving __init__.py & tokenizes cleanly
const cleanedDunder = cleanMergeConflictCommentLine(
  "  > - **Non-tiny merge conflict** in **src/nostromo_hq/__init__.py** and `tests/test__x__.py`"
);
assert.strictEqual(
  cleanedDunder,
  "Non-tiny merge conflict in src/nostromo_hq/__init__.py and `tests/test__x__.py`"
);
const dunderFrag = renderBossFrictionTokens(cleanedDunder);
const dunderCodes = dunderFrag.children
  .filter((n) => n.tagName === "CODE")
  .map((n) => n.textContent);
assert.deepStrictEqual(dunderCodes, ["src/nostromo_hq/__init__.py", "tests/test__x__.py"]);

console.log("ALL_CYCLE2_LABEL_CLAMP_LEGACY_PROBES_PASSED");
"""
    result = _run_node_harness(app_js, harness)
    assert result.returncode == 0, (
        f"Cycle 2 probe 8 failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "ALL_CYCLE2_LABEL_CLAMP_LEGACY_PROBES_PASSED" in result.stdout


# ---------------------------------------------------------------------------
# Cycle 2 GÖDEL Probe 9: Exhaustive WCAG AA Contrast Matrix for All Banner Chips
# ---------------------------------------------------------------------------


def test_qa_godel_cycle2_exhaustive_wcag_aa_contrast_matrix(tmp_path: Path) -> None:
    """Cycle 2 Probe 9: Verify every danger/warn text, chip, and toggle state meets >= 4.5:1."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
            )
        )
    )
    css = client.get("/static/styles.css?v=20").text
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))

    def resolve_color(expr: str) -> str:
        expr = expr.strip()
        m = re.match(r"var\((--[a-z0-9-]+)\)", expr)
        if m:
            return palette[m.group(1)]
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", expr), f"Unexpected color token: {expr}"
        return expr

    def extract_rule_colors(selector_pattern: str) -> tuple[str | None, str | None]:
        match = re.search(selector_pattern + r"\s*\{([^}]+)\}", css)
        assert match is not None, f"Missing CSS rule matching {selector_pattern}"
        body = match.group(1)
        fg_m = re.search(r"(?:^|[\s;])color\s*:\s*([^;]+);", body)
        bg_m = re.search(r"background(?:-color)?\s*:\s*([^;]+);", body)
        return (
            resolve_color(fg_m.group(1)) if fg_m else None,
            resolve_color(bg_m.group(1)) if bg_m else None,
        )

    # Every inline chip inside danger and warn must have >= 4.5:1 fg/bg contrast
    chip_selectors = [
        r"\.crew-friction\.is-danger\s+\.md-inline-code",
        r"\.crew-friction\.is-danger\s+\.note-token-ticket",
        r"\.crew-friction\.is-danger\s+\.note-token-sha",
        r"\.crew-friction\.is-warn\s+\.md-inline-code",
        r"\.crew-friction\.is-warn\s+\.note-token-ticket",
        r"\.crew-friction\.is-warn\s+\.note-token-sha",
    ]
    for sel in chip_selectors:
        fg, bg = extract_rule_colors(sel)
        assert fg is not None and bg is not None, f"Expected fg and bg in {sel}"
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"{sel}: contrast {ratio:.2f}:1 ({fg} on {bg}) < 4.5:1"

    # Toggle default & hover states on danger and warn
    toggle_fg, _ = extract_rule_colors(r"\.crew-friction\s+\.btn-text-toggle")
    assert toggle_fg is not None
    assert _contrast_ratio(toggle_fg, palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(toggle_fg, palette["--warn-bg"]) >= 4.5

    for variant in ("is-danger", "is-warn"):
        h_fg, h_bg = extract_rule_colors(rf"\.crew-friction\.{variant}\s+\.btn-text-toggle:hover")
        assert h_fg is not None and h_bg is not None
        assert _contrast_ratio(h_fg, h_bg) >= 4.5

    # Body text & label text on danger and warn surfaces
    assert _contrast_ratio(palette["--text-primary"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--danger-text"], palette["--danger-bg"]) >= 4.5
    assert _contrast_ratio(palette["--text-primary"], palette["--warn-bg"]) >= 4.5
    assert _contrast_ratio(palette["--warn-text"], palette["--warn-bg"]) >= 4.5
