"""Chromium verification of the Health History Report with synthetic API responses."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from nostromo_hq.static_assets import read_assembled_index_html, read_bundled_css, read_bundled_js
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests.test_metrics_llm_correlation import STATIC_DIR

WINDOWS = ("15m", "1h", "6h", "24h", "7d")


@pytest.mark.parametrize(("width", "height"), [(1440, 900), (390, 844)])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_report_in_chromium_preserves_layout_and_synchronizes_hover(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")
    points = [
        {"ts": 1_765_000_020, "load_1m": 0.6, "cpu_temp_c": 48, "host_mem_pct": 24},
        {"ts": 1_765_000_050, "load_1m": None, "cpu_temp_c": None, "host_mem_pct": 30},
        {"ts": 1_765_000_080, "load_1m": 4.2, "cpu_temp_c": 79, "host_mem_pct": 37},
    ]
    names = ("gemini-pro", "claude-sonnet", "gpt-5-codex", "gemini-flash", "claude-opus", "Other")
    stats = {"turns": 1, "total_tokens": 130, "output_tokens": 30}
    active_bucket = {
        "ts": points[1]["ts"],
        "turns": 6,
        "total_tokens": 780,
        "by_model": {name: stats for name in names},
        "by_provider": {
            "gemini": {"turns": 2, "total_tokens": 260, "output_tokens": 60},
            "openai": stats,
            "claude": {"turns": 2, "total_tokens": 260, "output_tokens": 60},
            "other": stats,
        },
    }
    models = [
        {
            "model": name,
            "provider": provider,
            **stats,
            "share_pct": 16.7 if index < 4 else 16.6,
            "is_other": name == "Other",
        }
        for index, (name, provider) in enumerate(
            zip(names, ("gemini", "claude", "openai", "gemini", "claude", "other"), strict=True)
        )
    ]
    assets = {
        "/": ("text/html", read_assembled_index_html(STATIC_DIR)),
        "/static/styles.css": ("text/css", read_bundled_css(STATIC_DIR)),
        "/static/app.js": ("application/javascript", read_bundled_js(STATIC_DIR)),
    }
    requests: set[tuple[str, str]] = set()
    empty_llm = False

    def serve(route) -> None:
        url = urlsplit(route.request.url)
        if url.path in assets:
            content_type, body = assets[url.path]
            route.fulfill(content_type=content_type, body=body)
            return
        window = parse_qs(url.query).get("window", ["24h"])[0]
        payloads = {
            "/api/metrics/report": {
                "window": window,
                "sample_count": 24 if window == "7d" else len(points),
                "buckets": (
                    [{"period_label": f"Period {index}", "sample_count": 1} for index in range(24)]
                    if window == "7d"
                    else []
                ),
            },
            "/api/metrics/history": {"window": window, "resolution_sec": 30, "points": points},
            "/api/metrics/llm-correlation": {
                "window": window,
                "resolution_sec": 30,
                "total_turns": 0 if empty_llm else 6,
                "total_tokens": 0 if empty_llm else 780,
                "models": [] if empty_llm else models,
                "buckets": [
                    active_bucket if index == 1 and not empty_llm else {"ts": point["ts"]}
                    for index, point in enumerate(points)
                ],
            },
        }
        if url.path in payloads:
            requests.add((url.path, window))
            route.fulfill(json=payloads[url.path])
        else:
            route.fulfill(status=404, json={})

    with sync_api.sync_playwright() as playwright:
        browser = _launch_chromium(playwright, tmp_path)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_default_timeout(4000)
            page.route("**/*", serve)
            page.add_init_script(f'localStorage.setItem("nostromo-hq-theme", "{theme}");')
            page.goto("http://dashboard.test/", timeout=8000)
            sync_api.expect(page.locator("html")).to_have_attribute("data-theme", theme)
            page.locator("#metrics-report-btn").evaluate("(button) => button.click()")
            for window in WINDOWS:
                page.locator(f'[data-report-window="{window}"]').click()
                count = 24 if window == "7d" else len(points)
                sync_api.expect(page.locator("#metrics-report-meta")).to_have_text(
                    f"{window} · {count} samples"
                )
                sync_api.expect(page.locator(".metrics-llm-svg")).to_have_count(2)
                assert all(
                    (f"/api/metrics/{endpoint}", window) in requests
                    for endpoint in ("report", "history", "llm-correlation")
                )
            page.locator('[data-llm-metric="turns"]').click()
            sync_api.expect(page.locator(".metrics-llm-svg").first).to_have_attribute(
                "aria-label", "LLM turns vs local CPU utilization over 7d"
            )
            page.locator('[data-llm-overlay="temp"]').click()
            sync_api.expect(page.locator(".metrics-llm-svg").first).to_have_attribute(
                "aria-label", "LLM turns vs local CPU temperature over 7d"
            )
            other_chip = page.locator(".metrics-llm-model-chip").filter(has_text="Other")
            sync_api.expect(other_chip).to_be_visible()

            overlay = page.locator(".metrics-llm-svg .metrics-chart-overlay").first
            overlay.scroll_into_view_if_needed()
            inspector = page.locator(".metrics-chart-inspector")
            before = inspector.bounding_box()
            chart_before = overlay.bounding_box()
            overlay.hover()
            assert inspector.bounding_box() == before
            assert overlay.bounding_box() == chart_before
            for label in ("CPU —", "Temp —", "RAM 30.0%", "LLM 6t", "Models"):
                sync_api.expect(inspector).to_contain_text(label)
            assert page.locator(".metrics-llm-svg .metrics-chart-crosshair").evaluate_all(
                "(lines) => lines.map(line => "
                "[line.classList.contains('hidden'), line.getAttribute('x1')])"
            ) == [[False, "321.0"], [False, "321.0"]]
            assert page.locator(".metrics-llm-hover-dot").evaluate(
                "(dot) => dot.classList.contains('hidden')"
            )

            body = page.locator("#metrics-report-body")
            assert body.evaluate("(el) => el.scrollWidth <= el.clientWidth")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.locator(".metrics-charts-section").evaluate(
                """(el) => [...el.querySelectorAll("*")].every(node =>
                    !["auto", "scroll"].includes(getComputedStyle(node).overflowY)
                    || node.scrollHeight <= node.clientHeight)"""
            )
            assert page.locator(".metrics-llm-switch-btn").evaluate_all(
                """(nodes) => nodes.every((node, i) => {
                    const r = node.getBoundingClientRect();
                    return r.x >= 0 && r.right <= innerWidth && nodes.slice(i + 1).every(other => {
                        const s = other.getBoundingClientRect();
                        return r.right <= s.left || s.right <= r.left
                            || r.bottom <= s.top || s.bottom <= r.top;
                    });
                })"""
            )

            table = page.locator(".metrics-report-table-wrap")
            sync_api.expect(table.locator("tbody tr")).to_have_count(24)
            table_height = table.evaluate("(el) => [el.scrollHeight, el.clientHeight]")
            assert table_height[0] <= table_height[1], f"Nested table scroll: {table_height}"
            assert body.evaluate("(el) => el.scrollWidth <= el.clientWidth")
            first_row = table.locator("tbody tr").first
            first_row.locator("td").first.hover()
            scroll_before = body.evaluate("(el) => el.scrollTop")
            background_before = page.evaluate("window.scrollY")
            page.mouse.wheel(0, 180)
            page.wait_for_function(
                "(before) => document.querySelector('#metrics-report-body').scrollTop > before",
                arg=scroll_before,
                polling=50,
            )
            assert page.evaluate("window.scrollY") == background_before

            page.clock.install()
            other_chip.dispatch_event("mouseover")
            page.clock.run_for(250)
            tooltip = page.locator("#nostromo-tooltip")
            assert not tooltip.is_visible()
            page.clock.run_for(100)
            sync_api.expect(tooltip).to_contain_text("Other (Other)")
            sync_api.expect(tooltip).to_be_visible()

            empty_llm = True
            page.locator('[data-report-window="15m"]').click()
            sync_api.expect(page.locator(".metrics-llm-svg")).to_have_count(1)
            sync_api.expect(page.locator(".metrics-llm-empty-note").first).to_contain_text(
                "No Cloud LLM activity"
            )
            sync_api.expect(page.locator(".metrics-llm-overlay-line")).to_be_visible()
        finally:
            browser.close()
