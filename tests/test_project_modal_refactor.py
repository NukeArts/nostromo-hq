"""Structural regression tests for the decomposed project-modal renderer."""

from __future__ import annotations

import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static/js/project-modal.js"

HELPERS = (
    "renderProjectModalTicketCounts",
    "renderProjectModalCrewStrip",
    "renderProjectModalDownloads",
    "renderProjectModalArchiveControls",
    "renderProjectArchiveIdle",
    "renderProjectArchiveConfirm",
    "submitProjectArchive",
)


def _function_length(src: str, name: str) -> int:
    match = re.search(rf"^  (?:async )?function {name}\(", src, re.M)
    assert match, name
    end = re.search(r"^  }$", src[match.start() :], re.M)
    assert end
    return src[match.start() : match.start() + end.end()].count("\n") + 1


def test_helpers_exist_and_main_renderer_is_slim() -> None:
    src = JS.read_text(encoding="utf-8")
    for name in HELPERS:
        assert re.search(rf"function {name}\(", src), name
    assert _function_length(src, "renderProjectModalData") <= 140
    assert "renderProjectModalDownloads(overview);" in src
    assert "renderProjectModalArchiveControls(overview);" in src


def test_archive_endpoint_preserved() -> None:
    src = JS.read_text(encoding="utf-8")
    assert "/api/projects/${encodeURIComponent(projectName)}/archive" in src
