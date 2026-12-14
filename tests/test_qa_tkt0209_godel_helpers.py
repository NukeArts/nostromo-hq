"""QA GÖDEL probes for shared test helpers (TKT-0209)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from tests._test_helpers import (
    contrast_ratio,
    find_node_binary,
    hex_to_rgb,
    make_settings,
    relative_luminance,
    run_node_js,
)


def test_wcag_known_values_and_symmetry() -> None:
    assert math.isclose(contrast_ratio("#000", "#fff"), 21.0, rel_tol=1e-9)
    assert math.isclose(contrast_ratio("#fff", "#000"), 21.0, rel_tol=1e-9)
    assert math.isclose(contrast_ratio("#abc", "#abc"), 1.0)
    assert relative_luminance((255, 255, 255)) == relative_luminance("#FFFFFF")


@pytest.mark.parametrize("bad", ["", "#", "#12", "#12345", "#1234567", "#gggggg"])
def test_hex_to_rgb_rejects_malformed(bad: str) -> None:
    with pytest.raises(ValueError):
        hex_to_rgb(bad)


def test_make_settings_isolated_and_override(tmp_path: Path) -> None:
    s = make_settings(tmp_path, metrics_sample_interval_sec=5.0)
    assert s.metrics_sample_interval_sec == 5.0
    for value in (s.crew_log_dir, s.metrics_history_db, s.telemetry_file):
        assert str(value).startswith(str(tmp_path))


def test_run_node_js_timeout_and_failure_surface() -> None:
    if find_node_binary() is None:
        pytest.skip("Node.js runtime not available")
    import subprocess

    with pytest.raises(subprocess.TimeoutExpired):
        run_node_js("setInterval(()=>{},1000)", timeout=1)
    with pytest.raises(AssertionError, match="exit 3"):
        run_node_js("process.exit(3)", timeout=10)
    assert run_node_js("console.log('é✓')", timeout=10).stdout.strip() == "é✓"


def test_no_stale_references_to_removed_monoliths() -> None:
    root = Path(__file__).parent
    for p in root.glob("test_*.py"):
        if p.name == Path(__file__).name:
            continue
        text = p.read_text(encoding="utf-8")
        assert "test_activity_timeline.py" not in text, p.name
        assert "test_scroll_preservation.py" not in text, p.name
