"""Tests for Crew+Cycle nav pills, TKT-0066, TKT-0069, TKT-0071, and TKT-0079."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def _srgb_channel(hex_pair: str) -> float:
    val = int(hex_pair, 16) / 255.0
    return val / 12.92 if val <= 0.03928 else ((val + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    r = _srgb_channel(clean[0:2])
    g = _srgb_channel(clean[2:4])
    b = _srgb_channel(clean[4:6])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def test_screenshot_endpoint_serves_images_and_blocks_traversal(tmp_path: Path) -> None:
    """GET /api/projects/{project}/screenshots/{file} serves allowlisted images safely."""
    ws_root = tmp_path / "workspace"
    shots = ws_root / "demo-app" / ".agent-board" / "screenshots"
    shots.mkdir(parents=True)

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    (shots / "desktop.png").write_bytes(png_bytes)
    (shots / ".hidden.png").write_bytes(png_bytes)
    (shots / "notes.txt").write_text("secret", encoding="utf-8")
    (ws_root / "demo-app" / "secret.png").write_bytes(png_bytes)

    settings = DashboardSettings(
        workspace_dir=ws_root,
        telemetry_file=tmp_path / "telemetry.jsonl",
        crew_state_dir=tmp_path / "crew-state",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        ok_resp = client.get("/api/projects/demo-app/screenshots/desktop.png")
        assert ok_resp.status_code == 200
        assert ok_resp.headers["content-type"].startswith("image/png")
        assert ok_resp.headers["x-content-type-options"] == "nosniff"
        assert ok_resp.content == png_bytes

        # Prefixed screenshots/ path also works cleanly
        prefixed = client.get("/api/projects/demo-app/screenshots/screenshots/desktop.png")
        assert prefixed.status_code == 200
        assert prefixed.content == png_bytes

        # Non-image, hidden, missing, and path traversal are blocked
        assert client.get("/api/projects/demo-app/screenshots/notes.txt").status_code == 404
        assert client.get("/api/projects/demo-app/screenshots/.hidden.png").status_code == 404
        assert client.get("/api/projects/demo-app/screenshots/missing.png").status_code == 404
        assert client.get(
            "/api/projects/demo-app/screenshots/..%2F..%2Fsecret.png"
        ).status_code in {400, 404}
        assert client.get("/api/projects/..%2Fetc/screenshots/desktop.png").status_code in {
            400,
            404,
        }


def test_light_theme_tokens_meet_wcag_aa_contrast() -> None:
    """TKT-0066: html[data-theme='light'] defines full WCAG AA >= 4.5:1 token pairings."""
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    match = re.search(r'html\[data-theme="light"\]\s*\{([^}]+)\}', css)
    assert match is not None, "Missing html[data-theme='light'] block"
    light_block = match.group(1)
    assert "color-scheme: light;" in light_block

    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_block))
    pairings = [
        ("primary on canvas", palette["--text-primary"], palette["--bg-canvas"]),
        ("primary on panel", palette["--text-primary"], palette["--bg-panel"]),
        ("primary on card", palette["--text-primary"], palette["--bg-card"]),
        ("secondary on panel", palette["--text-secondary"], palette["--bg-panel"]),
        ("muted on panel", palette["--text-muted"], palette["--bg-panel"]),
        ("accent ink on accent-strong", palette["--accent-ink"], palette["--accent-strong"]),
        ("ok text on ok bg", palette["--ok-text"], palette["--ok-bg"]),
        ("warn text on warn bg", palette["--warn-text"], palette["--warn-bg"]),
        ("danger text on danger bg", palette["--danger-text"], palette["--danger-bg"]),
        ("info text on info bg", palette["--info-text"], palette["--info-bg"]),
    ]
    for name, fg, bg in pairings:
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"Light theme WCAG AA failed for {name}: {ratio:.2f}:1 ({fg} on {bg})"


def test_polish_batch_ui_hooks_and_crew_cycle_disambiguation() -> None:
    """Verify TKT-0066, TKT-0069, TKT-0071, TKT-0079, and Crew+Cycle tab badge hooks."""
    html = (materialized_index_html_path()).read_text(encoding="utf-8")
    css = (materialized_styles_css_path()).read_text(encoding="utf-8")
    js = (materialized_app_js_path()).read_text(encoding="utf-8")

    # TKT-0066 & TKT-0069 controls
    assert 'id="theme-toggle-btn"' in html
    assert 'id="text-size-toggle-btn"' in html
    assert "nostromo-hq-theme" in html
    assert "nostromo-hq-text-size" in html
    assert 'html[data-text-size="large"] .md-prose' in css

    # TKT-0071 visual screenshot gallery & lightbox
    assert 'id="board-screenshot-lightbox"' in html
    assert 'id="board-lightbox-strip"' in html
    assert "artifact-screenshots-gallery-btn" in js
    assert "openBoardScreenshotLightbox" in js

    # TKT-0079 Android Back swipe & overscroll guard
    assert "overscroll-behavior-x: contain;" in css
    assert "__hqProjectModal" in js
    assert "__hqScreenshotLightbox" in js
    assert "__hqBossMobileDetail" in js

    # Crew+Cycle tab badge disambiguation
    assert "`${activeCrewId} · C${soleCrew.cycle}`" in js
    assert "innerHTML" not in js

    # Bidirectional Tickets links & Project README/CHANGELOG/Version viewer
    assert 'id="tickets-nav-btn"' in html
    assert 'id="boss-open-tickets-btn"' in html
    assert 'id="project-modal-version-badge"' in html
    assert 'id="project-modal-docs-section"' in html
    assert 'id="project-modal-tab-readme"' in html
    assert 'id="project-modal-tab-changelog"' in html
    assert "openTicketInTracker" in js


def test_project_overview_includes_version_readme_and_changelog(tmp_path: Path) -> None:
    """GET /api/projects/{name} returns SemVer VERSION, README.md, and CHANGELOG.md."""
    ws_root = tmp_path / "workspace"
    proj = ws_root / "firewall-form-2"
    proj.mkdir(parents=True)
    (proj / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    (proj / "README.md").write_text("# firewall-form-2\n\nModernized app.\n", encoding="utf-8")
    (proj / "CHANGELOG.md").write_text("# Changelog\n\n## [v0.1.0]\n", encoding="utf-8")

    settings = DashboardSettings(
        workspace_dir=ws_root,
        telemetry_file=tmp_path / "telemetry.jsonl",
        crew_state_dir=tmp_path / "crew-state",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        resp = client.get("/api/projects/firewall-form-2")
        assert resp.status_code == 200
        body = resp.json()
        assert body["version"] == "v0.1.0"
        assert "Modernized app." in body["readme_markdown"]
        assert "## [v0.1.0]" in body["changelog_markdown"]
