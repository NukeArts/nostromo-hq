"""Unit and Playwright tests for TKT-0308: Mobile Crew Slot runtime legibility."""

from __future__ import annotations

import re
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewRunInfo, CrewRunsPayload
from tests._qa_workloads_viewport_harness import _launch_chromium, _require_chromium_glyphs
from tests._test_helpers import contrast_ratio

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _css(name: str) -> str:
    return (STATIC_DIR / "css" / name).read_text(encoding="utf-8")


def _extract_css_block(css: str, rule: str) -> str:
    pattern = re.compile(rf"{re.escape(rule)}\s*\{{")
    match = pattern.search(css)
    assert match is not None, f"Missing {rule} block"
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
    raise AssertionError(f"Unclosed {rule} block")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Test server on 127.0.0.1:{port} did not start within {timeout}s")


def test_mobile_crew_slot_css_rules_modularity_and_wcag_aa() -> None:
    """Verify responsive CSS rules, <= 800-line modularity, and dual-theme AA contrast."""
    agent_css = _css("agent-views.css")
    drawer_css = _css("project-overview-drawer.css")
    crew_css = _css("crew-slot-cards.css")
    tokens_css = _css("tokens.css")

    assert len(agent_css.splitlines()) <= 800
    assert len(drawer_css.splitlines()) <= 800
    assert agent_css.count("{") == agent_css.count("}")
    assert drawer_css.count("{") == drawer_css.count("}")

    # Desktop Overview card preserves 82px fixed height
    assert "height: 82px;" in crew_css

    # A narrow crew grid releases fixed height and lets the footer wrap.
    tablet_block = _extract_css_block(agent_css, "@container active-crew-grid (max-width: 1060px)")
    assert ".crew-slot-card.overview-crew-slot-card" in tablet_block
    assert "height: auto;" in tablet_block
    assert "max-height: none;" in tablet_block
    assert "flex-wrap: wrap;" in tablet_block
    assert "text-overflow: clip;" in tablet_block
    assert "white-space: normal;" in tablet_block
    assert "overflow-wrap: anywhere;" in tablet_block

    # <= 640px hides redundant worktree env on Overview and aligns elapsed right
    mobile_block = _extract_css_block(drawer_css, "@media (max-width: 640px)")
    assert ".crew-slot-card.overview-crew-slot-card .crew-slot-env" in mobile_block
    assert "display: none;" in mobile_block
    assert ".crew-slot-elapsed" in mobile_block
    assert "margin-left: auto;" in mobile_block

    # Verify WCAG AA >= 4.5:1 on both dark (:root) and light (html[data-theme="light"]) tokens
    light_section, dark_section = tokens_css.split(":root {", 1)
    light_tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_section))
    dark_tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", dark_section))

    for theme_name, palette in (("dark", dark_tokens), ("light", light_tokens)):
        for label, fg_tok, bg_tok in (
            ("runtime default", "--text-secondary", "--bg-input"),
            ("runtime codex", "--ok-text", "--ok-bg"),
            ("stage on card", "--info-text", "--bg-card"),
            ("elapsed on card", "--text-secondary", "--bg-card"),
            ("ticket key on card", "--text-primary", "--bg-card"),
            ("slot badge", "--info-text", "--info-bg"),
        ):
            ratio = contrast_ratio(palette[fg_tok], palette[bg_tok])
            assert ratio >= 4.5, f"{theme_name} {label} contrast {ratio:.2f}:1 < 4.5:1"


def _sample_live_crew_runs() -> list[dict[str, Any]]:
    """Build four deterministic live crew runs (long model+effort labels and empty runtime)."""
    started = (datetime.now(UTC) - timedelta(minutes=4, seconds=18)).isoformat()
    return [
        {
            "ticket_key": "TKT-9308",
            "project": "nostromo-hq",
            "title": "Fix mobile live Crew Slot cards cutting off runtime",
            "status": "running",
            "pid": 10001,
            "crew_id": "Crew 1",
            "current_stage": "DEV-C1",
            "source": "ui",
            "started_at": started,
            "stage_started_at": started,
            "active_engine": "agy",
            "active_model": "gemini-4-neon-medium",
            "active_effort": "medium",
            "worktree_path": "/tmp/wt/nostromo-hq/TKT-9308",
        },
        {
            "ticket_key": "TKT-9309",
            "project": "nostromo-hq",
            "title": "Verify Codex long runtime label wrapping",
            "status": "running",
            "pid": 10002,
            "crew_id": "Crew 2",
            "current_stage": "QA-C1",
            "source": "autopilot",
            "started_at": started,
            "stage_started_at": started,
            "active_engine": "codex",
            "active_model": "codex · gpt-6.2-sol",
            "active_effort": "high",
            "worktree_path": "/tmp/wt/nostromo-hq/TKT-9309",
        },
        {
            "ticket_key": "TKT-9310",
            "project": "nostromo-hq",
            "title": "Verify Claude Sonnet long runtime label wrapping",
            "status": "running",
            "pid": 10003,
            "crew_id": "Crew 3",
            "current_stage": "UI-C1",
            "source": "cli",
            "started_at": started,
            "stage_started_at": started,
            "active_engine": "agy",
            "active_model": "claude-sonnet-5-5-medium",
            "active_effort": "high",
            "worktree_path": "/tmp/wt/nostromo-hq/TKT-9310",
        },
        {
            "ticket_key": "TKT-9311",
            "project": "nostromo-hq",
            "title": "Verify card layout when runtime metadata is absent",
            "status": "running",
            "pid": 10004,
            "crew_id": "Crew 4",
            "current_stage": "BOSS-PLAN",
            "source": "ui",
            "started_at": started,
            "stage_started_at": started,
            "worktree_path": "/tmp/wt/nostromo-hq/TKT-9311",
        },
    ]


