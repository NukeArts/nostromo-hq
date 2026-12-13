"""Tests for draggable/resizable/maximizable modal windows and project doc cleanup."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"


def _find_node_binary() -> str | None:
    direct = shutil.which("node")
    if direct:
        return direct
    for root in (
        Path.home() / ".cache" / "uv",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        if root.exists():
            matches = sorted(root.rglob("playwright/driver/node"))
            for match in matches:
                if match.is_file() and os.access(match, os.X_OK):
                    return str(match)
    return None


def test_modal_window_styles_and_no_hex_colors() -> None:
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    marker = "/* Draggable, Resizable & Maximizable Modal Windows */"
    assert marker in css
    section = css.split(marker, 1)[1]
    assert ".is-window-draggable" in section
    assert ".is-window-floating" in section
    assert ".is-window-maximized" in section
    assert ".modal-window-max-btn" in section
    for direction in ("n", "s", "e", "w", "ne", "nw", "se", "sw"):
        assert f".modal-resize-{direction}" in section
    # Zero hard-coded hex colors after Uber Agent section invariant
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", section) is None
    # Docs header spacing separation and hidden preservation
    assert ".project-modal-docs-section {" in css
    assert ".project-modal-docs-section.hidden {" in css


def test_history_report_button_label_and_style() -> None:
    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    assert 'id="metrics-report-btn"' in html
    assert "btn-secondary metrics-report-btn" in html
    assert ">History Report</button>" in html


def test_clean_project_doc_markdown_strips_auto_comments_and_rel_links() -> None:
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    # Syntax check app.js
    subprocess.run([node, "--check", str(materialized_app_js_path())], check=True)
    m = re.search(
        r"function cleanProjectDocMarkdown\(markdownText\)\s*\{[\s\S]*?\n  \}",
        js,
    )
    assert m is not None, "cleanProjectDocMarkdown not found in app.js"
    fn_src = m.group(0)
    script = f"""
{fn_src}
const sample = [
  "<!-- AUTO:VERSION --> **Current Version:** `v0.1.0` <!-- /AUTO:VERSION -->",
  "This `README.md`, [VERSION](VERSION), and [CHANGELOG.md](CHANGELOG.md) are updated.",
  "  - Indented list item with [`VERSION`](VERSION) and [Docs](https://example.com)",
  "```html",
  "<!-- KEEP:IN_FENCE -->",
  "```",
].join("\\n");
console.log(JSON.stringify(cleanProjectDocMarkdown(sample)));
"""
    proc = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert "AUTO:VERSION" not in out
    assert "**Current Version:** `v0.1.0`" in out
    assert "`VERSION`" in out
    assert "[VERSION](VERSION)" not in out
    assert "`CHANGELOG.md`" in out
    assert "[CHANGELOG.md](CHANGELOG.md)" not in out
    assert "  - Indented list item with `VERSION` and [Docs](https://example.com)" in out
    assert "<!-- KEEP:IN_FENCE -->" in out


def test_app_js_registers_all_five_draggable_resizable_modals() -> None:
    js = (materialized_app_js_path()).read_text(encoding="utf-8")
    assert "function initDraggableResizableModals()" in js
    assert "initDraggableResizableModals();" in js
    for selector in (
        "#project-overview-modal",
        "#archived-projects-modal",
        "#metrics-report-modal",
        "#boss-dialogue-modal",
        "#board-screenshot-lightbox .board-lightbox-dialog",
    ):
        assert selector in js


def test_contextual_text_size_toggle_and_light_theme_contrast_overrides() -> None:
    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # A+ button removed from global header bar and placed contextually in reading surfaces
    header_section = html.split('<div class="header-controls"', 1)[1].split("</header>", 1)[0]
    assert "text-size-toggle-btn" not in header_section
    assert "js-text-size-toggle" not in header_section
    assert html.count("js-text-size-toggle") >= 3
    assert "reportTextSizeBtn" in js

    # Key Light Theme contrast overrides present
    for selector in (
        'html[data-theme="light"] .note-token-artifact',
        'html[data-theme="light"] .workspace-badges .dirty-pill-btn:hover',
        'html[data-theme="light"] .crew-friction-jump-btn',
        'html[data-theme="light"] .crew-friction-rerun-btn',
        'html[data-theme="light"] .boss-dialogue-msg.is-spotlight-target',
        'html[data-theme="light"] .agent-running-strip',
    ):
        assert selector in css


def test_metrics_report_interactive_time_series_charts() -> None:
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    marker = "/* Interactive Time-Series Charts inside Health Metrics Historical Report */"
    assert marker in css
    section = css.split(marker, 1)[1]
    assert ".metrics-charts-grid" in section
    assert ".metrics-chart-inspector" in section
    assert ".metrics-chart-crosshair" in section
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", section) is None

    assert "function buildMetricsReportChartsSection(" in js
    for title in (
        "CPU Load (1m)",
        "Thermals (°C)",
        "Memory Usage (%)",
        "Bottleneck Queues (%)",
        "LAN Throughput (KB/s)",
    ):
        assert title in js
    assert "/api/metrics/history?window=" in js


def test_workspace_dirty_git_diff_stash_and_discard_api(tmp_path: Path) -> None:
    """Verify GET /git/diff, POST /git/stash, POST /git/discard, and active-crew 409 guard."""
    from fastapi.testclient import TestClient

    from nostromo_hq.app import create_app
    from nostromo_hq.collectors.workspaces import ProjectOverviewError, run_project_git_action
    from nostromo_hq.config import DashboardSettings

    repo = tmp_path / "demo-proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "hello.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    # Make tracked + untracked dirty files
    (repo / "hello.txt").write_text("v2\n", encoding="utf-8")
    (repo / "scratch.tmp").write_text("temp\n", encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=tmp_path,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
    )

    # Active-crew guard blocks mutation with 409
    with pytest.raises(ProjectOverviewError) as exc_info:
        run_project_git_action(settings, "demo-proj", "stash", active_projects={"demo-proj"})
    assert exc_info.value.status_code == 409

    client = TestClient(create_app(settings))
    diff_resp = client.get("/api/projects/demo-proj/git/diff")
    assert diff_resp.status_code == 200
    diff_data = diff_resp.json()
    assert diff_data["dirty_count"] == 2
    assert "+v2" in diff_data["diff_text"]

    stash_resp = client.post("/api/projects/demo-proj/git/stash")
    assert stash_resp.status_code == 200
    assert stash_resp.json()["dirty_count"] == 0
    assert (repo / "hello.txt").read_text(encoding="utf-8") == "v1\n"
    assert not (repo / "scratch.tmp").exists()

    # Dirty again and test discard
    (repo / "hello.txt").write_text("v3\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("junk\n", encoding="utf-8")
    discard_resp = client.post("/api/projects/demo-proj/git/discard")
    assert discard_resp.status_code == 200
    assert discard_resp.json()["dirty_count"] == 0
    assert (repo / "hello.txt").read_text(encoding="utf-8") == "v1\n"
    assert not (repo / "untracked.txt").exists()
