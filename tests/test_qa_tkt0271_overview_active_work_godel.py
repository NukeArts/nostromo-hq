"""QA GÖDEL probes for TKT-0271 (overview active-work-first)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests._test_helpers import find_node_binary

ROOT = Path(__file__).resolve().parents[1]
JS_PATH = ROOT / "src/nostromo_hq/static/js/overview-active-work.js"
HTML_PATH = ROOT / "src/nostromo_hq/static/partials/overview.html"

_HARNESS = r"""
const src = require("fs").readFileSync(process.argv[1], "utf8");
const api = new Function("el", "clearNode", "replaceNodeChildren", "setCustomTooltip",
  src + "; return {dedupeStandaloneRuns, getQualityChainProjects, buildIdleSlotsSummary};"
)(() => ({}), () => {}, () => {}, () => {});
const r = (id, project) => ({ run_id: id, project });
const ids = (x) => api.dedupeStandaloneRuns(x).map((i) => i.run_id);
const input = [r("quality-chain:app", "app"), r("security-harden-loop:app", "app")];
const frozen = JSON.stringify(input);
const first = ids(input);
const second = ids(input);
console.log(JSON.stringify({
  prefixReverse: ids([r("quality-chain:app-two", "app-two"), r("refactor-audit-loop:app", "app")]),
  chainFinished: ids([r("security-harden-loop:app", "app")]),
  idempotent: first.join() === second.join() && JSON.stringify(input) === frozen,
  caseSensitive: ids([r("quality-chain:App", "App"), r("security-harden-loop:app", "app")]).length,
  noProjectField: ids([r("quality-chain:x"), r("security-harden-loop:x")]),
  oneIdle: api.buildIdleSlotsSummary(["Crew 1"], 0).text,
  maxOneRunning: api.buildIdleSlotsSummary([], 1),
  nonArray: [ids("str"), ids({}), ids(7)],
  bothLoopsOneChain: ids([r("quality-chain:a", "a"), r("security-harden-loop:a", "a"),
                          r("refactor-audit-loop:a", "a")]),
}));
"""


def _run() -> dict:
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
    return json.loads(proc.stdout)


def test_godel_dedupe_boundaries() -> None:
    out = _run()
    assert out["prefixReverse"] == ["quality-chain:app-two", "refactor-audit-loop:app"]
    assert out["chainFinished"] == ["security-harden-loop:app"]
    assert out["idempotent"] is True
    assert out["caseSensitive"] == 2
    assert out["noProjectField"] == ["quality-chain:x"]
    assert out["bothLoopsOneChain"] == ["quality-chain:a"]
    assert out["nonArray"] == [[], [], []]


def test_godel_idle_summary_singular_and_full() -> None:
    out = _run()
    assert out["oneIdle"] == "1 Crew Slot Idle — ready for tickets"
    assert out["maxOneRunning"] is None


def test_godel_dom_order_active_work_before_idle_line() -> None:
    html = HTML_PATH.read_text(encoding="utf-8")
    order = [
        html.index('id="overview-active-crews-grid"'),
        html.index('id="overview-standalone-agents"'),
        html.index('id="overview-audit-loops-strip"'),
        html.index('id="overview-idle-slots-line"'),
    ]
    assert order == sorted(order)
    assert "overview-crew-slot-idle" not in html
