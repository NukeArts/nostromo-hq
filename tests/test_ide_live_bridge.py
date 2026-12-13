"""Unit tests for the direct Phone -> Antigravity IDE live bridge (/ide-bridge)."""

from __future__ import annotations

import json
import os
import socket
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _make_settings(tmp_path: Path) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        ide_brain_dir=tmp_path / "ide-brain",
    )


def _write_ide_transcript(brain_dir: Path, conv_id: str, events: list[dict[str, object]]) -> None:
    transcript = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(
        "\n".join(json.dumps(ev) for ev in events) + "\n",
        encoding="utf-8",
    )


def test_ide_bridge_disarmed_409_armed_socket_wake_and_history_merge(tmp_path: Path) -> None:
    """POST /ide-live/send requires an armed bridge, wakes Unix socket, and merges user bubbles."""
    settings = _make_settings(tmp_path)
    conv_id = "ide-bridge-conv-1"
    _write_ide_transcript(
        settings.ide_brain_dir,
        conv_id,
        [
            {
                "step_index": 1,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T21:00:00Z",
                "content": "<USER_REQUEST>Initial desktop prompt</USER_REQUEST>",
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T21:00:05Z",
                "content": "Desktop reply",
            },
        ],
    )

    client = TestClient(create_app(settings))

    # Unarmed by default -> bridge_armed=False and POST /send returns 409
    live0 = client.get(f"/api/uber-agent/ide-live?conversation_id={conv_id}").json()
    assert live0["bridge_armed"] is False
    conflict = client.post(
        "/api/uber-agent/ide-live/send",
        json={"conversation_id": conv_id, "message": "Hello from phone"},
    )
    assert conflict.status_code == 409

    # Bind a real Unix domain socket listener in a background thread to verify instant wakeup
    sock_path = tmp_path / "ide-bridge.sock"
    woke_event = threading.Event()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(2)
    server.settimeout(5.0)

    def _accept_once() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                conn.recv(128)
                conn.sendall(b'{"ok":true}\n')
            woke_event.set()
        except OSError:
            pass

    listener_thread = threading.Thread(target=_accept_once, daemon=True)
    listener_thread.start()

    try:
        (tmp_path / "ide-bridge.json").write_text(
            json.dumps(
                {
                    "conversation_id": conv_id,
                    "pid": os.getpid(),
                    "socket_path": str(sock_path),
                    "armed_at": "2026-12-13T21:01:00Z",
                    "state": "armed",
                }
            ),
            encoding="utf-8",
        )

        live1 = client.get(f"/api/uber-agent/ide-live?conversation_id={conv_id}").json()
        assert live1["bridge_armed"] is True
        assert live1["bridge_armed_at"] == "2026-12-13T21:01:00Z"

        send_resp = client.post(
            "/api/uber-agent/ide-live/send",
            json={"conversation_id": conv_id, "message": "Direct phone ping!"},
        )
        assert send_resp.status_code == 202
        send_body = send_resp.json()
        assert send_body["ok"] is True
        assert send_body["woke_listener"] is True
        assert send_body["conversation_id"] == conv_id
        assert woke_event.wait(timeout=3.0)

        # Phone-sent user bubble now appears chronologically inside GET /api/uber-agent/ide-live
        live2 = client.get(f"/api/uber-agent/ide-live?conversation_id={conv_id}").json()
        assert live2["messages"][-1]["role"] == "user"
        assert live2["messages"][-1]["content"] == "Direct phone ping!"

        # Inbox file contains the queued message for ide_bridge_wait.py
        inbox_lines = (tmp_path / "ide-bridge-inbox.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(inbox_lines) == 1
        assert json.loads(inbox_lines[0])["content"] == "Direct phone ping!"
    finally:
        server.close()
        listener_thread.join(timeout=2.0)


def test_ide_bridge_processing_grace_window_and_validation(tmp_path: Path) -> None:
    """Processing grace window keeps bridge armed for queued follow-ups; invalid input rejected."""
    settings = _make_settings(tmp_path)
    conv_id = "ide-bridge-conv-2"
    _write_ide_transcript(
        settings.ide_brain_dir,
        conv_id,
        [
            {
                "step_index": 1,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T21:00:00Z",
                "content": "<USER_REQUEST>Start</USER_REQUEST>",
            }
        ],
    )
    until = (
        (datetime.now(UTC) + timedelta(seconds=90))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    (tmp_path / "ide-bridge.json").write_text(
        json.dumps(
            {
                "conversation_id": conv_id,
                "pid": 0,
                "armed_at": "2026-12-13T21:00:00Z",
                "state": "processing",
                "processing_until": until,
            }
        ),
        encoding="utf-8",
    )

    client = TestClient(create_app(settings))
    live = client.get(f"/api/uber-agent/ide-live?conversation_id={conv_id}").json()
    assert live["bridge_armed"] is True

    queued = client.post(
        "/api/uber-agent/ide-live/send",
        json={"conversation_id": conv_id, "message": "Queued while busy"},
    )
    assert queued.status_code == 202
    assert queued.json()["woke_listener"] is False
    assert queued.json()["queued"] is True

    # Invalid conversation_id and whitespace-only message rejected cleanly
    assert (
        client.post(
            "/api/uber-agent/ide-live/send",
            json={"conversation_id": "../escape", "message": "hi"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/uber-agent/ide-live/send",
            json={"conversation_id": conv_id, "message": "   "},
        ).status_code
        == 400
    )


def test_ide_bridge_frontend_guardrails(tmp_path: Path) -> None:
    """Bridge composer renders cleanly with zero keydown/innerHTML and <= 800-line modules."""
    client = TestClient(create_app(_make_settings(tmp_path)))
    html = client.get("/").text
    for el_id in ("uber-ide-bridge-form", "uber-ide-bridge-input", "uber-ide-bridge-send-btn"):
        assert f'id="{el_id}"' in html

    repo_root = Path(__file__).resolve().parent.parent
    bridge_js = (repo_root / "src/nostromo_hq/static/js/38d3-uber-ide-bridge.js").read_text(
        encoding="utf-8"
    )
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "keydown"):
        assert forbidden not in bridge_js

    for rel in (
        "src/nostromo_hq/collectors/ide_bridge.py",
        "src/nostromo_hq/collectors/ide_mirror.py",
        "src/nostromo_hq/static/js/38d-uber-ide-mirror.js",
        "src/nostromo_hq/static/js/38d3-uber-ide-bridge.js",
        "src/nostromo_hq/static/css/23-uber-ide-mirror.css",
    ):
        lines = len((repo_root / rel).read_text(encoding="utf-8").splitlines())
        assert lines <= 800, f"{rel} exceeded 800 lines ({lines})"
