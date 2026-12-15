"""Backend, security/GÖDEL, auth, and Playwright tests for TKT-0304 Uber Chat Sessions."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import stat
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.uber_agent_io import MAX_STATE_FILE_BYTES
from nostromo_hq.config import DashboardSettings
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._test_helpers import make_settings


def _session_settings(tmp_path: Path, **overrides: Any) -> DashboardSettings:
    defaults: dict[str, Any] = {
        "uber_agent_chat_file": tmp_path / "uber-agent-chat.json",
        "uber_agent_sessions_dir": tmp_path / "uber-agent-sessions",
        "uber_agent_uploads_dir": tmp_path / "uber-uploads",
        "transcripts_dir": tmp_path / "cli-brain",
        "ide_brain_dir": tmp_path / "ide-brain",
        "agy_bin": "/nonexistent/agy",
        "metrics_sample_interval_sec": 0.0,
    }
    defaults.update(overrides)
    return make_settings(tmp_path, **defaults)


def _write_ide_transcript(
    brain_dir: Path,
    conv_id: str,
    events: list[dict[str, Any]],
    *,
    mtime_offset: float = 0.0,
) -> Path:
    logs_dir = brain_dir / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(ev) for ev in events) + "\n", encoding="utf-8")
    if mtime_offset:
        now = time.time() + mtime_offset
        os.utime(path, (now, now))
    return path


def _instant_runner(reply: str = "Mock reply", conv_id: str = "cli-conv-1"):
    async def _run(_argv: list[str], _stop: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "init", "conversation_id": conv_id})
        yield json.dumps({"type": "result", "response": reply})

    return _run


def _blocking_runner(started: threading.Event):
    async def _run(_argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "init", "conversation_id": "cli-conv-running"})
        started.set()
        while not stop_event.is_set():
            await asyncio.sleep(0.02)

    return _run


def _wait_idle(client: TestClient, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get("/api/uber-agent/state").json()
        if data["status"] != "running":
            return data
        time.sleep(0.02)
    raise AssertionError("Uber Agent turn did not finish in time")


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


def test_reset_archives_non_empty_session_with_0600_and_avoids_empty_ghosts(
    tmp_path: Path,
) -> None:
    """AC-1: reset() archives non-empty chat with 0600 perms and avoids empty ghost files."""
    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_instant_runner("First answer"))
    with TestClient(app) as client:
        # Consecutive resets on an empty chat must NOT create ghost files.
        assert client.post("/api/uber-agent/reset").status_code == 200
        assert client.post("/api/uber-agent/reset").status_code == 200
        sessions_dir = settings.uber_agent_sessions_dir
        assert sessions_dir is not None
        assert not sessions_dir.exists() or list(sessions_dir.glob("*.json")) == []

        # Send a turn with view-context text in message to verify stripping in title.
        resp = client.post(
            "/api/uber-agent/message",
            json={
                "message": "Inspect crew health [Current nostromo-hq view: tab=overview]",
                "context": {"tab": "overview"},
            },
        )
        assert resp.status_code == 202
        after_turn = _wait_idle(client)
        first_sid = after_turn["active_session_id"]
        assert first_sid
        assert after_turn["title"] == "Inspect crew health"

        # Reset archives first session and creates a fresh empty session.
        reset_resp = client.post("/api/uber-agent/reset")
        assert reset_resp.status_code == 200
        fresh = reset_resp.json()
        assert fresh["active_session_id"] != first_sid
        assert fresh["messages"] == []

        saved_files = list(sessions_dir.glob("*.json"))
        assert len(saved_files) == 1
        assert saved_files[0].stem == first_sid
        mode = stat.S_IMODE(saved_files[0].stat().st_mode)
        assert mode == 0o600

        # Another reset on empty fresh session still leaves only 1 archived file.
        assert client.post("/api/uber-agent/reset").status_code == 200
        assert len(list(sessions_dir.glob("*.json"))) == 1


def test_switch_and_delete_sessions_including_running_turn_guards(tmp_path: Path) -> None:
    """AC-2 & AC-4: switch/delete lifecycle, 409 running guards, and stop_running=true."""
    started = threading.Event()
    turn_counter = {"n": 0}

    async def _scripted_runner(_argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        turn_counter["n"] += 1
        idx = turn_counter["n"]
        yield json.dumps({"type": "init", "conversation_id": f"conv-{idx}"})
        if idx == 3:
            started.set()
            while not stop_event.is_set():
                await asyncio.sleep(0.02)
            return
        yield json.dumps({"type": "result", "response": f"Answer #{idx}"})

    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_scripted_runner)
    with TestClient(app) as client:
        # Session 1
        assert (
            client.post("/api/uber-agent/message", json={"message": "Alpha topic"}).status_code
            == 202
        )
        s1 = _wait_idle(client)
        sid1 = s1["active_session_id"]

        # New chat -> Session 2
        assert client.post("/api/uber-agent/reset").status_code == 200
        assert (
            client.post("/api/uber-agent/message", json={"message": "Beta topic"}).status_code
            == 202
        )
        s2 = _wait_idle(client)
        sid2 = s2["active_session_id"]
        assert sid2 != sid1

        # List sessions returns both sorted newest-first
        listing = client.get("/api/uber-agent/sessions").json()
        assert listing["active_session_id"] == sid2
        listed_ids = [s["session_id"] for s in listing["sessions"]]
        assert listed_ids[:2] == [sid2, sid1]

        # Switch back to Session 1 cleanly
        switched = client.post(f"/api/uber-agent/sessions/{sid1}/switch", json={})
        assert switched.status_code == 200
        assert switched.json()["active_session_id"] == sid1
        assert switched.json()["messages"][0]["content"] == "Alpha topic"

        # Verify persistence across manager restart
        reloaded = UberAgentManager(settings).get_state()
        assert reloaded.active_session_id == sid1
        assert reloaded.messages[0].content == "Alpha topic"

        # Start a running turn on Session 1 (turn #3 blocks until stopped)
        assert (
            client.post("/api/uber-agent/message", json={"message": "Long running"}).status_code
            == 202
        )
        assert started.wait(timeout=3.0)

        # Switching without stop_running -> 409
        conflict_switch = client.post(f"/api/uber-agent/sessions/{sid2}/switch", json={})
        assert conflict_switch.status_code == 409

        # Deleting active running session -> 409
        conflict_del = client.delete(f"/api/uber-agent/sessions/{sid1}")
        assert conflict_del.status_code == 409

        # Switching WITH stop_running=true stops turn and switches to sid2
        forced_switch = client.post(
            f"/api/uber-agent/sessions/{sid2}/switch",
            json={"stop_running": True},
        )
        assert forced_switch.status_code == 200
        assert forced_switch.json()["active_session_id"] == sid2
        assert forced_switch.json()["status"] == "idle"

        # Delete inactive session sid1 -> succeeds
        del_inactive = client.delete(f"/api/uber-agent/sessions/{sid1}")
        assert del_inactive.status_code == 200
        assert del_inactive.json()["active_session_id"] == sid2

        # Delete active idle session sid2 (last remaining) -> falls back to fresh empty state
        del_active = client.delete(f"/api/uber-agent/sessions/{sid2}")
        assert del_active.status_code == 200
        assert del_active.json()["active_session_id"] != sid2
        assert del_active.json()["messages"] == []

        # Deleting nonexistent session -> 404
        assert client.delete("/api/uber-agent/sessions/sess-doesnotexist").status_code == 404


def test_delete_inactive_session_succeeds_while_active_turn_is_running(tmp_path: Path) -> None:
    """Deleting an inactive saved session succeeds even while another turn is running."""
    started = threading.Event()
    turn_idx = {"n": 0}

    async def _runner(_argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        turn_idx["n"] += 1
        if turn_idx["n"] == 1:
            yield json.dumps({"type": "result", "response": "Done"})
            return
        started.set()
        while not stop_event.is_set():
            await asyncio.sleep(0.02)

    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_runner)
    with TestClient(app) as client:
        assert (
            client.post("/api/uber-agent/message", json={"message": "Old chat"}).status_code == 202
        )
        old_sid = _wait_idle(client)["active_session_id"]

        assert client.post("/api/uber-agent/reset").status_code == 200
        assert (
            client.post("/api/uber-agent/message", json={"message": "Running chat"}).status_code
            == 202
        )
        assert started.wait(timeout=3.0)

        # Inactive session can be deleted cleanly while active turn is running.
        resp = client.delete(f"/api/uber-agent/sessions/{old_sid}")
        assert resp.status_code == 200
        assert resp.json()["status"] == "running"

        assert client.post("/api/uber-agent/stop").status_code == 200


def test_ide_pin_isolation_and_auto_follow_restore(tmp_path: Path) -> None:
    """AC-5: Pinning an IDE chat resists competing notify hooks; null restores auto-follow."""
    brain_dir = tmp_path / "ide-brain"
    conv_a = "aaaaaaaa-1111-2222-3333-444444444444"
    conv_b = "bbbbbbbb-1111-2222-3333-444444444444"
    _write_ide_transcript(
        brain_dir,
        conv_a,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-15T05:00:00Z",
                "content": "<USER_REQUEST>\nIDE chat Alpha\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-15T05:00:05Z",
                "content": "Alpha reply",
            },
        ],
        mtime_offset=-60.0,
    )
    _write_ide_transcript(
        brain_dir,
        conv_b,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-15T05:05:00Z",
                "content": "<USER_REQUEST>\nIDE chat Beta\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-15T05:05:05Z",
                "content": "Beta reply",
            },
        ],
    )

    settings = _session_settings(tmp_path, ide_brain_dir=brain_dir)
    app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(app) as client:
        # Initially auto-follows newest (conv_b)
        listing = client.get("/api/uber-agent/sessions").json()
        ide_ids = [item["conversation_id"] for item in listing["ide_sessions"]]
        assert conv_b in ide_ids and conv_a in ide_ids
        assert listing["ide_pinned_conversation_id"] is None

        # Pin conv_a
        pin_resp = client.post(
            "/api/uber-agent/ide-sync/select",
            json={"conversation_id": conv_a},
        )
        assert pin_resp.status_code == 200
        pinned_state = pin_resp.json()
        assert pinned_state["ide_auto_sync"] is True
        assert pinned_state["ide_pinned_conversation_id"] == conv_a
        assert pinned_state["ide_linked_conversation_id"] == conv_a
        assert any("Alpha reply" in m["content"] for m in pinned_state["messages"])

        # Competing IDE notify hook for conv_b MUST NOT hijack the pinned session!
        notify_resp = client.post(
            "/api/uber-agent/ide-sync/notify",
            json={"conversation_id": conv_b, "event": "stop"},
        )
        assert notify_resp.status_code == 200
        assert notify_resp.json()["ide_pinned_conversation_id"] == conv_a
        assert notify_resp.json()["ide_linked_conversation_id"] == conv_a

        # Selecting null restores auto-follow latest (conv_b)
        auto_resp = client.post(
            "/api/uber-agent/ide-sync/select",
            json={"conversation_id": None},
        )
        assert auto_resp.status_code == 200
        auto_state = auto_resp.json()
        assert auto_state["ide_pinned_conversation_id"] is None
        assert auto_state["ide_linked_conversation_id"] == conv_b


def test_godel_security_validation_symlinks_corrupt_oversized_and_auth(tmp_path: Path) -> None:
    """GÖDEL probes: ID validation, symlink/corrupt/oversized guards, and TKT-0309 auth."""
    settings = _session_settings(tmp_path)
    sessions_dir = settings.uber_agent_sessions_dir
    assert sessions_dir is not None
    sessions_dir.mkdir(parents=True, exist_ok=True)

    # Plant adversarial files in sessions_dir: symlink, corrupt JSON, oversized file
    outside = tmp_path / "secret.json"
    outside.write_text('{"active_session_id": "sess-evil"}', encoding="utf-8")
    os.symlink(outside, sessions_dir / "sess-symlink.json")
    (sessions_dir / "sess-corrupt.json").write_text("{not valid json", encoding="utf-8")
    oversized_path = sessions_dir / "sess-oversized.json"
    with oversized_path.open("wb") as fh:
        fh.seek(MAX_STATE_FILE_BYTES + 16)
        fh.write(b" ")

    app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(app) as client:
        # Listing must gracefully skip symlink, corrupt, and oversized files
        listing = client.get("/api/uber-agent/sessions")
        assert listing.status_code == 200
        assert listing.json()["sessions"] == []

        # Direct access to symlink -> 400
        assert (
            client.post("/api/uber-agent/sessions/sess-symlink/switch", json={}).status_code == 400
        )
        assert client.delete("/api/uber-agent/sessions/sess-symlink").status_code == 400

        # Direct access to corrupt & oversized -> 422
        assert (
            client.post("/api/uber-agent/sessions/sess-corrupt/switch", json={}).status_code == 422
        )
        assert (
            client.post("/api/uber-agent/sessions/sess-oversized/switch", json={}).status_code
            == 422
        )

        # Invalid session IDs -> 400
        assert client.post("/api/uber-agent/sessions/ab/switch", json={}).status_code == 400
        assert client.delete("/api/uber-agent/sessions/bad$id").status_code == 400

        # Extra fields on strict Pydantic schemas -> 422
        assert (
            client.post(
                "/api/uber-agent/sessions/sess-valid1/switch",
                json={"stop_running": False, "extra": 1},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/uber-agent/ide-sync/select",
                json={"conversation_id": "   "},
            ).status_code
            == 422
        )

    # TKT-0309 control-plane token auth enforcement
    auth_settings = _session_settings(tmp_path / "auth", auth_token="test-secret-token-304")
    auth_app = create_app(auth_settings, uber_agent_runner=_instant_runner())
    with TestClient(auth_app) as auth_client:
        assert auth_client.get("/api/uber-agent/sessions").status_code == 401
        assert (
            auth_client.post("/api/uber-agent/sessions/sess-1234/switch", json={}).status_code
            == 401
        )
        assert auth_client.delete("/api/uber-agent/sessions/sess-1234").status_code == 401
        assert (
            auth_client.post(
                "/api/uber-agent/ide-sync/select",
                json={"conversation_id": None},
            ).status_code
            == 401
        )
        headers = {"Authorization": "Bearer test-secret-token-304"}
        assert auth_client.get("/api/uber-agent/sessions", headers=headers).status_code == 200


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

    # Seed two saved Uber Chat sessions before launching server
    with TestClient(app) as client:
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
                desktop.click("#uber-agent-sessions-btn")
                desktop.wait_for_selector("#uber-agent-sessions-sheet:not(.hidden)")
                light_bg = desktop.evaluate(
                    "() => getComputedStyle("
                    "document.getElementById('uber-agent-sessions-sheet')"
                    ").backgroundColor"
                )
                assert light_bg != "rgb(13, 17, 23)", "Light theme must not use dark background"
                desktop.close()
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
