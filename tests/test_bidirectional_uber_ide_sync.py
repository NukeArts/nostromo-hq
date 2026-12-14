"""Unit tests for bidirectional Uber Chat <-> Antigravity IDE handoff & delta watermarks."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.ide_mirror import HANDOFF_MAX_UTF8_BYTES
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.uber_agent_io import TURN_1_PREAMBLE
from nostromo_hq.collectors.uber_handoff import build_uber_to_ide_handoff
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentAttachment, UberAgentMessage, UberAgentState
from tests._test_helpers import make_settings


def _write_ide_transcript(brain_dir: Path, conv_id: str, events: list[dict[str, object]]) -> Path:
    transcript = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(
        "\n".join(json.dumps(ev) for ev in events) + "\n",
        encoding="utf-8",
    )
    return transcript


def _seed_uber_chat(settings: DashboardSettings, state: UberAgentState) -> None:
    settings.uber_agent_chat_file.parent.mkdir(parents=True, exist_ok=True)
    settings.uber_agent_chat_file.write_text(
        json.dumps(state.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )


def test_handoff_to_ide_empty_populated_delta_ack_and_full_fallback(tmp_path: Path) -> None:
    """GET /handoff-to-ide and POST /handoff-to-ide/ack track delta watermarks accurately."""
    settings = make_settings(
        tmp_path,
        uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
        transcripts_dir=tmp_path / "cli-brain",
    )
    app = create_app(settings)
    client = TestClient(app)

    # Empty chat -> available=False
    empty_resp = client.get("/api/uber-agent/handoff-to-ide")
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["available"] is False
    assert empty_data["handoff_markdown"] == ""

    # Seed chat with an excluded handoff card, 2 visible turns, and valid/symlink uploads
    uploads_dir = settings.uber_agent_uploads_dir
    uploads_dir.mkdir(parents=True, exist_ok=True)
    valid_fname = "a" * 32 + ".png"
    valid_upload = uploads_dir / valid_fname
    valid_upload.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    outside_file = tmp_path / "secret.png"
    outside_file.write_bytes(b"\x89PNG\r\n\x1a\nsecret")
    symlink_fname = "b" * 32 + ".png"
    os.symlink(outside_file, uploads_dir / symlink_fname)

    initial_state = UberAgentState(
        conversation_id="uber-conv-77",
        messages=[
            UberAgentMessage(
                id="handoff-card-0",
                role="assistant",
                content="Imported IDE session xyz",
                timestamp="2026-12-13T21:00:00+01:00",
                is_handoff=True,
            ),
            UberAgentMessage(
                id="msg-1",
                role="user",
                content="Please check TKT-0113 and screenshot",
                timestamp="2026-12-13T21:05:00+01:00",
                attachments=[
                    UberAgentAttachment(
                        filename=valid_fname,
                        url=f"/api/uber-agent/uploads/{valid_fname}",
                        media_type="image/png",
                        size_bytes=12,
                        original_name="phone.png",
                    ),
                    UberAgentAttachment(
                        filename=symlink_fname,
                        url=f"/api/uber-agent/uploads/{symlink_fname}",
                        media_type="image/png",
                        size_bytes=14,
                        original_name="evil.png",
                    ),
                ],
            ),
            UberAgentMessage(
                id="msg-2",
                role="assistant",
                content="Checked TKT-0113 and TKT-0114 — all green.",
                timestamp="2026-12-13T21:05:12+01:00",
            ),
        ],
    )
    _seed_uber_chat(settings, initial_state)

    app2 = create_app(settings)
    client2 = TestClient(app2)

    resp = client2.get("/api/uber-agent/handoff-to-ide")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["conversation_id"] == "uber-conv-77"
    assert body["total_messages"] == 2
    assert body["new_messages_count"] == 2
    assert body["last_message_id"] == "msg-2"
    assert body["is_delta"] is False
    assert body["touched_tickets"] == ["TKT-0113", "TKT-0114"]
    assert body["attachment_paths"] == [str(valid_upload.resolve())]
    assert "Imported IDE session xyz" not in body["handoff_markdown"]
    assert "[Synced from nostromo-hq Uber Chat]" in body["handoff_markdown"]
    assert "Please check TKT-0113" in body["handoff_markdown"]

    # Reject invalid watermark / ide_conversation_id inputs
    bad_ack = client2.post(
        "/api/uber-agent/handoff-to-ide/ack",
        json={"last_message_id": "../escape"},
    )
    assert bad_ack.status_code == 400
    bad_ide_ack = client2.post(
        "/api/uber-agent/handoff-to-ide/ack",
        json={"last_message_id": "msg-2", "ide_conversation_id": "bad/id"},
    )
    assert bad_ide_ack.status_code == 400

    # Acknowledge sync watermark
    ack_resp = client2.post(
        "/api/uber-agent/handoff-to-ide/ack",
        json={"last_message_id": "msg-2", "ide_conversation_id": "ide-session-99"},
    )
    assert ack_resp.status_code == 200
    ack_data = ack_resp.json()
    assert ack_data["last_synced_to_ide_msg_id"] == "msg-2"
    assert ack_data["last_synced_to_ide_conv_id"] == "ide-session-99"
    assert ack_data["last_synced_to_ide_at"] is not None

    # Subsequent delta call sees 0 new turns
    delta_empty = client2.get("/api/uber-agent/handoff-to-ide").json()
    assert delta_empty["available"] is True
    assert delta_empty["is_delta"] is True
    assert delta_empty["new_messages_count"] == 0
    assert delta_empty["handoff_markdown"] == ""

    # ?full=true still returns the full recent tail
    full_resp = client2.get("/api/uber-agent/handoff-to-ide?full=true").json()
    assert full_resp["available"] is True
    assert full_resp["is_delta"] is False
    assert full_resp["new_messages_count"] == 2
    assert "Please check TKT-0113" in full_resp["handoff_markdown"]

    # Append 2 new turns and verify delta slices strictly to the new turns
    reloaded = UberAgentState.model_validate(
        json.loads(settings.uber_agent_chat_file.read_text(encoding="utf-8"))
    )
    reloaded.messages.extend(
        [
            UberAgentMessage(
                id="msg-3",
                role="user",
                content="Now inspect TKT-0115 from phone",
                timestamp="2026-12-13T21:10:00+01:00",
            ),
            UberAgentMessage(
                id="msg-4",
                role="assistant",
                content="Queued TKT-0115.",
                timestamp="2026-12-13T21:10:05+01:00",
            ),
        ]
    )
    _seed_uber_chat(settings, reloaded)
    client3 = TestClient(create_app(settings))
    delta_new = client3.get("/api/uber-agent/handoff-to-ide").json()
    assert delta_new["is_delta"] is True
    assert delta_new["since_message_id"] == "msg-2"
    assert delta_new["last_message_id"] == "msg-4"
    assert delta_new["new_messages_count"] == 2
    assert delta_new["touched_tickets"] == ["TKT-0115"]
    assert "Now inspect TKT-0115" in delta_new["handoff_markdown"]
    assert "Please check TKT-0113" not in delta_new["handoff_markdown"]


def test_handoff_to_ide_respects_utf8_byte_budget(tmp_path: Path) -> None:
    """Giant multibyte Uber Chat messages are cleanly bounded to <= 12 KiB UTF-8."""
    giant = "日本語🚀" * 4000
    state = UberAgentState(
        conversation_id="uber-giant",
        messages=[
            UberAgentMessage(
                id="m1",
                role="user",
                content="Summarize this",
                timestamp="2026-12-13T21:00:00+01:00",
            ),
            UberAgentMessage(
                id="m2",
                role="assistant",
                content=giant,
                timestamp="2026-12-13T21:00:05+01:00",
            ),
        ],
    )
    payload = build_uber_to_ide_handoff(state, uploads_dir=tmp_path / "uploads")
    assert payload.available is True
    assert len(payload.handoff_markdown.encode("utf-8")) <= HANDOFF_MAX_UTF8_BYTES


def test_handoff_from_ide_delta_watermark_avoids_duplicate_turns(tmp_path: Path) -> None:
    """Repeated handoff-from-ide for the same IDE session imports only newer delta turns."""
    brain_dir = tmp_path / "ide-brain"
    events_initial: list[dict[str, object]] = [
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "created_at": "2026-12-13T21:00:00Z",
            "content": "<USER_REQUEST>Initial IDE topic ALPHA</USER_REQUEST>",
        },
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "created_at": "2026-12-13T21:00:05Z",
            "content": "Initial IDE reply ALPHA",
        },
    ]
    _write_ide_transcript(brain_dir, "ide-conv-1", events_initial)

    settings = make_settings(
        tmp_path,
        uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
        ide_brain_dir=brain_dir,
        transcripts_dir=tmp_path / "cli-brain",
    )
    mgr = UberAgentManager(settings)
    first = mgr.handoff_from_ide(conversation_id="ide-conv-1")
    assert first.handoff_context is not None
    assert "Initial IDE topic ALPHA" in first.handoff_context
    assert first.last_ide_handoff_conv_id == "ide-conv-1"
    assert first.last_ide_handoff_msg_id is not None

    # Append 2 newer turns to the same IDE conversation
    events_updated = events_initial + [
        {
            "step_index": 3,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "created_at": "2026-12-13T21:05:00Z",
            "content": "<USER_REQUEST>Follow-up IDE topic BETA</USER_REQUEST>",
        },
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "created_at": "2026-12-13T21:05:05Z",
            "content": "Follow-up IDE reply BETA",
        },
    ]
    _write_ide_transcript(brain_dir, "ide-conv-1", events_updated)

    second = mgr.handoff_from_ide(conversation_id="ide-conv-1")
    assert second.handoff_context is not None
    assert "Follow-up IDE topic BETA" in second.handoff_context
    assert "Follow-up IDE reply BETA" in second.handoff_context
    assert "Initial IDE reply ALPHA" not in second.handoff_context
    # Body section after the header must only contain the new delta turns
    body_section = second.handoff_context.split("Continue seamlessly", 1)[1]
    assert "Initial IDE topic ALPHA" not in body_section


def test_frontend_single_chat_drawer_and_preamble_honesty(tmp_path: Path) -> None:
    """Drawer renders a single clean Uber Chat without IDE Live tabs or handoff clutter."""
    app = create_app(
        make_settings(
            tmp_path,
            uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
            transcripts_dir=tmp_path / "cli-brain",
        )
    )
    client = TestClient(app)
    html = client.get("/").text
    assert 'id="uber-agent-thread"' in html
    for removed_id in (
        "uber-mode-switcher",
        "uber-ide-pane",
        "uber-ide-handoff-btn",
        "uber-agent-copy-ide-btn",
    ):
        assert f'id="{removed_id}"' not in html
    assert "/sync-uber" in TURN_1_PREAMBLE

    repo_root = Path(__file__).resolve().parent.parent
    for rel in (
        "src/nostromo_hq/collectors/uber_handoff.py",
        "src/nostromo_hq/collectors/uber_cli_sync.py",
        "src/nostromo_hq/collectors/uber_agent.py",
        "src/nostromo_hq/static/js/uber-agent-messages.js",
        "src/nostromo_hq/static/js/uber-agent-drawer.js",
    ):
        line_count = len((repo_root / rel).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{rel} exceeded 800 lines ({line_count})"


def test_cli_transcript_sync_ingests_terminal_turns_without_duplicates(tmp_path: Path) -> None:
    """Option B: new agy --resume terminal turns appear in Uber Chat with zero duplication."""
    cli_brain = tmp_path / "cli-brain"
    settings = make_settings(
        tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json", transcripts_dir=cli_brain
    )
    conv_id = "cli-conv-88"

    initial_events: list[dict[str, object]] = [
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "created_at": "2026-12-13T21:00:00Z",
            "content": (
                "<USER_REQUEST>Phone prompt\n\n"
                "[Current nostromo-hq view: tab=overview]</USER_REQUEST>"
            ),
        },
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "created_at": "2026-12-13T21:00:04Z",
            "content": "Phone reply",
        },
    ]
    _write_ide_transcript(cli_brain, conv_id, initial_events)

    _seed_uber_chat(
        settings,
        UberAgentState(
            conversation_id=conv_id,
            messages=[
                UberAgentMessage(
                    id="web-1",
                    role="user",
                    content="Phone prompt",
                    timestamp="2026-12-13T21:00:00+01:00",
                ),
                UberAgentMessage(
                    id="web-2",
                    role="assistant",
                    content="Phone reply",
                    timestamp="2026-12-13T21:00:04+01:00",
                ),
            ],
        ),
    )

    client = TestClient(create_app(settings))
    # First state fetch baselines watermark at step-2 without duplicating existing web messages
    s1 = client.get("/api/uber-agent/state").json()
    assert len(s1["messages"]) == 2
    assert s1["last_cli_transcript_msg_id"] == "step-2"

    # Simulate user chatting in terminal via `uber-resume`
    updated_events = initial_events + [
        {
            "step_index": 3,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "status": "DONE",
            "created_at": "2026-12-13T21:10:00Z",
            "content": "<USER_REQUEST>Terminal follow-up from IDE</USER_REQUEST>",
        },
        {
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "status": "DONE",
            "created_at": "2026-12-13T21:10:05Z",
            "content": "Terminal reply synced to HQ!",
        },
    ]
    _write_ide_transcript(cli_brain, conv_id, updated_events)

    s2 = client.get("/api/uber-agent/state").json()
    assert len(s2["messages"]) == 4
    assert s2["messages"][2]["role"] == "user"
    assert s2["messages"][2]["content"] == "Terminal follow-up from IDE"
    assert s2["messages"][2]["origin"] == "terminal"
    assert s2["messages"][3]["role"] == "assistant"
    assert s2["messages"][3]["content"] == "Terminal reply synced to HQ!"
    assert s2["messages"][3]["origin"] == "terminal"
    assert s2["last_cli_transcript_msg_id"] == "step-4"

    # Second fetch is idempotent (no duplicates)
    s3 = client.get("/api/uber-agent/state").json()
    assert len(s3["messages"]) == 4


def test_terminal_lock_blocks_concurrent_web_turn_and_cleans_stale_lock(tmp_path: Path) -> None:
    """Active uber-resume lock returns 409 on web POST /message; dead PID lock auto-cleans."""
    settings = make_settings(
        tmp_path,
        uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
        transcripts_dir=tmp_path / "cli-brain",
    )
    conv_id = "cli-conv-lock"
    _seed_uber_chat(settings, UberAgentState(conversation_id=conv_id))
    lock_file = settings.uber_agent_chat_file.parent / "uber-terminal.lock"

    # Active PID lock -> terminal_active=True and POST /message returns 409
    lock_file.write_text(
        json.dumps({"pid": os.getpid(), "conversation_id": conv_id}),
        encoding="utf-8",
    )
    client = TestClient(create_app(settings))
    state_active = client.get("/api/uber-agent/state").json()
    assert state_active["terminal_active"] is True
    assert state_active["terminal_pid"] == os.getpid()

    conflict = client.post("/api/uber-agent/message", json={"message": "Hello from phone"})
    assert conflict.status_code == 409
    assert "uber-resume" in conflict.json()["detail"]

    # Dead PID lock -> auto-cleaned and terminal_active=False
    lock_file.write_text(
        json.dumps({"pid": 99999999, "conversation_id": conv_id}),
        encoding="utf-8",
    )
    state_clean = client.get("/api/uber-agent/state").json()
    assert state_clean["terminal_active"] is False
    assert state_clean["terminal_pid"] is None
    assert not lock_file.exists()
