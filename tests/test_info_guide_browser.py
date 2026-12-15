"""Exercise the Guide's scroll and history behavior in Chromium."""

from base64 import b64decode
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._static_bundle import read_app_js, read_index_html, read_styles_css

_PREVIEW_PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aJp8AAAAASUVORK5CYII="
)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("mobile", [True, False], ids=["mobile", "desktop"])
def test_info_sheets_layout_and_navigation(tmp_path: Path, theme: str, mobile: bool) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    assets = {
        "/": ("text/html", read_index_html()),
        "/static/styles.css": ("text/css", read_styles_css()),
        "/static/app.js": ("application/javascript", read_app_js()),
    }
    sheets = [
        {"id": f"sheet-{i}", "title": f"Reference {i}", "category": "roles", "tldr": "Summary"}
        for i in range(1, 19)
    ]
    gallery = [
        {
            "id": f"architecture-{i}",
            "title": f"Architecture {i}",
            "caption": "A printable reference.",
            "image_url": f"/api/projects/nostromo-meta/screenshots/nostromo-sheet{i}.png",
        }
        for i in range(1, 3)
    ]

    def serve(route: Any) -> None:
        path = urlsplit(route.request.url).path
        if path in assets:
            content_type, body = assets[path]
            route.fulfill(content_type=content_type, body=body)
        elif path == "/api/info-guide":
            route.fulfill(json={"sheets": sheets, "architecture_sheets": gallery})
        elif path.startswith("/api/info-guide/sheets/"):
            sheet = next(sheet for sheet in sheets if sheet["id"] == path.rsplit("/", 1)[-1])
            route.fulfill(json={**sheet, "content_md": "A long reference.\n\n" * 100})
        elif path.startswith("/api/projects/nostromo-meta/screenshots/"):
            route.fulfill(content_type="image/png", body=_PREVIEW_PNG)
        else:
            route.fulfill(json={})

    viewport = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
    with sync_api.sync_playwright() as playwright:
        browser = _launch_chromium(playwright, tmp_path)
        try:
            page = browser.new_page(viewport=viewport, has_touch=mobile)
            page.set_default_timeout(4000)
            page.route("**/*", serve)
            page.add_init_script(f'localStorage.setItem("nostromo-hq-theme", "{theme}");')
            page.goto("http://dashboard.test/")
            expect = sync_api.expect
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            dashboard_history = page.evaluate("history.state")
            page.locator("#header-info-guide-btn").click()
            page.locator("#ig-tab-sheets").click()

            panel = page.locator("#ig-panel-sheets")
            reader = page.locator("#ig-sheets-reader-pane")
            rows = page.locator(".ig-sheet-row")
            expect(page.locator(".ig-arch-card")).to_have_count(2)
            expect(page.locator(".ig-arch-thumb").first).to_have_js_property("naturalWidth", 1)
            expect(rows).to_have_count(18)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator("body").evaluate("body => getComputedStyle(body).overflowY") == (
                "hidden"
            )

            list_pane = page.locator("#ig-sheets-list-pane")
            scroll_height, client_height = list_pane.evaluate(
                "pane => [pane.scrollHeight, pane.clientHeight]"
            )
            if mobile:
                assert scroll_height == client_height
                assert client_height > viewport["height"]
                expect(reader).to_be_hidden()
                scroll_y = page.evaluate("scrollY")
                panel.hover()
                page.mouse.wheel(0, 100000)
                page.wait_for_function(
                    """() => {
                      const panel = document.getElementById("ig-panel-sheets");
                      return panel.scrollTop > 0 &&
                        panel.scrollTop + panel.clientHeight >= panel.scrollHeight - 1;
                    }"""
                )
                assert page.evaluate("scrollY") == scroll_y
                expect(rows.last).to_be_in_viewport()
                rows.last.tap()
                expect(page.locator("#ig-reader-title")).to_have_text("Reference 18")
                expect(reader).to_contain_text("A long reference.")
                back = page.locator("#ig-mobile-back-btn")
                reader.evaluate("pane => pane.scrollTop = pane.scrollHeight")
                expect(back).to_be_in_viewport()
                assert back.bounding_box()["height"] >= 36
                page.evaluate("history.back()")
                expect(panel).to_have_attribute("data-ig-mobile-view", "list")
                expect(page.locator("#info-guide-modal")).to_be_visible()

                rows.last.tap()
                expect(panel).to_have_attribute("data-ig-mobile-view", "reader")
                page.evaluate(
                    """window.guidePopstates = [];
                    addEventListener("popstate", event => guidePopstates.push(event.state));"""
                )
            else:
                assert 0 < client_height < scroll_height
                expect(reader).to_be_visible()
                expect(page.locator("#ig-reader-title")).to_have_text("Reference 1")
                rows.last.click()
                expect(page.locator("#ig-reader-title")).to_have_text("Reference 18")

            page.locator("#ig-modal-close").click()
            expect(page.locator("#info-guide-modal")).to_be_hidden()
            page.wait_for_function(
                "!history.state?.__hqInfoGuideModal && !history.state?.__hqInfoGuideMobileReader"
            )
            assert page.evaluate("history.state") == dashboard_history
            if mobile:
                assert page.evaluate("guidePopstates.length") == 1
        finally:
            browser.close()


