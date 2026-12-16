"""Backend collector and FastAPI route tests for Nostromo Guide (TKT-0321)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.info_guide import (
    MAX_SHEET_BYTES,
    collect_info_guide,
    collect_info_sheet_detail,
    extract_tldr,
    is_valid_sheet_id,
)
from nostromo_hq.config import DashboardSettings


def _build_fixture_env(tmp_path: Path) -> tuple[DashboardSettings, Path, Path]:
    """Create isolated gemini_dir and workspace_dir fixtures."""
    gemini_dir = tmp_path / "gemini"
    workflows_dir = gemini_dir / "workflows"
    workflows_dir.mkdir(parents=True)

    workspace_dir = tmp_path / "workspace"
    meta_gemini = workspace_dir / "nostromo-meta" / "gemini"
    meta_workflows = meta_gemini / "workflows"
    meta_workflows.mkdir(parents=True)

    # Real target inside nostromo-meta symlinked from ~/.gemini (mirrors host setup)
    real_gemini_md = meta_gemini / "GEMINI.md"
    real_gemini_md.write_text(
        "# Nostromo Playbook\n\n## TL;DR\n- **Core playbook** for all <b>agents</b>.\n"
        "- Follow quality gates.\n\n## Details\nFull playbook text.\n",
        encoding="utf-8",
    )
    (gemini_dir / "GEMINI.md").symlink_to(real_gemini_md)

    real_ds = meta_workflows / "design-system.md"
    real_ds.write_text(
        "# Design System\n\nPragmatic dual-theme tokens and WCAG AA rules.\n",
        encoding="utf-8",
    )
    (workflows_dir / "design-system.md").symlink_to(real_ds)

    (workflows_dir / "boss.md").write_text(
        "# Role: Boss\n\nTriages tickets and coordinates crews.\n",
        encoding="utf-8",
    )
    (workflows_dir / "dev.md").write_text(
        "# Role: Developer\n\nImplements specs and writes deterministic tests.\n",
        encoding="utf-8",
    )

    # Workspace project READMEs
    hq_dir = workspace_dir / "nostromo-hq"
    hq_dir.mkdir(parents=True)
    (hq_dir / "README.md").write_text(
        "# nostromo-hq\n\nLocal operational dashboard for the nostromo host.\n",
        encoding="utf-8",
    )

    # Architecture A4 sheets inside nostromo-meta/.agent-board/screenshots
    screenshots_dir = workspace_dir / "nostromo-meta" / ".agent-board" / "screenshots"
    screenshots_dir.mkdir(parents=True)
    (screenshots_dir / "nostromo-sheet1-software-factory-a4.jpg").write_bytes(
        b"\xff\xd8\xff\xe0jpg1"
    )
    (screenshots_dir / "nostromo-sheet2-minipc-architecture-a4.jpg").write_bytes(
        b"\xff\xd8\xff\xe0jpg2"
    )
    # Non-matching screenshot should be ignored
    (screenshots_dir / "unrelated-capture.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    return settings, gemini_dir, workspace_dir


def test_collect_info_guide_returns_cards_arch_sheets_and_markdown_catalog(tmp_path: Path) -> None:
    """Collector returns 6 TL;DR cards, A4 gallery items, and allowlisted Markdown sheets."""
    settings, _gemini_dir, _workspace_dir = _build_fixture_env(tmp_path)
    payload = collect_info_guide(settings)

    assert len(payload.tldr_cards) == 6
    titles = [c.title for c in payload.tldr_cards]
    assert "Crews vs. Standalone Audits" in titles
    assert "Fan / Power Modes" in titles

    assert len(payload.architecture_sheets) == 2
    assert payload.architecture_sheets[0].filename == "nostromo-sheet1-software-factory-a4.jpg"
    assert (
        payload.architecture_sheets[0].image_url
        == "/api/projects/nostromo-meta/screenshots/nostromo-sheet1-software-factory-a4.jpg"
    )
    assert "Software Factory" in payload.architecture_sheets[0].title

    by_id = {sheet.id: sheet for sheet in payload.sheets}
    assert "playbook-gemini" in by_id
    assert by_id["playbook-gemini"].category == "playbook"
    assert "<b>" not in by_id["playbook-gemini"].tldr
    assert "Core playbook for all agents." in by_id["playbook-gemini"].tldr

    assert "playbook-design-system" in by_id
    assert "role-boss" in by_id
    assert by_id["role-boss"].category == "roles"
    assert "role-dev" in by_id
    assert "project-nostromo-hq" in by_id
    assert by_id["project-nostromo-hq"].category == "projects"
    assert by_id["project-nostromo-hq"].size_bytes > 0
    assert by_id["project-nostromo-hq"].updated_at is not None


def test_collector_rejects_escaping_symlinks_binary_and_oversized_files(tmp_path: Path) -> None:
    """Collector rejects symlinks escaping allowlisted roots, binary files, and >256 KiB files."""
    settings, gemini_dir, workspace_dir = _build_fixture_env(tmp_path)

    outside_secret = tmp_path / "outside-secret.md"
    outside_secret.write_text("TOP_SECRET_TOKEN=should_never_leak", encoding="utf-8")

    # 1. Escaping symlink in workflows
    (gemini_dir / "workflows" / "qa.md").symlink_to(outside_secret)

    # 2. Escaping symlink in workspace project README
    evil_proj = workspace_dir / "evil-proj"
    evil_proj.mkdir()
    (evil_proj / "README.md").symlink_to(outside_secret)

    # 3. Binary README (contains NUL byte)
    bin_proj = workspace_dir / "binary-proj"
    bin_proj.mkdir()
    (bin_proj / "README.md").write_bytes(b"# Binary\x00payload")

    # 4. Oversized README (> MAX_SHEET_BYTES)
    big_proj = workspace_dir / "oversized-proj"
    big_proj.mkdir()
    (big_proj / "README.md").write_text("A" * (MAX_SHEET_BYTES + 100), encoding="utf-8")

    # 5. Escaping symlink in architecture screenshots
    screenshots_dir = workspace_dir / "nostromo-meta" / ".agent-board" / "screenshots"
    (screenshots_dir / "nostromo-sheet-evil.jpg").symlink_to(outside_secret)

    payload = collect_info_guide(settings)
    sheet_ids = {s.id for s in payload.sheets}
    assert "role-qa" not in sheet_ids
    assert "project-evil-proj" not in sheet_ids
    assert "project-binary-proj" not in sheet_ids
    assert "project-oversized-proj" not in sheet_ids

    arch_names = {a.filename for a in payload.architecture_sheets}
    assert "nostromo-sheet-evil.jpg" not in arch_names

    assert collect_info_sheet_detail(settings, "role-qa") is None
    assert collect_info_sheet_detail(settings, "project-evil-proj") is None


def test_collector_degrades_gracefully_when_screenshots_dir_missing(tmp_path: Path) -> None:
    """Missing nostromo-meta screenshots directory yields empty architecture_sheets cleanly."""
    workspace_dir = tmp_path / "empty-ws"
    workspace_dir.mkdir()
    gemini_dir = tmp_path / "empty-gemini"
    gemini_dir.mkdir()

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    payload = collect_info_guide(settings)
    assert len(payload.tldr_cards) == 6
    assert payload.architecture_sheets == []
    assert payload.sheets == []


def test_api_info_guide_routes_and_security_validation(tmp_path: Path) -> None:
    """GET /api/info-guide and /api/info-guide/sheets/{id} enforce allowlist & reject traversal."""
    settings, _gemini_dir, _workspace_dir = _build_fixture_env(tmp_path)
    app = create_app(settings)
    client = TestClient(app)

    resp = client.get("/api/info-guide")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["tldr_cards"]) == 6
    assert len(data["architecture_sheets"]) == 2
    assert any(s["id"] == "playbook-gemini" for s in data["sheets"])

    detail_resp = client.get("/api/info-guide/sheets/playbook-gemini")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == "playbook-gemini"
    assert "Full playbook text." in detail["content_md"]

    # Unknown valid-format ID -> 404
    missing_resp = client.get("/api/info-guide/sheets/nonexistent-sheet")
    assert missing_resp.status_code == 404

    # Invalid / traversal IDs -> 400
    for bad_id in (
        "..%2F..%2Fetc%2Fpasswd",
        "foo/bar",
        "../secret",
        "UPPERCASE_NOT_ALLOWED",
        "sheet$name",
    ):
        bad_resp = client.get(f"/api/info-guide/sheets/{bad_id}")
        assert bad_resp.status_code in (400, 404), f"Unexpected {bad_resp.status_code} for {bad_id}"
        assert bad_resp.status_code != 200

    assert is_valid_sheet_id("playbook-gemini")
    assert not is_valid_sheet_id("../etc/passwd")
    assert not is_valid_sheet_id("a/b")


def test_extract_tldr_strips_html_and_markdown_links() -> None:
    """extract_tldr strips raw HTML tags and Markdown link syntax cleanly."""
    md = "# Title\n\n## TL;DR\n- See [docs](https://example.com) for <em>clean</em> setup.\n"
    summary = extract_tldr(md, "Fallback")
    assert "<em>" not in summary
    assert "https://example.com" not in summary
    assert "See docs for clean setup." in summary
