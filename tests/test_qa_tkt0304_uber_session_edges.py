"""Cycle 1 GÖDEL probes for Uber Chat session transitions."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import uber_agent
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests._uber_session_fixtures import (
    _blocking_runner,
    _free_port,
    _instant_runner,
    _session_settings,
    _wait_for_port,
    _wait_idle,
    _write_ide_transcript,
)

API = "/api/uber-agent"


def test_rejected_forced_switch_keeps_current_turn_running(tmp_path: Path) -> None:
    started = threading.Event()
    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_blocking_runner(started))
    with TestClient(app) as client:
        turn = client.post(f"{API}/message", json={"message": "Keep this turn running"})
        assert turn.status_code == 202
        assert started.wait(timeout=3)
        active_id = turn.json()["active_session_id"]

        response = client.post(f"{API}/sessions/sess-deleted/switch", json={"stop_running": True})
        assert response.status_code == 404

        state = client.get(f"{API}/state").json()
        assert state["active_session_id"] == active_id
        assert state["status"] == "running"

        corrupt_archive = settings.uber_agent_sessions_dir / "sess-corrupt.json"
        corrupt_archive.write_text("{", encoding="utf-8")
        response = client.post(f"{API}/sessions/sess-corrupt/switch", json={"stop_running": True})
        assert response.status_code == 422
        assert client.get(f"{API}/state").json()["status"] == "running"


@pytest.mark.parametrize("invalid_consent", ["true", 1, None])
def test_switch_requires_a_json_boolean_to_authorize_stopping(
    tmp_path: Path, invalid_consent: str | int | None
) -> None:
    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(app) as client:
        response = client.post(
            f"{API}/sessions/sess-missing/switch", json={"stop_running": invalid_consent}
        )
        assert response.status_code == 422


def test_acknowledged_active_delete_survives_reload_after_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(app) as client:
        assert (
            client.post(f"{API}/message", json={"message": "Delete this thread"}).status_code == 202
        )
        deleted_id = _wait_idle(client)["active_session_id"]

        # Inject a failure only at the compatibility file's replacement boundary.
        original_write = uber_agent._atomic_write_bytes

        def fail_chat_write(path: Path, data: bytes) -> None:
            if path == settings.uber_agent_chat_file:
                raise OSError("QA fixture: active-state write unavailable")
            original_write(path, data)

        with monkeypatch.context() as patch:
            patch.setattr(uber_agent, "_atomic_write_bytes", fail_chat_write)
            deletion = client.delete(f"{API}/sessions/{deleted_id}")
            assert deletion.status_code == 500
            assert client.get(f"{API}/state").json()["active_session_id"] == deleted_id
            archive_dir = settings.uber_agent_sessions_dir
            assert (archive_dir / f"{deleted_id}.json").is_file()
            assert not list(archive_dir.glob(".*.deleting.*"))

    restarted_app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(restarted_app) as restarted:
        listing = restarted.get(f"{API}/sessions").json()
        assert listing["active_session_id"] == deleted_id
        assert restarted.delete(f"{API}/sessions/{deleted_id}").status_code == 200

    with TestClient(create_app(settings, uber_agent_runner=_instant_runner())) as restarted:
        listing = restarted.get(f"{API}/sessions").json()
        assert listing["active_session_id"] != deleted_id
        assert all(session["session_id"] != deleted_id for session in listing["sessions"])


def test_switch_does_not_report_old_ide_session_linked_when_pin_is_missing(tmp_path: Path) -> None:
    settings = _session_settings(tmp_path)
    pin_id = "aaaaaaaa-1111-2222-3333-444444444444"
    other_id = "bbbbbbbb-1111-2222-3333-444444444444"
    for conv_id, title, offset in [(pin_id, "Pinned IDE", -60.0), (other_id, "Other IDE", 0.0)]:
        path = _write_ide_transcript(
            settings.ide_brain_dir,
            conv_id,
            [
                {
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "status": "DONE",
                    "content": f"<USER_REQUEST>\n{title}\n</USER_REQUEST>",
                }
            ],
            mtime_offset=offset,
        )
        if conv_id == pin_id:
            pin_path = path

    app = create_app(settings, uber_agent_runner=_instant_runner())
    with TestClient(app) as client:
        initial = client.get(f"{API}/state").json()
        assert initial["ide_linked_conversation_id"] == other_id
        archived_id = initial["active_session_id"]
        assert client.post(f"{API}/reset").status_code == 200
        pinned = client.post(f"{API}/ide-sync/select", json={"conversation_id": pin_id})
        assert pinned.status_code == 200
        assert pinned.json()["ide_linked_conversation_id"] == pin_id
        pin_path.unlink()

        switched = client.post(f"{API}/sessions/{archived_id}/switch", json={})
        assert switched.status_code == 200
        assert switched.json()["ide_pinned_conversation_id"] == pin_id
        assert switched.json()["ide_linked_conversation_id"] is None
        listing = client.get(f"{API}/sessions").json()
        linked_ids = [
            session["conversation_id"]
            for session in listing["ide_sessions"]
            if session["is_linked"]
        ]
        assert other_id not in linked_ids


def test_mobile_back_dismisses_only_chats_sheet(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    settings = _session_settings(tmp_path)
    app = create_app(settings, uber_agent_runner=_instant_runner())
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_for_port(port)
        with playwright.sync_playwright() as runtime:
            browser = _launch_chromium(runtime, tmp_path)
            try:
                page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
                page.set_default_timeout(5_000)
                page.goto(f"http://127.0.0.1:{port}/", timeout=10_000)
                page.locator("#uber-agent-toggle-btn").click()
                page.locator("#uber-agent-sessions-btn").click()

                sheet = page.locator("#uber-agent-sessions-sheet")
                drawer = page.locator("#uber-agent-drawer")
                assert sheet.is_visible()
                page.go_back(timeout=5_000)
                sheet.wait_for(state="hidden")
                assert drawer.is_visible()
                assert page.locator("#uber-agent-sessions-btn").evaluate(
                    "(button) => button === document.activeElement"
                )
                page.go_back(timeout=5_000)
                drawer.wait_for(state="hidden")
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive()
