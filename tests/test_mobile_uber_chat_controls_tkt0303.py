"""Backend & 390x844 mobile Playwright tests for TKT-0303 Uber Chat controls."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessageRequest
from tests._qa_workloads_viewport_harness import _launch_chromium

_MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _write_ide_transcript(brain_dir: Path, conv_id: str, events: list[dict[str, Any]]) -> Path:
    logs_dir = brain_dir / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(ev) for ev in events) + "\n", encoding="utf-8")
    return path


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


def test_reset_preserves_ide_watermark_and_syncs_only_future_turns(tmp_path: Path) -> None:
    """AC-2: reset() keeps IDE · Auto enabled without backfilling cleared IDE history."""
    brain_dir = tmp_path / "brain"
    conv_id = "11111111-2222-3333-4444-555555555555"
    initial_events: list[dict[str, Any]] = [
        {
            "step_index": 0,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "status": "DONE",
            "created_at": "2026-12-14T18:00:00Z",
            "content": "<USER_REQUEST>\nOld IDE question\n</USER_REQUEST>",
        },
        {
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "created_at": "2026-12-14T18:00:05Z",
            "content": "Old IDE answer",
        },
    ]
    transcript_path = _write_ide_transcript(brain_dir, conv_id, initial_events)

    settings = DashboardSettings(
        ide_brain_dir=brain_dir,
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli_transcripts",
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        state_before = client.get("/api/uber-agent/state").json()
        assert len(state_before["messages"]) == 2
        assert state_before["ide_auto_sync"] is True
        assert state_before["ide_linked_conversation_id"] == conv_id

        reset_resp = client.post("/api/uber-agent/reset")
        assert reset_resp.status_code == 200
        reset_data = reset_resp.json()
        assert reset_data["messages"] == []
        assert reset_data["ide_auto_sync"] is True
        assert reset_data["ide_linked_conversation_id"] == conv_id
        assert reset_data["last_ide_synced_msg_id"] is not None

        # Subsequent state poll must NOT backfill previously cleared IDE turns.
        polled = client.get("/api/uber-agent/state").json()
        assert polled["messages"] == []
        assert polled["ide_auto_sync"] is True

        # Even after a restart (fresh manager with _last_ide_transcript_stat=None), no backfill.
        fresh_mgr = UberAgentManager(settings)
        restarted_state = fresh_mgr.get_state()
        assert restarted_state.messages == []
        assert restarted_state.ide_linked_conversation_id == conv_id

        # A NEW future IDE turn MUST still sync cleanly.
        updated_events = [
            *initial_events,
            {
                "step_index": 2,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T18:05:00Z",
                "content": "<USER_REQUEST>\nFuture IDE question\n</USER_REQUEST>",
            },
            {
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-14T18:05:05Z",
                "content": "Future IDE answer",
            },
        ]
        _write_ide_transcript(brain_dir, conv_id, updated_events)
        st = transcript_path.stat()
        os.utime(transcript_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        after_future = client.get("/api/uber-agent/state").json()
        contents = [m["content"] for m in after_future["messages"]]
        assert contents == ["Future IDE question", "Future IDE answer"]


def test_reset_while_ide_transcript_running_preserves_watermark(tmp_path: Path) -> None:
    """AC-5 GÖDEL: Resetting while IDE · Auto has an active transcript does not backfill."""
    brain_dir = tmp_path / "brain"
    conv_id = "22222222-3333-4444-5555-666666666666"
    now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    _write_ide_transcript(
        brain_dir,
        conv_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": now_iso,
                "content": "<USER_REQUEST>\nActive IDE turn\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "created_at": now_iso,
                "tool_calls": [
                    {
                        "name": "run_command",
                        "arguments": {"toolSummary": "Running pytest"},
                    }
                ],
            },
        ],
    )
    settings = DashboardSettings(
        ide_brain_dir=brain_dir,
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli_transcripts",
        allow_insecure_bind=True,
    )
    mgr = UberAgentManager(settings)
    before = mgr.get_state()
    assert len(before.messages) == 1
    assert before.ide_live_status == "running"

    reset_state = mgr.reset()
    assert reset_state.messages == []
    assert reset_state.ide_linked_conversation_id == conv_id
    assert reset_state.last_ide_synced_msg_id is not None

    # Poll again while IDE transcript is still active/running: old message must stay cleared.
    polled = mgr.get_state()
    assert polled.messages == []


def test_force_reset_stops_active_turn_cleanly_without_orphans(tmp_path: Path) -> None:
    """AC-1: POST /api/uber-agent/reset?force=true stops an active turn and clears state."""
    started = threading.Event()
    stopped = threading.Event()

    async def blocking_runner(
        _argv: list[str],
        stop_event: asyncio.Event,
    ) -> AsyncIterator[str]:
        yield json.dumps({"type": "init", "session_id": "conv-active-reset"})
        yield json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "Streaming partial answer...",
                "delta": True,
            }
        )
        started.set()
        await stop_event.wait()
        stopped.set()

    settings = DashboardSettings(
        ide_brain_dir=tmp_path / "empty_brain",
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli_transcripts",
        allow_insecure_bind=True,
    )
    app = create_app(settings, uber_agent_runner=blocking_runner)

    with TestClient(app) as client:
        start_resp = client.post(
            "/api/uber-agent/message",
            json=UberAgentMessageRequest(message="Long running question").model_dump(),
        )
        assert start_resp.status_code == 202
        assert started.wait(timeout=3.0)

        # Standard reset without force still guards with 409.
        conflict = client.post("/api/uber-agent/reset")
        assert conflict.status_code == 409

        # Force reset stops the active turn and returns a clean empty state.
        force_resp = client.post("/api/uber-agent/reset?force=true")
        assert force_resp.status_code == 200
        data = force_resp.json()
        assert stopped.is_set()
        assert data["status"] == "idle"
        assert data["messages"] == []
        assert data["conversation_id"] is None
        assert data["partial_reply"] == ""
        assert data["active_steps"] == []


def test_mobile_390x844_uber_chat_new_chat_and_attach_playwright(tmp_path: Path) -> None:
    """AC-1..5 & DES-1..6: 390x844 Playwright verification of header + and composer Attach."""
    playwright_sync = pytest.importorskip("playwright.sync_api")

    brain_dir = tmp_path / "brain"
    conv_id = "33333333-4444-5555-6666-777777777777"
    _write_ide_transcript(
        brain_dir,
        conv_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T18:20:00Z",
                "content": "<USER_REQUEST>\nSeeded IDE message\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-14T18:20:03Z",
                "content": "Seeded IDE reply",
            },
        ],
    )

    sample_png = tmp_path / "mobile-screenshot.png"
    sample_png.write_bytes(_MINIMAL_PNG)

    turn_started = threading.Event()
    turn_stopped = threading.Event()

    async def blocking_runner(
        _argv: list[str],
        stop_event: asyncio.Event,
    ) -> AsyncIterator[str]:
        yield json.dumps({"type": "init", "session_id": "conv-mobile-pw"})
        yield json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "Working on mobile request...",
                "delta": True,
            }
        )
        turn_started.set()
        await stop_event.wait()
        turn_stopped.set()

    settings = DashboardSettings(
        ide_brain_dir=brain_dir,
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli_transcripts",
        telemetry_file=tmp_path / "runs.jsonl",
        workspaces_root=tmp_path / "workspaces",
        allow_insecure_bind=True,
    )
    app = create_app(settings, uber_agent_runner=blocking_runner)

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        _wait_for_port(port)
        with playwright_sync.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")

                # Open Uber Agent drawer on 390x844 mobile viewport.
                page.locator("#uber-agent-toggle-btn").click()
                drawer = page.locator("#uber-agent-drawer")
                drawer.wait_for(state="visible", timeout=5000)

                # Wait for seeded IDE messages to render.
                page.locator(".uber-user-bubble", has_text="Seeded IDE message").wait_for(
                    state="visible", timeout=5000
                )

                # DES-1: Header tap targets >= 36px, 6px gap, zero overlap/clipping, 0px overflow.
                header_metrics = page.evaluate(
                    """() => {
                        const rect = (id) => document.getElementById(id).getBoundingClientRect();
                        const drawer = document.getElementById('uber-agent-drawer');
                        const actions = document.querySelector('.uber-drawer-header-actions');
                        return {
                            drawerOverflow: drawer.scrollWidth - drawer.clientWidth,
                            ide: rect('uber-agent-ide-sync-btn'),
                            plus: rect('uber-agent-new-chat-btn'),
                            close: rect('uber-agent-close-btn'),
                            attach: rect('uber-agent-attach-btn'),
                            submit: rect('uber-agent-submit-btn'),
                            actionsGap: getComputedStyle(actions).gap,
                        };
                    }"""
                )
                assert header_metrics["drawerOverflow"] <= 0
                assert header_metrics["ide"]["height"] >= 36
                assert header_metrics["plus"]["width"] >= 36
                assert header_metrics["plus"]["height"] >= 36
                assert header_metrics["close"]["width"] >= 36
                assert header_metrics["close"]["height"] >= 36
                assert header_metrics["attach"]["width"] >= 36
                assert header_metrics["attach"]["height"] >= 36
                assert header_metrics["submit"]["width"] >= 36
                assert header_metrics["submit"]["height"] >= 36
                assert header_metrics["plus"]["left"] >= header_metrics["ide"]["right"] + 5
                assert header_metrics["close"]["left"] >= header_metrics["plus"]["right"] + 5
                assert header_metrics["close"]["right"] <= 390.5

                # DES-3 & DES-4: Distinct Attach icon + native <label for="uber-agent-file-input">.
                attach_meta = page.evaluate(
                    """() => {
                        const attach = document.getElementById('uber-agent-attach-btn');
                        const input = document.getElementById('uber-agent-file-input');
                        const plusBtn = document.getElementById('uber-agent-new-chat-btn');
                        const plusSvg = plusBtn.querySelector('svg').innerHTML;
                        const attachSvg = attach.querySelector('svg').innerHTML;
                        const isDistinct =
                            plusSvg.trim() !== attachSvg.trim() &&
                            !attachSvg.includes('M8 3v10M3 8h10');
                        return {
                            tag: attach.tagName,
                            htmlFor: attach.getAttribute('for'),
                            accept: input.getAttribute('accept'),
                            distinctIcon: isDistinct,
                        };
                    }"""
                )
                assert attach_meta["tag"] == "LABEL"
                assert attach_meta["htmlFor"] == "uber-agent-file-input"
                assert attach_meta["accept"] == "image/*,.png,.jpg,.jpeg,.webp"
                assert attach_meta["distinctIcon"] is True

                # Native file chooser opens on tap, and selecting the same file twice works.
                with page.expect_file_chooser(timeout=5000) as fc1:
                    page.locator("#uber-agent-attach-btn").click()
                fc1.value.set_files(str(sample_png))
                page.locator(".uber-attachment-item").first.wait_for(state="visible", timeout=5000)
                assert page.locator(".uber-attachment-item").count() == 1

                with page.expect_file_chooser(timeout=5000) as fc2:
                    page.locator("#uber-agent-attach-btn").click()
                fc2.value.set_files(str(sample_png))
                page.wait_for_function(
                    "() => document.querySelectorAll('.uber-attachment-item').length === 2",
                    timeout=5000,
                )

                # DES-2 (Idle): Tap '+' -> inline confirm ("Start fresh chat?"), Cancel focuses '+'.
                page.locator("#uber-agent-new-chat-btn").click()
                confirm_bar = page.locator("#uber-agent-reset-confirm")
                confirm_bar.wait_for(state="visible", timeout=5000)
                assert (
                    page.locator(".uber-reset-confirm-text").inner_text().strip()
                    == "Start fresh chat?"
                )
                page.locator("#uber-agent-reset-cancel-btn").click()
                confirm_bar.wait_for(state="hidden", timeout=5000)
                assert (
                    page.evaluate("() => document.activeElement && document.activeElement.id")
                    == "uber-agent-new-chat-btn"
                )

                # Tap '+' -> Confirm clears chat cleanly and stays empty across poll.
                page.locator("#uber-agent-new-chat-btn").click()
                confirm_bar.wait_for(state="visible", timeout=5000)
                page.locator("#uber-agent-reset-confirm-btn").click()
                page.locator('[data-uber-empty="true"]').wait_for(state="visible", timeout=5000)

                # DES-2 & DES-4 (Active Turn): '+' and Attach stay enabled while running.
                page.locator("#uber-agent-input").fill("Run long mobile turn")
                page.locator("#uber-agent-submit-btn").click()
                assert turn_started.wait(timeout=5.0)
                page.locator("#uber-agent-live-turn").wait_for(state="visible", timeout=5000)

                assert page.locator("#uber-agent-new-chat-btn").is_enabled() is True
                assert page.locator("#uber-agent-file-input").is_enabled() is True

                # Tap '+' while running -> context-aware copy & stays open across 1s poll tick.
                page.locator("#uber-agent-new-chat-btn").click()
                confirm_bar.wait_for(state="visible", timeout=5000)
                assert (
                    page.locator(".uber-reset-confirm-text").inner_text().strip()
                    == "Stop active turn & start fresh chat?"
                )
                confirm_metrics = page.evaluate(
                    """() => {
                        const rect = (id) => document.getElementById(id).getBoundingClientRect();
                        const drawer = document.getElementById('uber-agent-drawer');
                        const ok = rect('uber-agent-reset-confirm-btn');
                        const cancel = rect('uber-agent-reset-cancel-btn');
                        return {
                            drawerOverflow: drawer.scrollWidth - drawer.clientWidth,
                            okHeight: ok.height,
                            cancelHeight: cancel.height,
                        };
                    }"""
                )
                assert confirm_metrics["drawerOverflow"] <= 0
                assert confirm_metrics["okHeight"] >= 36
                assert confirm_metrics["cancelHeight"] >= 36

                # Wait across a 1s running poll tick: confirm bar must remain visible.
                page.wait_for_timeout(1200)
                assert confirm_bar.is_visible() is True

                # Confirm stops the active turn and resets cleanly to empty state.
                page.locator("#uber-agent-reset-confirm-btn").click()
                page.locator('[data-uber-empty="true"]').wait_for(state="visible", timeout=5000)
                assert turn_stopped.is_set()
                assert confirm_bar.is_hidden() is True
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
