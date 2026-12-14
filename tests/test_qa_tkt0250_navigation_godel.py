"""QA GÖDEL probes for TKT-0250 (Libraries modal project/ticket navigation)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from tests._test_helpers import find_node_binary as _find_node_binary

JS_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static" / "js"


def _extract(src: str, name: str) -> str:
    m = re.search(rf"\n  function {name}\(", src)
    assert m, name
    end = src.index("\n  }\n", m.start())
    return src[m.start() : end + 5]


def test_godel_normalize_ticket_ids_boundaries() -> None:
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")
    src = (JS_DIR / "dependencies-cve-render.js").read_text(encoding="utf-8")
    fn = _extract(src, "normalizeDepsTicketIds")
    script = fn + (
        "\nconst cases = [['tkt-1, TKT-1 ,tkt-2'], [null], [undefined], [['', ' ', 7, {}, 'a,,b']],"
        " ['  '], ['TKT-0001,TKT-0002'], ['<img src=x onerror=1>']];\n"
        "console.log(JSON.stringify(cases.map(c => normalizeDepsTicketIds(c[0]))));\n"
    )
    out = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=True
    ).stdout
    got = json.loads(out)
    assert got[0] == ["TKT-1", "TKT-2"]  # case-insensitive dedupe, comma split
    assert got[1] == [] and got[2] == [] and got[4] == []
    assert got[3] == ["7", "A", "B"] or got[3] == ["A", "B"]  # no empties / objects
    assert got[5] == ["TKT-0001", "TKT-0002"]
    assert got[6] == ["<IMG SRC=X ONERROR=1>"]  # inert: rendered via textContent only


def test_godel_nav_controls_are_isolated_buttons() -> None:
    for name in ("dependencies-cve-render.js", "dependencies-render.js"):
        src = (JS_DIR / name).read_text(encoding="utf-8")
        assert "innerHTML" not in src.replace('innerHTML = ""', ""), name
    cve = (JS_DIR / "dependencies-cve-render.js").read_text(encoding="utf-8")
    for fn in ("buildDepsTicketLinkButton", "buildDepsProjectChipButton"):
        body = _extract(cve, fn)
        assert 'btn.type = "button"' in body
        assert "stopPropagation" in body


def test_godel_navigation_closes_libraries_before_opening_target() -> None:
    src = (JS_DIR / "dependencies.js").read_text(encoding="utf-8")
    for fn, opener in (
        ("navigateFromDependenciesToProject", "openProjectOverviewModal("),
        ("navigateFromDependenciesToTicket", "navigateToTicketKey("),
    ):
        body = _extract(src, fn)
        assert body.index("closeDependenciesModal(") < body.index(opener)
        assert "skipHistoryBack: true" in body
        assert "return false" in body  # empty-target guard
