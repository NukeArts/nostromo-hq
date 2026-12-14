"""Unit tests for TKT-0276: Mobile Overview control-group alignment & ergonomics."""

from __future__ import annotations

import re
from pathlib import Path

from nostromo_hq.static_assets import (
    read_assembled_index_html,
    read_bundled_css,
    read_bundled_js,
)

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _css(name: str) -> str:
    return (STATIC_DIR / "css" / name).read_text(encoding="utf-8")


def _js(name: str) -> str:
    return (STATIC_DIR / "js" / name).read_text(encoding="utf-8")


def _extract_media_block(css: str, query: str) -> str:
    pattern = re.compile(rf"@media\s*\({re.escape(query)}\)\s*\{{")
    match = pattern.search(css)
    assert match is not None, f"Missing @media ({query}) block"
    depth = 0
    start = match.start()
    for idx in range(match.end() - 1, len(css)):
        ch = css[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[start : idx + 1]
    raise AssertionError(f"Unclosed @media ({query}) block")


def test_top_bar_utility_groups_and_quotas_trigger() -> None:
    """AC-1 & AC-5: Top bar splits status/utility rows and exposes Quotas on mobile."""
    html = read_assembled_index_html(STATIC_DIR)
    assert 'class="header-status-controls"' in html
    assert 'class="header-utility-controls"' in html
    assert 'id="header-usage-quotas-btn"' in html
    assert 'id="overview-usage-quotas-btn"' in html

    header_css = _css("header.css")
    assert ".header-controls .header-usage-quotas-btn" in header_css
    assert "display: none;" in header_css

    resp_mobile = _extract_media_block(_css("responsive-breakpoints.css"), "max-width: 640px")
    assert ".header-status-controls" in resp_mobile
    assert ".header-utility-controls" in resp_mobile
    assert ".header-utility-controls > .btn-ghost" in resp_mobile
    assert "min-height: 36px;" in resp_mobile
    assert "margin-left: 0;" in resp_mobile

    # Ensure mobile overrides do not reintroduce the old margin-left: auto chasm on Uber Agent
    mobile_touch = _extract_media_block(_css("mobile-touch-targets.css"), "max-width: 640px")
    uber_mobile = _extract_media_block(_css("uber-agent-composer.css"), "max-width: 640px")
    assert ".uber-agent-trigger" not in mobile_touch
    assert ".uber-agent-trigger" not in uber_mobile

    # Usage & Quotas modal binds the mobile header trigger too
    quotas_js = _js("usage-quotas-modal.js")
    assert 'document.getElementById("header-usage-quotas-btn")' in quotas_js
    assert "headerOpenBtn" in quotas_js

    # Overview duplicate Quotas button is hidden on mobile and header-left stays single-row
    quotas_css = _css("usage-quotas-modal.css")
    assert ".overview-usage-quotas-btn" in quotas_css
    assert "display: none;" in quotas_css
    assert "flex-wrap: nowrap;" in _extract_media_block(
        quotas_css.split(".uq-bottom-grid", 1)[1], "max-width: 640px"
    )


def test_standalone_cards_uniform_two_row_mobile_structure() -> None:
    """AC-2: Standalone Quality Chain cards use deterministic heading + details rows."""
    js = _js("crew-slot-cards.js")
    assert 'el("div", "overview-standalone-heading")' in js
    assert 'el("div", "overview-standalone-details")' in js

    css = _css("standalone-agents.css")
    mobile = _extract_media_block(css, "max-width: 640px")
    assert "display: grid;" in mobile
    assert "grid-template-columns: minmax(0, 1fr) auto;" in mobile
    assert ".overview-standalone-heading" in mobile
    assert "grid-column: 1 / -1;" in mobile
    assert "text-overflow: ellipsis;" in mobile
    assert "white-space: nowrap;" in mobile
    assert ".overview-standalone-right .sec-finding-btn" in mobile
    assert "min-height: 36px;" in mobile


def test_overnight_pool_mobile_header_and_three_col_controls() -> None:
    """AC-3: Overnight Pool pins 0 queued to the title row and distributes 3 controls evenly."""
    css = _css("overnight-pool.css")
    mobile = _extract_media_block(css, "max-width: 640px")
    assert ".overnight-pool-left" in mobile
    assert "flex-wrap: nowrap;" in mobile
    assert ".overnight-pool-count" in mobile
    assert "margin-left: auto;" in mobile
    assert "min-height: 36px;" in mobile
    assert "grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr) minmax(0, 0.95fr);" in mobile
    assert ".overnight-pool-controls button" in mobile
    assert ".overnight-window-popover" in mobile
    assert "max-width: 100%;" in mobile


def test_timeline_rail_width_and_agent_resource_procs_nowrap() -> None:
    """AC-4 & AC-5: Timeline rail widens to 82px and CPU & Processes keeps procs grouped."""
    tl_css = _css("activity-timeline.css")
    tl_720 = _extract_media_block(tl_css, "max-width: 720px")
    assert "--tl-rail-w: 82px;" in tl_720
    assert "padding: 0 6px;" in tl_720
    assert "font-size: 0.7rem;" in tl_720
    tl_640 = _extract_media_block(tl_css, "max-width: 640px")
    assert ".panel-timeline .timeline-range-btn" in tl_640
    assert ".panel-timeline .timeline-ctrl-btn" in tl_640
    assert "min-height: 36px;" in tl_640

    metrics_js = _js("metrics-report.js")
    assert "metric-detail-row metric-detail-processes" in metrics_js
    assert 'el("span", "metric-detail-nowrap", cpuCapText)' in metrics_js
    assert 'el("span", "", " · ")' in metrics_js
    assert "procs" in metrics_js

    metrics_css = _css("metrics.css")
    assert ".metric-detail-row > span:last-child" in metrics_css

    resp_mobile = _extract_media_block(_css("responsive-breakpoints.css"), "max-width: 640px")
    assert ".metric-detail-processes > .mono" in resp_mobile
    assert ".metric-detail-nowrap" in resp_mobile
    assert "white-space: nowrap;" in resp_mobile


def test_touched_assets_remain_modular_and_hex_free_in_mobile_blocks() -> None:
    """AC-7 & Scope: Keep touched modules <= 800 lines and free of hardcoded hex colors."""
    touched_files = [
        STATIC_DIR / "partials" / "header.html",
        STATIC_DIR / "css" / "header.css",
        STATIC_DIR / "css" / "activity-timeline.css",
        STATIC_DIR / "css" / "metrics.css",
        STATIC_DIR / "css" / "mobile-touch-targets.css",
        STATIC_DIR / "css" / "overnight-pool.css",
        STATIC_DIR / "css" / "responsive-breakpoints.css",
        STATIC_DIR / "css" / "standalone-agents.css",
        STATIC_DIR / "css" / "uber-agent-composer.css",
        STATIC_DIR / "css" / "usage-quotas-modal.css",
        STATIC_DIR / "js" / "crew-slot-cards.js",
        STATIC_DIR / "js" / "metrics-report.js",
        STATIC_DIR / "js" / "usage-quotas-modal.js",
    ]
    for path in touched_files:
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{path.name} exceeded 800 lines ({line_count})"

    for css_name in ("overnight-pool.css", "standalone-agents.css", "activity-timeline.css"):
        mobile = _extract_media_block(_css(css_name), "max-width: 640px")
        assert re.search(r"#[0-9a-fA-F]{3,8}\b", mobile) is None, f"Hardcoded hex in {css_name}"

    bundled_css = read_bundled_css(STATIC_DIR)
    assert bundled_css.count("{") == bundled_css.count("}")
    assert "header-usage-quotas-btn" in read_bundled_js(STATIC_DIR)
