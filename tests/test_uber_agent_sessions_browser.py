"""Chromium coverage for the Uber Chat session switcher on mobile and desktop."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._uber_session_fixtures import (
    _free_port,
    _instant_runner,
    _session_settings,
    _wait_for_port,
    _wait_idle,
    _write_ide_transcript,
)


def test_playwright_mobile_and_desktop_chats_switcher(tmp_path: Path) -> None:
    """AC-3..AC-6: Mobile 390x844 & Desktop 1280x800 UI, switching, deleting, IDE pin, Esc."""
    brain_dir = tmp_path / "ide-brain"
    conv_id = "cccccccc-1111-2222-3333-444444444444"
    _write_ide_transcript(
        brain_dir,
        conv_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-15T05:10:00Z",
                "content": "<USER_REQUEST>\nIDE Playwright session\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-15T05:10:05Z",
                "content": "IDE Playwright reply",
            },
        ],
    )

    settings = _session_settings(tmp_path, ide_brain_dir=brain_dir)
    app = create_app(settings, uber_agent_runner=_instant_runner("Playwright mock reply"))

    # Seed enough saved chats to exercise an overflowing sheet.
    with TestClient(app) as client:
        for index in range(14):
            assert (
                client.post(
                    "/api/uber-agent/message", json={"message": f"Saved chat {index}"}
                ).status_code
                == 202
            )
            _wait_idle(client)
            assert client.post("/api/uber-agent/reset").status_code == 200
        assert (
            client.post(
                "/api/uber-agent/message", json={"message": "First saved thread"}
            ).status_code
            == 202
        )
        _wait_idle(client)
        assert client.post("/api/uber-agent/reset").status_code == 200
        assert (
            client.post(
                "/api/uber-agent/message", json={"message": "Second saved thread"}
            ).status_code
            == 202
        )
        _wait_idle(client)

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_for_port(port)
        pw_mod = pytest.importorskip("playwright.sync_api")
        with pw_mod.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                # 1. Mobile 390x844 checks
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)")

                header_metrics = page.evaluate(
                    """() => {
                        const header = document.querySelector('.uber-drawer-header');
                        const ids = [
                          'uber-agent-sessions-btn',
                          'uber-agent-ide-sync-btn',
                          'uber-agent-new-chat-btn',
                          'uber-agent-close-btn'
                        ];
                        const rects = ids.map((id) => {
                          const el = document.getElementById(id);
                          const r = el.getBoundingClientRect();
                          return {
                            id,
                            left: r.left,
                            right: r.right,
                            height: r.height,
                            hasTitle: el.hasAttribute('title'),
                          };
                        });
                        return {
                          overflow: header.scrollWidth - header.clientWidth,
                          docOverflow: document.documentElement.scrollWidth - window.innerWidth,
                          rects
                        };
                    }"""
                )
                assert header_metrics["overflow"] <= 0, f"Header overflow: {header_metrics}"
                assert header_metrics["docOverflow"] <= 0
                for rect in header_metrics["rects"]:
                    assert rect["height"] >= 36, f"Tap target too short on mobile: {rect}"
                    assert rect["hasTitle"] is False, f"Native title attr forbidden: {rect}"
                for a, b in zip(header_metrics["rects"], header_metrics["rects"][1:], strict=False):
                    assert a["right"] <= b["left"] + 1, f"Header buttons overlap: {a} vs {b}"

                # Open Chats sheet and verify structure
                page.click("#uber-agent-sessions-btn")
                page.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                page.wait_for_selector(".uber-session-row")

                sheet_check = page.evaluate(
                    """() => {
                        const sheet = document.getElementById('uber-agent-sessions-sheet');
                        const body = document.getElementById('uber-sessions-body');
                        const nestedButtons = sheet.querySelectorAll('button button').length;
                        const nativeTitles = sheet.querySelectorAll('[title]').length;
                        return {
                          overscroll: getComputedStyle(body).overscrollBehavior,
                          nestedButtons,
                          nativeTitles,
                          uberRows: sheet.querySelectorAll('.uber-session-row').length,
                          ideRows: sheet.querySelectorAll('.uber-ide-session-btn').length,
                        };
                    }"""
                )
                assert "contain" in sheet_check["overscroll"]
                assert sheet_check["nestedButtons"] == 0
                assert sheet_check["nativeTitles"] == 0
                assert sheet_check["uberRows"] >= 2
                assert sheet_check["ideRows"] >= 2  # Auto-follow + 1 IDE session
                for button_id in ("uber-sessions-new-chat-btn", "uber-sessions-close-btn"):
                    bounds = page.locator(f"#{button_id}").bounding_box()
                    assert bounds["height"] >= 36 and bounds["width"] >= 36, button_id

                # Switch to "First saved thread"
                page.locator(".uber-session-select", has_text="First saved thread").click()
                page.wait_for_selector("#uber-agent-sessions-sheet", state="hidden")
                page.wait_for_function(
                    "() => document.getElementById('uber-agent-thread')"
                    ".textContent.includes('First saved thread')"
                )

                # Reload and verify switched session persisted
                page.reload(wait_until="networkidle")
                page.click("#uber-agent-toggle-btn")
                page.wait_for_function(
                    "() => document.getElementById('uber-agent-thread')"
                    ".textContent.includes('First saved thread')"
                )

                # Pin IDE chat, then restore Auto-follow
                page.click("#uber-agent-sessions-btn")
                page.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                page.locator(f'.uber-ide-session-btn[data-ide-conversation-id="{conv_id}"]').click()
                page.wait_for_selector("#uber-agent-sessions-sheet", state="hidden")
                page.wait_for_function(
                    "() => document.getElementById('uber-agent-ide-sync-label')"
                    ".textContent.includes('Pin')"
                )

                page.click("#uber-agent-sessions-btn")
                page.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                page.click("#uber-ide-auto-follow-btn")
                page.wait_for_selector("#uber-agent-sessions-sheet", state="hidden")
                page.wait_for_function(
                    "() => document.getElementById('uber-agent-ide-sync-label')"
                    ".textContent.includes('Auto')"
                )

                # Delete inactive "Second saved thread"
                page.click("#uber-agent-sessions-btn")
                page.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                second_row = page.locator(".uber-session-row", has_text="Second saved thread")
                second_row.locator(".uber-session-delete").click()
                page.wait_for_function(
                    "() => !document.getElementById('uber-sessions-uber-list')"
                    ".textContent.includes('Second saved thread')"
                )

                # Esc closes sheet while keeping drawer open
                page.keyboard.press("Escape")
                page.wait_for_selector("#uber-agent-sessions-sheet", state="hidden")
                assert page.locator("#uber-agent-drawer:not(.hidden)").count() == 1
                page.close()

                # 2. Desktop 1280x800 Light mode check
                desktop = browser.new_page(viewport={"width": 1280, "height": 800})
                desktop.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                desktop.evaluate(
                    "() => document.documentElement.setAttribute('data-theme', 'light')"
                )
                desktop.click("#uber-agent-toggle-btn")
                desktop.wait_for_selector("#uber-agent-drawer:not(.hidden)")
                desktop.evaluate("window.scrollTo(0, 120)")
                dashboard_scroll = desktop.evaluate("window.scrollY")
                assert dashboard_scroll > 0
                desktop.click("#uber-agent-sessions-btn")
                desktop.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                light_bg = desktop.evaluate(
                    "() => getComputedStyle("
                    "document.getElementById('uber-agent-sessions-sheet')"
                    ").backgroundColor"
                )
                assert light_bg != "rgb(13, 17, 23)", "Light theme must not use dark background"
                rows = desktop.locator(".uber-session-row")
                rows.first.wait_for()
                second_row_before_hover = rows.nth(1).bounding_box()
                rows.first.locator(".uber-session-select").hover()
                assert rows.nth(1).bounding_box() == second_row_before_hover
                assert rows.first.locator(".uber-session-badge").count() <= 1

                desktop.mouse.wheel(0, 2500)
                desktop.wait_for_function(
                    "() => document.querySelector('#uber-sessions-body').scrollTop > 0"
                )
                desktop.mouse.move(80, 320)
                desktop.mouse.wheel(0, 1800)
                assert desktop.evaluate("window.scrollY") == dashboard_scroll
                desktop.locator("#uber-sessions-backdrop").click(position={"x": 80, "y": 320})
                desktop.locator("#uber-agent-sessions-sheet").wait_for(state="hidden")
                assert desktop.locator("#uber-agent-drawer").is_visible()
                assert desktop.locator("#uber-agent-sessions-btn").evaluate(
                    "(button) => button === document.activeElement"
                )
                assert desktop.evaluate("window.scrollY") == dashboard_scroll
                desktop.close()
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
