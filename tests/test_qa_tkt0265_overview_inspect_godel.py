"""QA GÖDEL probes for TKT-0265 (static; no browser available)."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
JS = (STATIC / "js" / "overview-inspect-modal.js").read_text(encoding="utf-8")
LOCK = (STATIC / "js" / "modal-scroll-lock.js").read_text(encoding="utf-8")
OVERVIEW_SELECTORS = (".workloads-viewport", ".workloads-list", ".containers-viewport")


def _blocks(css: str) -> list[tuple[str, str]]:
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css)]


def test_no_css_file_reintroduces_overview_scroll_trap() -> None:
    """Probe: any stylesheet (incl. media queries/late overrides) re-trapping overview lists."""
    offenders = []
    for path in sorted((STATIC / "css").glob("*.css")):
        for sel, body in _blocks(path.read_text(encoding="utf-8")):
            for s in (x.strip() for x in sel.split(",")):
                if s in OVERVIEW_SELECTORS or s.endswith(".overview-workloads-list"):
                    if re.search(
                        r"overflow-y:\s*(auto|scroll)|overscroll-behavior:\s*contain", body
                    ):
                        offenders.append((path.name, s))
                    if re.search(r"(?<![-\w])(max-)?height:\s*\d+px", body):
                        offenders.append((path.name, s, "fixed height"))
    assert not offenders, offenders


def test_modal_uses_backdrop_class_recognised_by_scroll_lock() -> None:
    """Probe: stacked-modal safety - lock selector must include the class the modal uses."""
    assert "project-modal-backdrop" in JS
    assert ".project-modal-backdrop" in LOCK
    # closing must re-sync lock (not unconditionally remove it, which would break stacking)
    assert "is-modal-open" not in JS
    assert JS.count("syncModalBodyScrollLock") >= 3


def test_modal_never_injects_untrusted_html_or_hijacks_wheel() -> None:
    """Probe: search text / container names must not reach innerHTML; no wheel hijack."""
    assert "innerHTML" not in JS
    assert "insertAdjacentHTML" not in JS
    assert "preventDefault" in JS and "wheel" not in JS and "touchmove" not in JS


def test_footer_boundary_four_vs_five() -> None:
    """Probe: footer text only when total > limit; limit is exactly 4."""
    assert "OVERVIEW_INSPECT_INLINE_LIMIT = 4" in JS
    assert re.search(r"total\s*>\s*OVERVIEW_INSPECT_INLINE_LIMIT", JS)
    assert "Showing ${OVERVIEW_INSPECT_INLINE_LIMIT} of ${total}" in JS


def test_reopen_guard_and_history_race_documented() -> None:
    """Probe: open is guarded while active; close skips back() on popstate-driven close."""
    assert "overviewInspectUi.activeKey) {\n      return;" in JS or "activeKey)" in JS
    assert "fromPopstate" in JS


def test_workload_controls_wrap_and_popstate_guard() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src/nostromo_hq/static"
    css = (root / "css/workloads.css").read_text()
    block = css.split(".workload-controls {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in block and "nowrap" not in block
    js = (root / "js/overview-inspect-modal.js").read_text()
    lock_js = (root / "js/modal-scroll-lock.js").read_text()
    assert 'popModalHistoryEntry("__hqOverviewInspect"' in js
    assert "ignoringOverlayPopstate" in lock_js
