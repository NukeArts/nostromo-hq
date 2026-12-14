"""Cycle 2: excerpts are bounded by lines+chars, with a visible truncation cue."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _read(rel: str) -> str:
    return (STATIC / rel).read_text(encoding="utf-8")


def test_excerpt_has_character_cap_and_note() -> None:
    js = _read("js/report-modal.js")
    assert "REPORT_EXCERPT_MAX_CHARS" in js and "CREW_LOG_EXCERPT_MAX_CHARS" in js
    assert "Showing ${excerpt.shown} of ${excerpt.total} lines" in js
    assert "excerptNote(excerpt)" in _read("js/markdown.js")
    assert "excerptNote(excerpt)" in _read("js/boss-crew-controls.js")


def test_fade_overlays_text_and_note_is_rendered() -> None:
    css = re.sub(r"/\*.*?\*/", "", _read("css/report-modal.css"), flags=re.S)
    assert "content: attr(data-excerpt-note)" in css
    assert "::before" in css and "linear-gradient" in css


def test_full_log_button_is_outside_summary() -> None:
    html = _read("partials/boss-and-agents.html")
    summary = html[html.index('<summary class="crew-log-summary">') :]
    summary = summary[: summary.index("</summary>")]
    assert "boss-crew-log-full-btn" not in summary
    assert "boss-crew-log-full-btn" in html
