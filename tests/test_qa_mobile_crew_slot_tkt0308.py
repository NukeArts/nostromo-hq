"""Live browser regressions for the live Crew Slot cards."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from threading import Thread
from typing import Any

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewRunInfo, CrewRunsPayload
from tests._qa_workloads_viewport_harness import _launch_chromium, _require_chromium_glyphs
from tests._test_helpers import contrast_ratio
from tests.test_mobile_crew_slot_runtime_tkt0308 import (
    _free_port,
    _sample_live_crew_runs,
    _wait_for_port,
)

LABELS = {
    "TKT-9308": "gemini-4-neon-medium · medium",
    "TKT-9309": "codex · gpt-6.2-sol · high",
    "TKT-9310": "claude-sonnet-5-5-medium · high",
}
PARTS = {
    "stage": ".crew-slot-stage",
    "elapsed": ".crew-slot-elapsed",
    "key": ".crew-slot-key",
    "slot": ".crew-slot-ident > .badge",
    "runtime": ".crew-slot-runtime",
}
MEASURE = """
(grid, selectors) => {
  const box = (el) => {
    const {x, y, width, height} = el.getBoundingClientRect();
    return [x, y, width, height];
  };
  const measurePart = (el, card) => {
    const style = getComputedStyle(el);
    const range = document.createRange();
    range.selectNodeContents(el);
    const textRects = [...range.getClientRects()];
    let background = null;
    let clippedBy = null;
    for (let ancestor = el; ancestor; ancestor = ancestor.parentElement) {
      const css = getComputedStyle(ancestor);
      if (!background && css.backgroundColor !== "rgba(0, 0, 0, 0)") {
        background = css.backgroundColor;
      }
      const {left, top, right, bottom} = ancestor.getBoundingClientRect();
      const bounds = textRects.some((r) =>
        (css.overflowX !== "visible" || ancestor === card) &&
          (r.left < left - 1 || r.right > right + 1) ||
        (css.overflowY !== "visible" || ancestor === card) &&
          (r.top < top - 1 || r.bottom > bottom + 1));
      if (bounds && !clippedBy) clippedBy = ancestor.className;
      if (ancestor === card) break;
    }
    return {
      text: el.textContent.trim(),
      lines: textRects.length,
      widths: [el.scrollWidth, el.clientWidth],
      clippedBy,
      color: style.color,
      background,
      box: box(el),
    };
  };
  return {
    overflow: document.documentElement.scrollWidth - window.innerWidth,
    columns: getComputedStyle(grid).gridTemplateColumns,
    cards: [...grid.querySelectorAll("button.crew-slot-card")].map((card) => ({
      key: card.dataset.ticketKey,
      box: box(card),
      interactive: card.querySelectorAll(
        "a, button, input, select, [tabindex], [role=button]"
      ).length,
      parts: Object.fromEntries(Object.entries(selectors).map(([name, selector]) => {
        const part = card.querySelector(selector);
        return [name, part ? measurePart(part, card) : null];
      })),
    })),
  };
}
"""


@pytest.fixture(scope="module")
def crew_dashboard(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, str]]:
    playwright = pytest.importorskip("playwright.sync_api")
    tmp = tmp_path_factory.mktemp("qa-crew-cards")
    runs = _sample_live_crew_runs()
    runs[1].update(
        current_stage="QA-C2+UI-GRADER-C2",
        started_at=(datetime.now(UTC) - timedelta(hours=12, minutes=54)).isoformat(),
    )
    runs[3].update(active_engine=" ", active_model=" \t ", active_effort="")
    payload = CrewRunsPayload(
        status="ok", max_concurrent_crews=4, runs=[CrewRunInfo(**run) for run in runs]
    )
    app = create_app(
        DashboardSettings(
            crew_state_dir=tmp / "state",
            crew_log_dir=tmp / "logs",
            telemetry_file=tmp / "runs.jsonl",
            workspaces_root=tmp / "workspaces",
            ide_brain_dir=tmp / "brain",
            uber_agent_chat_file=tmp / "chat.json",
            uber_agent_uploads_dir=tmp / "uploads",
            transcripts_dir=tmp / "transcripts",
            allow_insecure_bind=True,
        )
    )
    app.state.crew_manager.list_runs = lambda: payload.model_copy(deep=True)
    app.state.list_standalone_runs = lambda: []
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_for_port(port)
        with playwright.sync_playwright() as manager:
            browser = _launch_chromium(manager, tmp)
            try:
                yield browser, f"http://127.0.0.1:{port}"
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "Crew dashboard server failed to stop"


@pytest.fixture
def crew_page(crew_dashboard: tuple[Any, str]) -> Iterator[tuple[Any, str]]:
    browser, url = crew_dashboard
    page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
    page.set_default_timeout(8_000)
    try:
        yield page, url
    finally:
        page.close()


def _open(crew_page: tuple[Any, str], view: str) -> tuple[Any, Any]:
    page, url = crew_page
    page.goto(f"{url}/#{view}", wait_until="domcontentloaded")
    grid = page.locator(f"#{view}-active-crews-grid")
    grid.locator("button.crew-slot-card").first.wait_for()
    return page, grid


def _hex(rgb: str) -> str:
    return "#" + "".join(f"{int(channel):02x}" for channel in rgb[4:-1].split(", "))


@pytest.mark.parametrize("view", ["overview", "boss"])
def test_live_runtime_preserves_models_and_effort(crew_page: tuple[Any, str], view: str) -> None:
    _, grid = _open(crew_page, view)
    live_labels = grid.locator("button.crew-slot-card").evaluate_all(
        """cards => Object.fromEntries(cards.flatMap(card => {
          const label = card.querySelector(".crew-slot-runtime");
          return label ? [[card.dataset.ticketKey, label.textContent.trim()]] : [];
        }))"""
    )
    assert live_labels == LABELS


@pytest.mark.parametrize("view", ["overview", "boss"])
def test_card_glyphs_fit_across_responsive_boundaries(
    crew_page: tuple[Any, str], view: str
) -> None:
    page, grid = _open(crew_page, view)
    _require_chromium_glyphs(page)
    defects = []
    for theme in ("dark", "light"):
        if page.locator("html").get_attribute("data-theme") != theme:
            page.locator("#theme-toggle-btn").click()
            page.reload(wait_until="domcontentloaded")
            grid.locator("button.crew-slot-card").first.wait_for()
            assert page.locator("html").get_attribute("data-theme") == theme
            page.evaluate("document.fonts.ready")
        for width in (320, 390, 640, 641, 767, 768, 960, 961, 1030, 1128, 1129, 1130, 1131, 1440):
            page.set_viewport_size({"width": width, "height": 900 if width == 1440 else 844})
            metrics = grid.evaluate(MEASURE, PARTS)
            assert len(metrics["cards"]) == 4
            if metrics["overflow"]:
                defects.append((theme, width, "page overflow", metrics["overflow"]))
            ratios = []
            runtime_widths = []
            for card in metrics["cards"]:
                _, _, card_width, card_height = card["box"]
                assert card_height >= 44 and card["interactive"] == 0
                for name, part in card["parts"].items():
                    if name == "runtime" and card["key"] == "TKT-9311":
                        assert part is None
                        continue
                    assert part and part["text"] and part["lines"], (card["key"], name, part)
                    scroll, client = part["widths"]
                    if name == "runtime":
                        runtime_widths.append((scroll, client))
                    if part["clippedBy"] or scroll > client + 1:
                        defects.append(
                            (
                                theme,
                                width,
                                card["key"],
                                name,
                                part["text"],
                                card_width,
                                part["widths"],
                                part["clippedBy"],
                            )
                        )
                    ratios.append(contrast_ratio(_hex(part["color"]), _hex(part["background"])))
            delta = None
            if width in (390, 1440):
                target = grid.locator("button.crew-slot-card").first
                target.scroll_into_view_if_needed()
                before = [card["box"] for card in grid.evaluate(MEASURE, PARTS)["cards"]]
                target.hover()
                after_hover = [card["box"] for card in grid.evaluate(MEASURE, PARTS)["cards"]]
                target.focus()
                after_focus = [card["box"] for card in grid.evaluate(MEASURE, PARTS)["cards"]]
                delta = max(
                    abs(a - b)
                    for current in (after_hover, after_focus)
                    for prior_box, current_box in zip(before, current, strict=True)
                    for a, b in zip(prior_box, current_box, strict=True)
                )
                if delta:
                    defects.append((theme, width, "hover/focus geometry delta", delta))
            print(
                f"{view}/{theme}/{width}: overflow={metrics['overflow']}px "
                f"columns={metrics['columns']} heights={[c['box'][3] for c in metrics['cards']]} "
                f"runtime scroll/client={runtime_widths} minimum contrast={min(ratios):.2f}:1 "
                f"hover/focus delta={delta}"
            )
            if min(ratios) < 4.5:
                defects.append((theme, width, "minimum contrast", min(ratios)))
    assert not defects, "\n".join(map(str, defects))


@pytest.mark.parametrize("view", ["overview", "boss"])
def test_blank_runtime_preserves_ticking_timer_and_whole_card_tap(
    crew_page: tuple[Any, str], view: str
) -> None:
    page, grid = _open(crew_page, view)
    page.set_viewport_size({"width": 320, "height": 844})
    empty = grid.locator('button[data-ticket-key="TKT-9311"]')
    timer = empty.locator(PARTS["elapsed"])
    assert empty.locator(PARTS["runtime"]).count() == 0
    assert empty.locator(PARTS["stage"]).inner_text() == "Boss · Plan"
    assert empty.locator(PARTS["slot"]).inner_text() == "Crew 4"
    assert empty.locator(PARTS["key"]).inner_text() == "TKT-9311"
    before = timer.inner_text()
    page.wait_for_function(
        """([selector, previous]) => document.querySelector(selector)?.textContent !== previous""",
        arg=[f"#{view}-active-crews-grid [data-ticket-key='TKT-9311'] .crew-slot-elapsed", before],
    )
    assert timer.inner_text() != before
    empty.locator(PARTS["stage"]).tap()
    assert page.locator("#boss-tickets-notice").inner_text().startswith("Ticket TKT-9311 is active")
    assert page.evaluate("location.hash") == "#boss"