_MEASURE_CARDS_JS = r"""
(gridSelector) => {
  const grid = document.querySelector(gridSelector);
  if (!grid) return { error: `Missing grid ${gridSelector}` };
  const cards = Array.from(grid.querySelectorAll("button.crew-slot-card"));
  return {
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
    gridColumns: getComputedStyle(grid).gridTemplateColumns,
    cardCount: cards.length,
    cards: cards.map((card) => {
      const cardRect = card.getBoundingClientRect();
      const rt = card.querySelector(".crew-slot-runtime");
      const stage = card.querySelector(".crew-slot-stage");
      const elapsed = card.querySelector(".crew-slot-elapsed");
      const key = card.querySelector(".crew-slot-key");
      const slot = card.querySelector(".crew-slot-ident > .badge");
      const nestedInteractive = card.querySelectorAll("a, button").length;
      const measure = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return {
          text: (el.textContent || "").trim(),
          width: r.width,
          height: r.height,
          left: r.left,
          right: r.right,
          scrollWidth: el.scrollWidth,
          clientWidth: el.clientWidth,
          overflow: cs.overflow,
          textOverflow: cs.textOverflow,
          whiteSpace: cs.whiteSpace,
        };
      };
      return {
        ticketKey: card.getAttribute("data-ticket-key"),
        slot: card.getAttribute("data-crew-slot"),
        width: cardRect.width,
        height: cardRect.height,
        left: cardRect.left,
        right: cardRect.right,
        nestedInteractive,
        runtime: measure(rt),
        stage: measure(stage),
        elapsed: measure(elapsed),
        key: measure(key),
        slotBadge: measure(slot),
      };
    }),
  };
}
"""


