"""Frontend Node VM tests for research dispatch CTAs, cards, stepper, and reopen flow."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

# ---------------------------------------------------------------------------


def test_node_vm_research_dispatch_cta_cards_badges_stepper_and_reopen(tmp_path: Path) -> None:
    """AC-3 & AC-5: Verify end-to-end research UI state machine & code ticket switching in Node."""
    node_bin = _find_node_binary()
    assert node_bin is not None, "Node.js binary is required to run frontend VM verification"

    settings = make_settings(
        tmp_path,
        ensure_workspace=True,
        create_crew_bin=True,
        tickets_base_url="http://127.0.0.1:18081",
    )
    client = TestClient(create_app(settings=settings))
    app_js_path = tmp_path / "app.js"
    app_js_path.write_text(client.get("/static/app.js").text, encoding="utf-8")

    harness_path = Path(__file__).resolve().parent / "_research_dispatch_vm_harness.js"
    proc = subprocess.run(
        [node_bin, str(harness_path), str(app_js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node VM research harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_RESEARCH_UI_OK" in proc.stdout
