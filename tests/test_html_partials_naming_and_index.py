"""Guardrail tests for semantic HTML partials & multiline index.html includes (TKT-0207)."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import DashboardSettings, create_app
from nostromo_hq.static_assets import (
    _HTML_INCLUDE_RE,
    read_assembled_index_html,
    render_index_html,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"
PARTIALS_DIR = STATIC_DIR / "partials"
INDEX_HTML_PATH = STATIC_DIR / "index.html"

_LEADING_DIGIT_RE = re.compile(r"^\d+[a-z]?-")
_GENERIC_CHUNK_RE = re.compile(r"(?:-part|batch-\d+|step-\d+)\.html$")
_SEMANTIC_HTML_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*\.html$")
_STALE_NUMBERED_PARTIAL_RE = re.compile(r"partials/\d+[a-z]?-[a-zA-Z0-9_-]+\.html")

EXPECTED_PARTIAL_ORDER: tuple[str, ...] = (
    "header.html",
    "overview.html",
    "boss-and-agents.html",
    "modals-projects.html",
    "modals-audit-dialogue.html",
    "modal-design-studio.html",
    "modal-refactor-audit.html",
    "modal-dependencies.html",
    "modal-usage-quotas.html",
    "modals-info-guide.html",
    "uber-agent-drawer.html",
)


def test_html_partials_semantic_naming_and_line_budget() -> None:
    """Every HTML partial uses pure semantic kebab-case naming with no numeric prefixes."""
    disk_files = sorted(PARTIALS_DIR.glob("*.html"))
    assert len(disk_files) == len(EXPECTED_PARTIAL_ORDER)

    for path in disk_files:
        name = path.name
        assert not path.is_symlink(), f"HTML partial must not be a symlink: {path}"
        assert _LEADING_DIGIT_RE.search(name) is None, f"Numeric prefix forbidden: {path}"
        assert _GENERIC_CHUNK_RE.search(name) is None, f"Generic chunk suffix forbidden: {path}"
        assert _SEMANTIC_HTML_NAME_RE.match(name) is not None, (
            f"HTML partial must be lowercase semantic kebab-case: {path}"
        )
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{name} exceeded 800-line ceiling ({line_count} lines)"


def test_index_html_include_chain_is_multiline_indented_and_ordered() -> None:
    """index.html lists one indented @include per line in DOM order, with script separate."""
    raw_lines = INDEX_HTML_PATH.read_text(encoding="utf-8").splitlines()
    include_targets: list[str] = []
    script_lines: list[str] = []

    for idx, line in enumerate(raw_lines, start=1):
        matches = _HTML_INCLUDE_RE.findall(line)
        if matches:
            assert len(matches) == 1, (
                f"index.html:{idx} chains multiple @include directives on one line: {line!r}"
            )
            assert "<script" not in line, (
                f"index.html:{idx} mixes @include directive with <script> tag: {line!r}"
            )
            assert line.startswith("  "), (
                f"index.html:{idx} @include directive must be indented: {line!r}"
            )
            assert line.strip() == f"<!-- @include {matches[0]} -->", (
                f"index.html:{idx} has unexpected trailing/leading tokens around @include: {line!r}"
            )
            rel = matches[0]
            assert rel.startswith("partials/"), f"Unexpected partial include path: {rel}"
            include_targets.append(rel.removeprefix("partials/"))
        if "/static/app.js" in line:
            script_lines.append(line)

    assert len(include_targets) == len(set(include_targets)), (
        "Duplicate @include entries in index.html"
    )
    assert tuple(include_targets) == EXPECTED_PARTIAL_ORDER

    disk_names = {p.name for p in PARTIALS_DIR.glob("*.html") if p.is_file()}
    assert set(include_targets) == disk_names, (
        f"Mismatch between index.html includes and static/partials/ on disk: "
        f"missing={set(include_targets) - disk_names}, orphaned={disk_names - set(include_targets)}"
    )

    assert len(script_lines) == 1
    assert script_lines[0].strip() == '<script src="/static/app.js" defer></script>'


def test_zero_stale_numeric_partial_references_in_src_and_tests() -> None:
    """No production code or test should reference numeric-prefixed partials/0*.html paths."""
    hits: list[str] = []
    for root in (REPO_ROOT / "src", REPO_ROOT / "tests"):
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".html", ".js", ".css"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if _STALE_NUMBERED_PARTIAL_RE.search(text):
                hits.append(str(path.relative_to(REPO_ROOT)))
    assert not hits, f"Stale numeric-prefixed partial references found: {hits}"


def test_assembled_index_html_expands_all_partials_in_dom_order() -> None:
    """read_assembled_index_html and GET / produce complete, ordered DOM with zero raw includes."""
    assembled = read_assembled_index_html(STATIC_DIR)
    assert "<!-- @include" not in assembled

    # Key structural landmarks from each partial in exact DOM order.
    landmarks = [
        '<header class="top-bar"',
        'id="overview-active-crews"',
        'id="panel-tab-boss"',
        'id="project-overview-backdrop"',
        'id="sec-audit-modal"',
        'id="design-studio-modal"',
        'id="ref-audit-backdrop"',
        'id="dependencies-backdrop"',
        'id="usage-quotas-backdrop"',
        'id="uber-agent-drawer"',
        '<script src="/static/app.js" defer></script>',
    ]
    positions = [assembled.find(marker) for marker in landmarks]
    for marker, pos in zip(landmarks, positions, strict=True):
        assert pos != -1, f"Missing expected DOM landmark in assembled index.html: {marker}"
    assert positions == sorted(positions), (
        f"DOM landmarks appeared out of order: {list(zip(landmarks, positions, strict=True))}"
    )

    rendered = render_index_html(STATIC_DIR)
    assert "<!-- @include" not in rendered
    assert re.search(r'/static/app\.js\?v=[0-9a-f]{8}" defer></script>', rendered)

    with TestClient(create_app(DashboardSettings(allow_insecure_bind=True))) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "<!-- @include" not in resp.text
        assert 'id="uber-agent-drawer"' in resp.text