def test_mobile_and_responsive_crew_slot_runtime_playwright(tmp_path: Path) -> None:
    """AC-1..5: Verify mobile (390x844), tablet (640-960), and desktop (1440x900) in dark/light."""
    playwright_sync = pytest.importorskip("playwright.sync_api")
    crew_payload = CrewRunsPayload(
        status="ok",
        max_concurrent_crews=4,
        runs=[CrewRunInfo(**r) for r in _sample_live_crew_runs()],
        standalone_runs=[],
    )

    settings = DashboardSettings(
        crew_state_dir=tmp_path / "crew-state",
        crew_log_dir=tmp_path / "crew-runs",
        telemetry_file=tmp_path / "runs.jsonl",
        workspaces_root=tmp_path / "workspaces",
        ide_brain_dir=tmp_path / "brain",
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli_transcripts",
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    app.state.crew_manager.list_runs = lambda: crew_payload.model_copy(deep=True)
    app.state.list_standalone_runs = lambda: []

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        _wait_for_port(port)
        base_url = f"http://127.0.0.1:{port}"
        with playwright_sync.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                page.goto(f"{base_url}/#overview", wait_until="domcontentloaded")
                page.wait_for_selector(
                    "#overview-active-crews-grid button.crew-slot-card",
                    state="visible",
                    timeout=10000,
                )
                _require_chromium_glyphs(page)

                def _open_view(view: str, theme: str, width: int, height: int) -> None:
                    page.set_viewport_size({"width": width, "height": height})
                    page.evaluate(
                        "(t) => document.documentElement.setAttribute('data-theme', t)",
                        theme,
                    )
                    page.locator(f"#tab-{view}").click()
                    grid_sel = (
                        "#overview-active-crews-grid"
                        if view == "overview"
                        else "#boss-active-crews-grid"
                    )
                    page.wait_for_selector(
                        f"{grid_sel} button.crew-slot-card",
                        state="visible",
                        timeout=10000,
                    )

                expected_runtime_labels = {
                    "TKT-9308": "gemini-4-neon-medium · medium",
                    "TKT-9309": "codex · gpt-6.2-sol · high",
                    "TKT-9310": "claude-sonnet-5-5-medium · high",
                }
                seeded_keys = {"TKT-9308", "TKT-9309", "TKT-9310", "TKT-9311"}

                # 1. Primary Mobile 390x844 across both views and both themes
                for theme in ("dark", "light"):
                    for view, grid_sel in (
                        ("overview", "#overview-active-crews-grid"),
                        ("boss", "#boss-active-crews-grid"),
                    ):
                        _open_view(view, theme, 390, 844)
                        data = page.evaluate(_MEASURE_CARDS_JS, grid_sel)
                        assert data["pageOverflow"] <= 0, (
                            f"{view}/{theme} 390px horizontal overflow: {data['pageOverflow']}px"
                        )
                        seeded_cards = [c for c in data["cards"] if c["ticketKey"] in seeded_keys]
                        assert len(seeded_cards) == 4

                        for card in seeded_cards:
                            assert card["height"] >= 44, f"{view}/{theme} card too short: {card}"
                            assert card["height"] <= 160, f"{view}/{theme} card bloated: {card}"
                            assert card["nestedInteractive"] == 0
                            for part_name in ("stage", "elapsed", "key", "slotBadge"):
                                part = card[part_name]
                                assert part is not None and part["text"], f"Missing {part_name}"
                                assert part["width"] > 0 and part["height"] > 0, (
                                    f"{view}/{theme} {card['ticketKey']} {part_name}: {part}"
                                )
                                assert part["right"] <= card["right"] + 1.5, (
                                    f"{view}/{theme} {part_name} clipped right: {part} vs {card}"
                                )
                            tkt = card["ticketKey"]
                            if tkt in expected_runtime_labels:
                                rt = card["runtime"]
                                assert rt is not None, f"Missing runtime on {tkt}"
                                assert rt["text"] == expected_runtime_labels[tkt]
                                assert rt["scrollWidth"] <= rt["clientWidth"] + 1, (
                                    f"{view}/{theme} runtime overflow on {tkt}: {rt}"
                                )
                                assert rt["right"] <= card["right"] + 1.5, (
                                    f"{view}/{theme} runtime right-clipped on {tkt}: {rt} vs {card}"
                                )
                                assert rt["textOverflow"] != "ellipsis"
                            else:
                                # Absent runtime card must not render empty chip or collapse
                                assert card["runtime"] is None

                        # Hover & focus zero-CLS check on first card
                        first_card = page.locator(f"{grid_sel} button.crew-slot-card").first
                        before_box = first_card.bounding_box()
                        first_card.hover()
                        after_hover = first_card.bounding_box()
                        first_card.focus()
                        after_focus = first_card.bounding_box()
                        assert before_box == after_hover == after_focus, (
                            f"{view}/{theme} hover/focus CLS: "
                            f"{before_box} -> {after_hover} -> {after_focus}"
                        )

                # 2. Boundary & tablet widths: 320px, 640px, 641px, 768px, 960px
                for width in (320, 640, 641, 768, 960):
                    for view, grid_sel in (
                        ("overview", "#overview-active-crews-grid"),
                        ("boss", "#boss-active-crews-grid"),
                    ):
                        _open_view(view, "dark", width, 844)
                        data = page.evaluate(_MEASURE_CARDS_JS, grid_sel)
                        assert data["pageOverflow"] <= 0, (
                            f"{view} {width}px overflow: {data['pageOverflow']}px"
                        )
                        for card in data["cards"]:
                            tkt = card["ticketKey"]
                            if tkt in expected_runtime_labels:
                                rt = card["runtime"]
                                assert rt is not None
                                assert rt["scrollWidth"] <= rt["clientWidth"] + 1, (
                                    f"{view} {width}px runtime overflow on {tkt}: {rt}"
                                )
                                assert rt["right"] <= card["right"] + 1.5, (
                                    f"{view} {width}px runtime right-clipped on {tkt}: {rt}"
                                )

                # 3. Desktop 1440x900 dark & light preserves 2-column grid and 82px Overview card
                for theme in ("dark", "light"):
                    _open_view("overview", theme, 1440, 900)
                    data = page.evaluate(_MEASURE_CARDS_JS, "#overview-active-crews-grid")
                    assert data["pageOverflow"] <= 0
                    assert len(data["gridColumns"].split()) == 2
                    for card in data["cards"]:
                        assert abs(card["height"] - 82.0) <= 1.0, (
                            f"Desktop {theme} overview card height drifted: {card['height']}"
                        )
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
