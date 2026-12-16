"""GÖDEL regression probes for mobile New Chat and IDE Auto reset boundaries."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests.test_mobile_uber_chat_controls_tkt0303 import (
    _free_port,
    _wait_for_port,
    _write_ide_transcript,
)

_CONVERSATION_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_OLD_PROMPT = "IDE prompt that New Chat must clear"


def _settings(tmp_path: Path) -> DashboardSettings:
    return DashboardSettings(
        ide_brain_dir=tmp_path / "brain",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli-transcripts",
        telemetry_file=tmp_path / "runs.jsonl",
        workspaces_root=tmp_path / "workspaces",
        allow_insecure_bind=True,
    )


def _seed_ide(settings: DashboardSettings) -> Path:
    return _write_ide_transcript(
        settings.ide_brain_dir,
        _CONVERSATION_ID,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "content": f"<USER_REQUEST>\n{_OLD_PROMPT}\n</USER_REQUEST>",
            },
        ],
    )


@pytest.fixture
def mobile_page(tmp_path: Path) -> Iterator[Any]:
    playwright = pytest.importorskip("playwright.sync_api")
    settings = _settings(tmp_path)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            log_level="error",
            timeout_graceful_shutdown=3,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_for_port(port)
        with playwright.sync_playwright() as session:
            browser = _launch_chromium(session, tmp_path)
            try:
                page = browser.new_page(
                    viewport={"width": 390, "height": 844},
                    has_touch=True,
                    is_mobile=True,
                    base_url=f"http://127.0.0.1:{port}",
                )
                page.set_default_timeout(5000)
                page.set_default_navigation_timeout(5000)
                yield page
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive(), "QA test server did not shut down"


def _open_drawer(page: Any) -> None:
    page.goto("/", wait_until="domcontentloaded")
    with page.expect_response("**/api/uber-agent/state"):
        page.locator("#uber-agent-toggle-btn").tap()


def test_empty_idle_new_chat_requires_confirmation(mobile_page: Any) -> None:
    page = mobile_page
    _open_drawer(page)
    page.locator('[data-uber-empty="true"]').wait_for()
    resets = []
    page.on("request", lambda request: resets.append(request) if "/reset" in request.url else None)

    page.locator("#uber-agent-new-chat-btn").tap()

    assert page.locator("#uber-agent-reset-confirm").is_visible()
    assert page.locator(".uber-reset-confirm-text").inner_text() == "Start fresh chat?"
    assert not resets


def test_cancel_and_duplicate_taps_during_delayed_reset(mobile_page: Any, tmp_path: Path) -> None:
    _seed_ide(_settings(tmp_path))
    page = mobile_page
    _open_drawer(page)
    old_prompt = page.locator("#uber-agent-thread").get_by_text(_OLD_PROMPT, exact=True)
    old_prompt.wait_for()
    plus = page.locator("#uber-agent-new-chat-btn")
    confirm = page.locator("#uber-agent-reset-confirm-btn")
    bar = page.locator("#uber-agent-reset-confirm")
    reset_routes = []
    page.route("**/api/uber-agent/reset", reset_routes.append)

    plus.tap()
    page.locator("#uber-agent-reset-cancel-btn").tap()
    bar.wait_for(state="hidden")
    assert plus.evaluate("(button) => button === document.activeElement")
    assert old_prompt.is_visible()
    assert not reset_routes

    plus.tap()
    with page.expect_request("**/api/uber-agent/reset"):
        confirm.tap()
    assert plus.is_disabled()
    assert confirm.is_disabled()

    for button in (plus, confirm):
        rect = button.bounding_box()
        assert rect is not None
        for _ in range(2):
            page.touchscreen.tap(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)

    assert bar.is_visible()
    assert len(reset_routes) == 1
    route = reset_routes[0]
    route.fulfill(response=route.fetch(timeout=5000))
    page.locator('[data-uber-empty="true"]').wait_for()
    assert plus.is_enabled()


def test_pre_reset_poll_cannot_repaint_cleared_chat(mobile_page: Any, tmp_path: Path) -> None:
    _seed_ide(_settings(tmp_path))
    page = mobile_page
    _open_drawer(page)
    old_prompt = page.locator("#uber-agent-thread").get_by_text(_OLD_PROMPT, exact=True)
    old_prompt.wait_for()

    state_url = "**/api/uber-agent/state"
    polls = []

    def hold_poll(route: Any) -> None:
        polls.append(route)
        page.evaluate("window.qaHeldUberPoll = true")

    page.route(state_url, hold_poll)
    page.locator("#uber-agent-new-chat-btn").tap()
    page.wait_for_function("() => window.qaHeldUberPoll === true")
    stale_poll = polls[0]
    stale_response = stale_poll.fetch(timeout=5000)
    assert stale_response.json()["messages"][0]["content"] == _OLD_PROMPT

    page.locator("#uber-agent-reset-confirm-btn").tap()
    empty_thread = page.locator('[data-uber-empty="true"]')
    empty_thread.wait_for()
    # Leave the next poll pending so it cannot hide a stale render.
    with page.expect_request(state_url):
        stale_poll.fulfill(response=stale_response)
    assert empty_thread.is_visible()
    assert old_prompt.is_hidden()


def test_ide_reset_preserves_watermark_while_transcript_is_temporarily_unavailable(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    transcript = _seed_ide(settings)
    hidden_transcript = transcript.with_suffix(".rotating")

    with TestClient(create_app(settings)) as client:
        before = client.get("/api/uber-agent/state").json()
        assert before["ide_auto_sync"]
        assert [message["content"] for message in before["messages"]] == [_OLD_PROMPT]

        transcript.rename(hidden_transcript)
        reset = client.post("/api/uber-agent/reset")
        assert reset.status_code == 200
        assert reset.json()["messages"] == []

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/uber-agent/state").json()["messages"] == []
        hidden_transcript.rename(transcript)
        after = client.get("/api/uber-agent/state").json()
        assert after["ide_auto_sync"]
        assert after["messages"] == []

        with transcript.open("a", encoding="utf-8") as file:
            file.write(
                '{"step_index":1,"source":"USER_EXPLICIT","type":"USER_INPUT",'
                '"status":"DONE","content":"<USER_REQUEST>Next IDE prompt</USER_REQUEST>"}\n'
            )
        after = client.get("/api/uber-agent/state").json()
        assert [message["content"] for message in after["messages"]] == ["Next IDE prompt"]


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_mobile_header_and_composer_targets_keep_geometry_on_hover(
    mobile_page: Any, theme: str
) -> None:
    page = mobile_page
    page.add_init_script(f"localStorage.setItem('nostromo-hq-theme', '{theme}')")
    _open_drawer(page)
    page.locator('[data-uber-empty="true"]').wait_for()
    assert page.locator("html").get_attribute("data-theme") == theme
    page.locator("#uber-agent-new-chat-btn").tap()
    targets = page.locator(
        ".uber-drawer-header-actions button, .uber-composer-actions button, "
        "#uber-agent-attach-btn, #uber-agent-reset-confirm button"
    )
    before = {target.get_attribute("id"): target.bounding_box() for target in targets.all()}

    header_buttons = [
        "uber-agent-sessions-btn",
        "uber-agent-ide-sync-btn",
        "uber-agent-new-chat-btn",
        "uber-agent-close-btn",
    ]
    assert set(header_buttons) <= before.keys()
    assert "uber-agent-attach-btn" in before
    for previous, following in zip(header_buttons, header_buttons[1:], strict=False):
        assert before[following]["x"] - (before[previous]["x"] + before[previous]["width"]) >= 5

    for target in targets.all():
        target.hover()
        assert [control.bounding_box() for control in targets.all()] == list(before.values())
        assert page.locator("#uber-agent-drawer").evaluate(
            "(el) => el.scrollWidth === el.clientWidth"
        )

    for target_id, rect in before.items():
        assert rect and rect["width"] >= 36 and rect["height"] >= 36, (target_id, rect)


def test_mobile_long_thread_keeps_scroll_inside_drawer(mobile_page: Any, tmp_path: Path) -> None:
    _write_ide_transcript(
        _settings(tmp_path).ide_brain_dir,
        _CONVERSATION_ID,
        [
            {
                "step_index": index,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "content": f"<USER_REQUEST>Message {index}: {'long thread ' * 60}</USER_REQUEST>",
            }
            for index in range(12)
        ],
    )
    page = mobile_page
    _open_drawer(page)
    thread = page.locator("#uber-agent-thread")
    page.wait_for_function(
        """() => {
            const thread = document.querySelector('#uber-agent-thread');
            return thread.scrollHeight > thread.clientHeight;
        }"""
    )
    page.locator("#uber-agent-new-chat-btn").tap()
    thread.evaluate("(el) => { el.scrollTop = 0; }")
    thread.hover()
    page.mouse.wheel(0, 320)
    page.wait_for_function("() => document.querySelector('#uber-agent-thread').scrollTop > 0")
    assert page.evaluate("() => window.scrollY") == 0
    assert page.locator("#uber-agent-reset-confirm").is_visible()
