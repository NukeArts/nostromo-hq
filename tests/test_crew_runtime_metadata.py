"""Unit and Node VM tests for live crew runtime metadata (model, engine, effort, fast_track)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.collectors.crew import CrewManager, parse_crew_log
from nostromo_hq.collectors.crew_state import _merge_memory_and_state_run
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewRunInfo
from tests._static_bundle import materialized_app_js_path


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def test_crew_state_runtime_fields_and_log_fallback(tmp_path: Path) -> None:
    """CrewManager loads active_engine/model/effort/fast_track and falls back to log tail."""
    state_dir = tmp_path / "crew-state"
    state_dir.mkdir(parents=True)
    log_dir = tmp_path / "crew-runs"
    log_dir.mkdir(parents=True)
    proc_root = tmp_path / "proc"
    live_pid = os.getpid()
    (proc_root / str(live_pid)).mkdir(parents=True)

    # 1. Explicit fields persisted in crew-state JSON
    (state_dir / "TKT-0301.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0301",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "crew_id": "Crew 1",
                "current_stage": "DEV-C1",
                "started_at": "2026-12-14T12:00:00Z",
                "active_engine": "CODEX",
                "active_model": "gpt-6.3-astra",
                "active_effort": "MEDIUM",
                "fast_track": "fast_2",
            }
        ),
        encoding="utf-8",
    )

    # 2. Pre-upgrade crew-state missing active_model -> falls back to crew log tail
    log_path = log_dir / "TKT-0302.log"
    log_path.write_text(
        "12:01:00 [INFO] ==> Starting BOSS-PLAN in /tmp/wt via AGY "
        "(CPUQuota=200%, Nice=10, Model=gemini-4-neon-low, Effort=low)\n"
        "12:02:00 [INFO] ==> Starting DEV-C1 in /tmp/wt via CODEX "
        "(CPUQuota=200%, Nice=10, Model=gpt-6.3-astra, Effort=high)\n",
        encoding="utf-8",
    )
    (state_dir / "TKT-0302.json").write_text(
        json.dumps(
            {
                "ticket_key": "TKT-0302",
                "project": "nostromo-hq",
                "status": "running",
                "pid": live_pid,
                "crew_id": "Crew 2",
                "current_stage": "DEV-C1",
                "started_at": "2026-12-14T12:01:00Z",
                "log_file": str(log_path),
            }
        ),
        encoding="utf-8",
    )

    settings = DashboardSettings(
        crew_state_dir=state_dir,
        crew_log_dir=log_dir,
        procfs_root=proc_root,
    )
    mgr = CrewManager(settings, proc_root=proc_root)
    payload = mgr.list_runs()
    by_tkt = {r.ticket_key: r for r in payload.runs}

    r1 = by_tkt["TKT-0301"]
    assert r1.active_engine == "codex"
    assert r1.active_model == "gpt-6.3-astra"
    assert r1.active_effort == "medium"
    assert r1.fast_track == "fast_2"

    r2 = by_tkt["TKT-0302"]
    assert r2.active_engine == "codex"
    assert r2.active_model == "gpt-6.3-astra"
    assert r2.active_effort == "high"
    assert r2.fast_track is None

    # Verify parse_crew_log and _merge_memory_and_state_run preserve fields
    parsed = parse_crew_log(log_path.read_text(encoding="utf-8"), started_at="2026-12-14T12:01:00Z")
    assert parsed.active_engine == "codex"
    assert parsed.active_model == "gpt-6.3-astra"
    assert parsed.active_effort == "high"

    mem = CrewRunInfo(
        ticket_key="TKT-0301",
        project="nostromo-hq",
        status="running",
        started_at="2026-12-14T12:00:00Z",
        active_engine="agy",
        active_model="gemini-4-neon-low",
        active_effort="low",
    )
    merged = _merge_memory_and_state_run(mem, r1)
    assert merged.active_engine == "codex"
    assert merged.active_model == "gpt-6.3-astra"
    assert merged.active_effort == "medium"
    assert merged.fast_track == "fast_2"


def test_crew_slot_cards_render_runtime_badge_and_tooltip_in_node_vm() -> None:
    """Active crew cards show compact runtime metadata span and detailed tooltip safely."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path()
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

function makeNode(tag, classes = []) {
  const attrs = Object.create(null);
  return {
    tagName: tag.toUpperCase(),
    className: classes.join(" "),
    children: [],
    textContent: "",
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    appendChild(ch) { this.children.push(ch); return ch; },
    addEventListener() {},
  };
}

