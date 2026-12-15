"""Verify timeline pinning with real CSS overflow and native scroll events."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._static_bundle import read_app_js, read_index_html, read_styles_css
from tests._test_helpers import contrast_ratio


def _assert_position(page: Any, *, pinned: bool) -> int:
    position = page.locator("#timeline-scroller").evaluate(
        """scroller => ({
          left: scroller.scrollLeft,
          max: scroller.scrollWidth - scroller.clientWidth,
          canvasMax: document.querySelector('#timeline-canvas').offsetWidth - scroller.clientWidth,
          pinned: window.timelineTestState.pinnedToLive,
          history: document.querySelector('#timeline-snap-now')
            .classList.contains('is-history-mode')
        })"""
    )
    assert position["pinned"] is pinned, position
    assert position["history"] is (not pinned), position
    if pinned:
        assert position["left"] >= position["max"] - 2, position
    else:
        assert position["left"] == 0, position
    return position["max"] - max(0, position["canvasMax"])


def _pan_to_history(page: Any) -> None:
    page.locator("#timeline-scroller").hover()
    page.mouse.wheel(-1000, 0)
    page.wait_for_function("!window.timelineTestState.pinnedToLive")
    _assert_position(page, pinned=False)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_timeline_live_edge_and_now_in_chromium(tmp_path: Path, theme: str) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    script, _, end = read_app_js().rpartition("})();")
    assets = {
        "/": ("text/html", read_index_html()),
        "/static/styles.css": ("text/css", read_styles_css()),
        "/static/app.js": (
            "application/javascript",
            script + "window.timelineTestState = state.timeline;})();" + end,
        ),
    }
    now = datetime(2026, 12, 15, 12, tzinfo=UTC)
    held_requests: list[Any] = []
    hold_timeline = False

    def fulfill_timeline(route: Any) -> None:
        hours = int(parse_qs(urlsplit(route.request.url).query)["hours"][0])
        route.fulfill(
            json={
                "status": "ok",
                "window_start": (now - timedelta(hours=hours)).isoformat(),
                "window_end": now.isoformat(),
                "now": now.isoformat(),
                "summary": {"active_seconds": hours},
            }
        )

    def serve(route: Any) -> None:
        path = urlsplit(route.request.url).path
        if path in assets:
            content_type, body = assets[path]
            route.fulfill(content_type=content_type, body=body)
        elif path == "/api/timeline":
            if hold_timeline:
                held_requests.append(route)
            else:
                fulfill_timeline(route)
        elif path == "/api/dashboard":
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
            page.add_init_script(f'localStorage.setItem("nostromo-hq-theme", "{theme}");')
            page.goto("http://dashboard.test/")
            expect = sync_api.expect
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            expect(page.locator("#timeline-metric-util")).to_have_text("Active 24s · Idle 0m")
            page.locator("#live-refresh-toggle").evaluate("button => button.click()")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            controls = page.locator(".timeline-controls button")
            assert controls.count() == 7
            assert controls.evaluate_all(
                """buttons => {
                  const boxes = buttons.map(button => button.getBoundingClientRect());
                  return boxes.every((box, i) => box.height >= 36
                    && box.left >= 0 && box.right <= innerWidth
                    && boxes.slice(i + 1).every(other => (
                      box.right <= other.left || other.right <= box.left
                      || box.bottom <= other.top || other.bottom <= box.top
                    )));
                }"""
            )
            assert _assert_position(page, pinned=True) > 16
            page.locator("#tab-boss").tap()
            page.locator("#tab-overview").tap()
            assert _assert_position(page, pinned=True) > 16
            now_button = page.locator("#timeline-snap-now")

            for hours in (2, 6, 24, 168):
                _pan_to_history(page)
                selected = page.locator(f'[data-timeline-hours="{hours}"]')
                selected.tap()
                expect(page.locator(".timeline-range-btn.is-active")).to_have_count(1)
                expect(selected).to_have_attribute("aria-pressed", "true")
                page.wait_for_function(
                    """hours => (
                      Date.parse(window.timelineTestState.data.window_end) -
                      Date.parse(window.timelineTestState.data.window_start)
                    ) === hours * 3600000""",
                    arg=hours,
                )
                assert _assert_position(page, pinned=True) > 16

            for zoomed in (False, True):
                if zoomed:
                    page.locator("#timeline-zoom-in").tap()
                    expect(page.locator(".timeline-range-btn.is-active")).to_have_count(0)
                    _assert_position(page, pinned=True)
                assert (page.evaluate("window.timelineTestState.zoom") > 1) is zoomed
                _pan_to_history(page)
                colors = now_button.evaluate(
                    r"""async button => {
                      await Promise.all(button.getAnimations().map(anim => anim.finished));
                      const {color, backgroundColor} = getComputedStyle(button);
                      return [color, backgroundColor].map(rgb => rgb.match(/\d+/g).map(Number));
                    }"""
                )
                assert contrast_ratio(*map(tuple, colors)) >= 4.5

                # Observe the browser's queued scroll after the tap while its refresh is pending.
                hold_timeline = True
                page.locator("#timeline-scroller").evaluate(
                    """scroller => {
                      window.nowScroll = false;
                      scroller.addEventListener('scroll', event => {
                        window.nowScroll = event.isTrusted;
                      }, {once: true});
                    }"""
                )
                with page.expect_request("**/api/timeline?hours=168"):
                    now_button.tap()
                page.wait_for_function("window.nowScroll")
                _assert_position(page, pinned=True)
                hold_timeline = False
                fulfill_timeline(held_requests.pop())

            _pan_to_history(page)
            page.set_viewport_size({"width": 1440, "height": 900})
            page.locator('[data-timeline-hours="2"]').click()
            expect(page.locator("#timeline-metric-util")).to_have_text("Active 2s · Idle 0m")
            assert page.locator("#timeline-scroller").evaluate(
                "scroller => scroller.scrollWidth === scroller.clientWidth"
            )
            _assert_position(page, pinned=True)
        finally:
            browser.close()
