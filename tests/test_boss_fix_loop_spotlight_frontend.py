"""Frontend Node VM tests for Boss fix-loop spotlight and one-click jump."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings


def test_frontend_node_dom_fix_loop_spotlight_and_one_click_jump(tmp_path: Path) -> None:
    """Comprehensive Node VM behavioral verification of TKT-0035 spotlight & one-click jump."""
    client = TestClient(create_app(make_settings(tmp_path, workspace_dir=tmp_path)))
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node runtime required for behavioral frontend tests"

    harness_path = Path(__file__).resolve().parent / "_boss_fix_loop_spotlight_harness.js"
    proc = subprocess.run(
        [node_bin, str(harness_path)],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node spotlight harness failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_FIX_LOOP_SPOTLIGHT_NODE_DOM_ASSERTIONS_PASSED" in proc.stdout
