"""QA GÖDEL probes for TKT-0266 (scroll-trap removal)."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _strip(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def test_no_css_anywhere_scrolls_artifact_or_crew_log_selectors() -> None:
    """Probe every stylesheet (not just the ones the dev named)."""
    for path in (STATIC / "css").glob("*.css"):
        for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", _strip(path.read_text("utf-8"))):
            selector, body = m.group(1), m.group(2)
            if re.search(r"artifact-preview|boss-crew-log(?!-)|md-preview|crew-log-tail", selector):
                assert not re.search(r"overflow(-y)?\s*:\s*(auto|scroll)", body), (
                    path.name,
                    selector,
                )
                assert not re.search(r"max-height\s*:", body), (path.name, selector)


def test_new_js_never_hijacks_wheel_or_touch_scroll() -> None:
    for rel in ("js/report-modal.js", "js/modal-scroll-lock.js", "js/event-bindings.js"):
        js = (STATIC / rel).read_text("utf-8")
        assert not re.search(r"addEventListener\(\s*[\"'](wheel|mousewheel|touchmove)", js), rel


def test_modal_close_always_releases_lock_and_listener() -> None:
    js = (STATIC / "js/report-modal.js").read_text("utf-8")
    close = js[js.index("function closeReportModal") : js.index("function openReportModal")]
    assert 'removeEventListener("keydown"' in close
    assert "syncModalBodyScrollLock" in close
    # reopening while open must close the previous modal first (no stacked locks/listeners)
    assert "if (reportModalUi.open) closeReportModal(false)" in js


def test_touched_files_within_size_limits() -> None:
    for rel in ("js/report-modal.js", "css/report-modal.css", "js/boss-crew-controls.js"):
        assert len((STATIC / rel).read_text("utf-8").splitlines()) <= 800, rel


def test_crew_log_full_button_does_not_toggle_disclosure_and_header_wraps() -> None:
    js = (STATIC / "js/event-bindings.js").read_text("utf-8")
    block = js[
        js.index("function bindBossCrewLogFullEvents") : js.index("function bindBossFilterEvents")
    ]
    assert "preventDefault()" in block and "stopPropagation()" in block
    assert "flex-wrap: wrap" in (STATIC / "css/report-modal.css").read_text("utf-8")
