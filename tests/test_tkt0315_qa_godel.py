"""Probe timeline state transitions independently of the happy-path mobile checks."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._static_bundle import read_app_js, read_index_html, read_styles_css


@pytest.fixture
def timeline_page(tmp_path: Path) -> Iterator[tuple[Any, dict[int, Any]]]:
    sync_api = pytest.importorskip("playwright.sync_api")
    script, _, tail = read_app_js().rpartition("})();")
    assets = {
        "/": ("text/html", read_index_html()),
        "/static/styles.css": ("text/css", read_styles_css()),
        "/static/app.js": (
            "application/javascript",
            script + "window.timelineTestState = state.timeline;})();" + tail,
        ),
    }
    held: dict[int, Any] = {}

    def serve(route: Any) -> None:
        url = urlsplit(route.request.url)
        if url.path in assets:
            content_type, body = assets[url.path]
            route.fulfill(content_type=content_type, body=body)
        elif url.path == "/api/timeline":
            hours = int(parse_qs(url.query)["hours"][0])
            if hours in held:
                held[hours] = route
            else:
                _fulfill_timeline(route, hours)
        elif url.path == "/api/dashboard":
            route.fulfill(
                json={
                    key: {"status": "unavailable"}
                    for key in ("metrics", "workspaces", "telemetry", "workloads")
                }
            )
        else:
            route.fulfill(json={})

    with sync_api.sync_playwright() as playwright:
        browser = _launch_chromium(playwright, tmp_path)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
            page.set_default_timeout(4000)
            page.route("**/*", serve)
            page.goto("http://dashboard.test/", timeout=8000)
            page.get_by_text("Active 24s · Idle 0m").wait_for()
            page.locator("#live-refresh-toggle").evaluate("button => button.click()")
            page.locator("#timeline-scroller").hover()
            page.mouse.wheel(1000, 0)
            page.wait_for_function(
                """() => {
                  const scroller = document.querySelector('#timeline-scroller');
                  return scroller.scrollLeft === scroller.scrollWidth - scroller.clientWidth;
                }"""
            )
            yield page, held
        finally:
            browser.close()


def _fulfill_timeline(route: Any, hours: int, *, active_seconds: int = 24) -> None:
    end = datetime(2026, 12, 15, 12, tzinfo=UTC)
    route.fulfill(
        json={
            "status": "ok",
            "window_start": (end - timedelta(hours=hours)).isoformat(),
            "window_end": end.isoformat(),
            "now": end.isoformat(),
            "summary": {"active_seconds": active_seconds},
        }
    )


def _position(page: Any) -> dict[str, Any]:
    return page.locator("#timeline-scroller").evaluate(
        """scroller => ({
          left: scroller.scrollLeft,
          max: scroller.scrollWidth - scroller.clientWidth,
          pinned: window.timelineTestState.pinnedToLive,
          history: document.querySelector('#timeline-snap-now')
            .classList.contains('is-history-mode')
        })"""
    )


def _pan_left(page: Any) -> None:
    page.locator("#timeline-scroller").hover()
    page.mouse.wheel(-1000, 0)
    page.wait_for_function("!window.timelineTestState.pinnedToLive")
    position = _position(page)
    assert position["left"] == 0 and position["history"], position


def _after_scroll_events(page: Any) -> None:
    page.locator("#timeline-scroller").evaluate(
        """() => new Promise(resolve => {
          requestAnimationFrame(() => requestAnimationFrame(resolve));
        })"""
    )


def test_timeline_history_clears_after_resizing_to_zero_overflow(
    timeline_page: tuple[Any, dict[int, Any]],
) -> None:
    page, _ = timeline_page
    _pan_left(page)

    # Move off zero while still in history so shrinking the scroll range clamps the position.
    page.mouse.wheel(1, 0)
    page.wait_for_function("document.querySelector('#timeline-scroller').scrollLeft === 1")
    assert _position(page)["history"]

    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_function(
        """() => {
          const scroller = document.querySelector('#timeline-scroller');
          return scroller.scrollWidth === scroller.clientWidth
            && window.timelineTestState.lastRenderedClientWidth === scroller.clientWidth;
        }"""
    )
    _after_scroll_events(page)
    desktop = _position(page)

    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function(
        """() => {
          const scroller = document.querySelector('#timeline-scroller');
          return scroller.scrollWidth > scroller.clientWidth
            && window.timelineTestState.lastRenderedClientWidth === scroller.clientWidth;
        }"""
    )
    _after_scroll_events(page)
    mobile = _position(page)
    assert desktop == {"left": 0, "max": 0, "pinned": True, "history": False}, (desktop, mobile)
    assert mobile["max"] > 16, mobile
    assert mobile["left"] >= mobile["max"] - 2 and mobile["pinned"], mobile
    assert not mobile["history"], mobile


@pytest.mark.parametrize("zoomed", [False, True])
def test_timeline_range_failure_keeps_position_and_history_consistent(
    timeline_page: tuple[Any, dict[int, Any]], zoomed: bool
) -> None:
    page, held = timeline_page
    if zoomed:
        page.locator("#timeline-zoom-in").tap()
    _pan_left(page)
    if zoomed:
        assert _position(page)["max"] > 100
    held[2] = None
    with page.expect_request("**/api/timeline?hours=2", timeout=4000):
        page.locator('[data-timeline-hours="2"]').tap()
    _after_scroll_events(page)
    pending = _position(page)
    held.pop(2).fulfill(status=503, json={})
    notice = page.get_by_text("Timeline request failed with HTTP 503")
    notice.wait_for()
    failed = _position(page)
    assert 16 < pending["max"] < 100 and pending["left"] >= pending["max"] - 2, pending
    assert pending["pinned"] and not pending["history"], pending
    assert failed == pending

    page.locator('[data-timeline-hours="2"]').tap()
    notice.wait_for(state="hidden")
    assert _position(page) == pending


def test_timeline_pan_after_now_survives_its_late_refresh(
    timeline_page: tuple[Any, dict[int, Any]],
) -> None:
    page, held = timeline_page
    page.locator("#timeline-zoom-in").tap()
    _pan_left(page)
    held[24] = None
    with page.expect_request("**/api/timeline?hours=24", timeout=4000):
        page.locator("#timeline-snap-now").tap()
    _after_scroll_events(page)
    live = _position(page)
    assert live["max"] > 100 and live["left"] >= live["max"] - 2, live
    assert live["pinned"] and not live["history"], live

    _pan_left(page)
    _fulfill_timeline(held.pop(24), 24, active_seconds=25)
    page.get_by_text("Active 25s · Idle 0m").wait_for()
    _after_scroll_events(page)
    assert _position(page) == {"left": 0, "max": live["max"], "pinned": False, "history": True}
