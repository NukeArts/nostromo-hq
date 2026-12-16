"""Static hygiene tests for TKT-0265: Overview inner scroll traps replaced by Inspect All modal."""

from __future__ import annotations

import re
from pathlib import Path

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    read_assembled_index_html,
    read_bundled_js,
)

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
TRAP_PROPS = re.compile(
    r"overflow-y:\s*(auto|scroll)|overscroll-behavior:\s*contain|(?<!min-)(?<!max-)height:\s*\d+px"
)


def _css(name: str) -> str:
    return (STATIC_DIR / "css" / name).read_text(encoding="utf-8")


def _rule_blocks(css: str, selector: str) -> list[str]:
    """Return declaration bodies of rules whose selector list contains *selector* exactly."""
    blocks = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [s.strip() for s in match.group(1).split(",")]
        if selector in selectors:
            blocks.append(match.group(2))
    return blocks


def test_new_modules_registered_in_manifests() -> None:
    assert "overview-inspect-modal.css" in CSS_BUNDLE_ORDER
    assert "overview-inspect-modal.js" in JS_BUNDLE_ORDER
    for name in ("css/overview-inspect-modal.css", "js/overview-inspect-modal.js"):
        assert (STATIC_DIR / name).read_text(encoding="utf-8")
    assert "registerOverviewInspect" in read_bundled_js(STATIC_DIR)


def test_overview_css_has_no_scroll_trap_rules() -> None:
    selectors = {
        "workloads.css": [".workloads-list", ".overview-workloads-list"],
        "containers.css": [".containers-viewport"],
        "workloads-resources-autofit.css": [".overview-workloads-list.is-resources-mode"],
        "project-overview-drawer.css": [".containers-viewport"],
    }
    for filename, sels in selectors.items():
        css = _css(filename)
        for sel in sels:
            for body in _rule_blocks(css, sel):
                assert not TRAP_PROPS.search(body), f"{filename} {sel} reintroduces a scroll trap"
    autofit = _css("workloads-resources-autofit.css")
    assert "max-height: 360px" not in autofit


def test_modal_scroll_contained_without_js_wheel_hijack() -> None:
    css = _css("overview-inspect-modal.css")
    body_rules = "\n".join(_rule_blocks(css, ".oi-body"))
    assert "overscroll-behavior: contain" in body_rules
    assert "overflow-y: auto" in body_rules
    js = (STATIC_DIR / "js" / "overview-inspect-modal.js").read_text(encoding="utf-8")
    spa_js = (STATIC_DIR / "js" / "theme-and-lightbox.js").read_text(encoding="utf-8")
    lock_js = (STATIC_DIR / "js" / "modal-scroll-lock.js").read_text(encoding="utf-8")
    assert "wheel" not in js
    assert "Escape" in js and "popModalHistoryEntry" in js and "restoreFocus" in js
    assert "getRegisteredModalOverlays()" in spa_js
    assert "__hqOverviewInspect" in lock_js
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css)


def test_overview_inline_limit_and_buttons_in_partial() -> None:
    js = (STATIC_DIR / "js" / "overview-inspect-modal.js").read_text(encoding="utf-8")
    assert "OVERVIEW_INSPECT_INLINE_LIMIT = 4" in js
    assert "Showing ${OVERVIEW_INSPECT_INLINE_LIMIT} of ${total}" in js
    html = read_assembled_index_html(STATIC_DIR)
    assert 'id="workloads-inspect-btn"' in html
    assert 'id="containers-inspect-btn"' in html
    for name in ("workloads.js", "containers.js"):
        src = (STATIC_DIR / "js" / name).read_text(encoding="utf-8")
        assert "syncOverviewInspect" in src
        assert "createOverviewInspectFooter" in src or name == "containers.js"


def test_touched_files_stay_under_line_budget() -> None:
    for rel in (
        "js/workloads-buffer.js",
        "js/workloads.js",
        "js/containers.js",
        "js/overview-inspect-modal.js",
        "css/overview-inspect-modal.css",
        "css/workloads.css",
        "css/containers.css",
    ):
        lines = (STATIC_DIR / rel).read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 800, rel
