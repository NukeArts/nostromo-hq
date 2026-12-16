"""Static checks: no inner vertical scroll traps on artifact previews / crew log (TKT-0266)."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
TRAP_SELECTORS = (".artifact-preview", ".md-preview", ".boss-crew-log")


def _rules(css: str) -> list[tuple[str, str]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css)]


def _read(rel: str) -> str:
    return (STATIC / rel).read_text(encoding="utf-8")


def test_no_scrollbox_rules_on_preview_and_log_selectors() -> None:
    for rel in (
        "css/agent-artifacts.css",
        "css/boss-crew-log.css",
        "css/responsive-breakpoints.css",
        "css/flow-markdown-prose.css",
        "css/markdown-preview.css",
    ):
        for selector, body in _rules(_read(rel)):
            parts = [s.strip() for s in selector.split(",")]
            if not any(p.startswith(TRAP_SELECTORS) for p in parts):
                continue
            assert not re.search(r"overflow(-y)?\s*:\s*(auto|scroll)", body), (rel, selector)
            assert "max-height" not in body, (rel, selector)


def test_modal_css_locks_page_and_contains_overscroll() -> None:
    css = _read("css/report-modal.css")
    assert re.search(r"html\.is-modal-open,\s*body\.is-modal-open\s*\{[^}]*overflow:\s*hidden", css)
    rules = dict(_rules(css))
    assert "overscroll-behavior: contain" in rules[".report-modal-backdrop"]
    assert "overscroll-behavior: contain" in rules[".report-modal-body"]
    assert "overflow-y: auto" in rules[".report-modal-body"]


def test_modal_js_hooks_and_no_wheel_hijack() -> None:
    js = _read("js/report-modal.js")
    spa_js = _read("js/theme-and-lightbox.js")
    lock_js = _read("js/modal-scroll-lock.js")
    for hook in (
        "Escape",
        "pushModalHistoryEntry",
        "popModalHistoryEntry",
        "aria-modal",
        "data-report-modal-close",
    ):
        assert hook in js
    assert "getRegisteredModalOverlays()" in spa_js
    assert '"reportModal"' in lock_js
    assert "wheel" not in js
    assert ".report-modal-backdrop" in lock_js


def test_open_full_report_and_full_log_buttons_wired() -> None:
    assert "Open Full Report" in _read("js/agent-view/artifacts.js")
    assert 'id="boss-crew-log-full-btn"' in _read("partials/boss-and-agents.html")
    assert "bossCrewLogFullBtn" in _read("js/dom-refs.js")
    assert "bindBossCrewLogFullEvents" in _read("js/event-bindings.js")
    assert "preventDefault" in _read("js/event-bindings.js")


def test_modules_registered_in_bundle_order() -> None:
    from nostromo_hq.static_assets import CSS_BUNDLE_ORDER, JS_BUNDLE_ORDER

    assert "report-modal.css" in CSS_BUNDLE_ORDER
    assert JS_BUNDLE_ORDER.index("report-modal.js") > JS_BUNDLE_ORDER.index("markdown.js")
    assert JS_BUNDLE_ORDER.index("report-modal.js") < JS_BUNDLE_ORDER.index(
        "agent-view/artifacts.js"
    )
