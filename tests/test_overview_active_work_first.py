"""Deterministic tests for Overview active-work-first helpers (TKT-0271)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests._test_helpers import find_node_binary

JS_PATH = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/js/overview-active-work.js"

_HARNESS = r"""
const src = require("fs").readFileSync(process.argv[1], "utf8");
const nodes = [];
const fns = new Function("el", "clearNode", "replaceNodeChildren", "setCustomTooltip",
  src + "; return {dedupeStandaloneRuns, formatOverviewActiveBadge, buildIdleSlotsSummary};");
const api = fns(() => ({}), () => {}, () => {}, () => {});
const run = (id, project) => ({ run_id: id, project });
const chain = (p) => run("quality-chain:" + p, p);
const sec = (p) => run("security-harden-loop:" + p, p);
const ref = (p) => run("refactor-audit-loop:" + p, p);
const count = (runs) => api.dedupeStandaloneRuns(runs).length;
console.log(JSON.stringify({
  threeChains: count([chain("a"), chain("b"), chain("c"), sec("a"), ref("b"), sec("c")]),
  chainOnly: count([chain("a")]),
  loopOnly: count([sec("a")]),
  diffProjects: count([chain("a"), sec("b")]),
  samePrefix: count([chain("app"), sec("app-two")]),
  nullish: [count(null), count(undefined), count([null])],
  badges: [
    api.formatOverviewActiveBadge(0, 0),
    api.formatOverviewActiveBadge(0, 3),
    api.formatOverviewActiveBadge(2, 0),
    api.formatOverviewActiveBadge(2, 3),
  ],
  idleAll: api.buildIdleSlotsSummary(["Crew 1", "Crew 2"], 0).text,
  idleSome: api.buildIdleSlotsSummary(["Crew 2"], 1).text,
  idleNone: api.buildIdleSlotsSummary([], 2),
  six: api.buildIdleSlotsSummary(["a", "b", "c", "d", "e", "f"], 0).text,
}));
"""


def test_dedupe_badge_and_idle_summary() -> None:
    node = find_node_binary()
    assert node is not None
    proc = subprocess.run(
        [node, "-e", _HARNESS, str(JS_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["threeChains"] == 3
    assert out["chainOnly"] == 1
    assert out["loopOnly"] == 1
    assert out["diffProjects"] == 2
    assert out["samePrefix"] == 2
    assert out["nullish"] == [0, 0, 0]
    assert out["badges"] == ["Idle", "3 Standalone", "2 Running", "2 Running · 3 Standalone"]
    assert out["idleAll"] == "2 Crew Slots Idle — ready for tickets"
    assert out["idleSome"] == "1 open slot ready"
    assert out["idleNone"] is None
    assert out["six"] == "6 Crew Slots Idle — ready for tickets"