function walk(node, out = []) {
  out.push(node);
  for (const ch of node.children) walk(ch, out);
  return out;
}

const ctx = {
  String,
  Boolean,
  isResearchRun() { return false; },
  formatCrewSourceLabel(src) { return src === "autopilot" ? "Autopilot" : "Boss UI"; },
  formatCrewLiveActorLabel() { return "Dev (C1)"; },
  formatCrewEnvLabel() { return "worktree · :18082"; },
  findTicketInListForRun() { return null; },
  isCrewRunSelected() { return false; },
  formatTimestamp(iso) { return iso; },
  formatCrewSlotElapsedLabel() { return "3m"; },
  formatCrewWorktreeTooltip() { return "Worktree: /tmp/wt"; },
  setCustomTooltip(node, tip, aria) {
    if (tip) node.setAttribute("data-tooltip", tip);
    if (aria) node.setAttribute("aria-label", aria);
  },
  el(tag, cls = "", text = "") {
    const n = makeNode(tag, cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (text !== "") n.textContent = String(text);
    return n;
  },
  setActiveTab() {},
  selectBossTicketByRun() {},
};

const fns = [
  "formatCrewEffortLabel",
  "formatCrewFastTrackLabel",
  "formatCrewEngineLabel",
  "formatCrewRuntimeBadge",
  "formatCrewRuntimeTooltipLine",
  "formatCrewRunLiveTooltip",
  "buildActiveCrewSlotCard",
].map(extractFn).join("\n\n");

vm.createContext(ctx);
vm.runInContext(fns, ctx);

// 1. Codex run with model, effort, fast_track
const codexCard = ctx.buildActiveCrewSlotCard(
  {
    crew_id: "Crew 1",
    ticket_key: "TKT-0301",
    project: "nostromo-hq",
    title: "Add Codex usage quotas",
    source: "ui",
    current_stage: "DEV-C1",
    started_at: "2026-12-14T12:00:00Z",
    active_engine: "codex",
    active_model: "gpt-6.3-astra",
    active_effort: "medium",
    fast_track: "fast_2",
  },
  "Crew 1",
  { context: "overview" }
);

const codexNodes = walk(codexCard);
// Card itself is a single <button>; NO nested buttons or links inside!
const nestedInteractive = codexNodes
  .slice(1)
  .filter((n) => n.tagName === "BUTTON" || n.tagName === "A");
assert.strictEqual(nestedInteractive.length, 0, "Card must stay single-target");

const rtNode = codexNodes.find((n) => n.className.includes("crew-slot-runtime"));
assert(rtNode, "Expected .crew-slot-runtime span");
assert.strictEqual(rtNode.tagName, "SPAN");
assert(rtNode.className.includes("is-engine-codex"));
assert.strictEqual(rtNode.textContent, "gpt-6.3-astra · med · fast-2");

const tip = codexCard.getAttribute("data-tooltip") || "";
assert(tip.includes("Engine: Codex"), `Missing Engine in tooltip: ${tip}`);
assert(tip.includes("Model: gpt-6.3-astra"), `Missing Model in tooltip: ${tip}`);
assert(tip.includes("Effort: Medium"), `Missing Effort in tooltip: ${tip}`);
assert(tip.includes("Pipeline: Fast-2"), `Missing Pipeline in tooltip: ${tip}`);

// 2. AGY Gemini run deduplicates trailing "-low" effort suffix
const gemBadge = ctx.formatCrewRuntimeBadge({
  active_engine: "agy",
  active_model: "gemini-4-neon-low",
  active_effort: "low",
  fast_track: "fast_3",
});
assert.strictEqual(gemBadge, "gemini-4-neon · low · fast-3");

// 3. Claude run omits "full" in compact badge but includes Pipeline: Full in tooltip
const claudeBadge = ctx.formatCrewRuntimeBadge({
  active_engine: "agy",
  active_model: "claude-sonnet-5-5-medium",
  active_effort: "medium",
  fast_track: "full",
});
assert.strictEqual(claudeBadge, "claude-sonnet-5-5 · med");
const claudeTip = ctx.formatCrewRuntimeTooltipLine({
  active_engine: "agy",
  active_model: "claude-sonnet-5-5-medium",
  active_effort: "medium",
  fast_track: "full",
});
assert(claudeTip.includes("Pipeline: Full"));
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