@pytest.mark.parametrize(
    ("width", "height"),
    [(1440, 900), (960, 800), (390, 844)],
    ids=["desktop-1440", "tablet-960", "mobile-390"],
)
def test_header_guide_and_agent_specs_coexistence(
    tmp_path: Path,
    width: int,
    height: int,
) -> None:
    """Verify Guide, Quotas, Agent Specs, and Tickets wrap cleanly with zero overlap/clipping."""
    sync_api = pytest.importorskip("playwright.sync_api")
    assets = {
        "/": ("text/html", read_index_html()),
        "/static/styles.css": ("text/css", read_styles_css()),
        "/static/app.js": ("application/javascript", read_app_js()),
    }

    def serve(route: Any) -> None:
        path = urlsplit(route.request.url).path
        if path in assets:
            content_type, body = assets[path]
            route.fulfill(content_type=content_type, body=body)
        else:
            route.fulfill(json={})

    with sync_api.sync_playwright() as playwright:
        browser = _launch_chromium(playwright, tmp_path)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_default_timeout(4000)
            page.route("**/*", serve)
            page.goto("http://dashboard.test/")

            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            control_ids: tuple[str, ...] = (
                (
                    "#tickets-nav-btn",
                    "#agent-specs-nav-btn",
                    "#header-usage-quotas-btn",
                    "#header-info-guide-btn",
                    "#theme-toggle-btn",
                    "#refresh-btn",
                )
                if width <= 640
                else (
                    "#tickets-nav-btn",
                    "#agent-specs-nav-btn",
                    "#header-info-guide-btn",
                    "#theme-toggle-btn",
                    "#refresh-btn",
                )
            )
            boxes: list[tuple[str, dict[str, float]]] = []
            for selector in control_ids:
                locator = page.locator(selector)
                sync_api.expect(locator).to_be_visible()
                box = locator.bounding_box()
                assert box is not None, f"Missing bounding box for {selector}"
                assert box["width"] > 0 and box["height"] > 0
                assert box["x"] >= 0
                assert box["x"] + box["width"] <= width + 0.5, (
                    f"{selector} clipped right edge at {width}px: {box}"
                )
                if width <= 420:
                    assert box["height"] >= 36, f"{selector} mobile touch height < 36px: {box}"
                boxes.append((selector, box))

            for idx, (sel_a, a) in enumerate(boxes):
                for sel_b, b in boxes[idx + 1 :]:
                    overlap_x = min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"])
                    overlap_y = min(a["y"] + a["height"], b["y"] + b["height"]) - max(
                        a["y"], b["y"]
                    )
                    assert not (overlap_x > 1.0 and overlap_y > 1.0), (
                        f"Header controls overlap at {width}px: {sel_a} {a} vs {sel_b} {b}"
                    )
        finally:
            browser.close()
