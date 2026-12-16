"""Tests for unified IDE <-> HQ Uber Chat auto-sync, Codex reset refresh, and audit row wrap."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.uber_handoff import build_uber_to_ide_handoff
from nostromo_hq.collectors.uber_ide_sync import (
    build_pending_ide_delta_context,
    select_active_interactive_ide_session,
    sync_ide_transcript_into_state,
)
from nostromo_hq.collectors.usage_quotas import _merge_codex_quotas
from nostromo_hq.collectors.usage_quotas_codex import CodexRateLimitSnapshot
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import QuotaBucket, QuotaSnapshot, UberAgentMessage, UberAgentState


def _write_transcript(brain_dir: Path, conv_id: str, events: list[dict[str, Any]]) -> Path:
    logs_dir = brain_dir / conv_id / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(ev) for ev in events) + "\n", encoding="utf-8")
    return path


def test_auto_follow_prefers_interactive_ide_over_newer_subagent(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    main_path = _write_transcript(
        brain_dir,
        "11111111-2222-3333-4444-555555555555",
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T17:00:00Z",
                "content": "<USER_REQUEST>\nHello from IDE\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-14T17:00:05Z",
                "response": "Hello back from IDE!",
            },
        ],
    )
    sub_path = _write_transcript(
        brain_dir,
        "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T17:05:00Z",
                "content": "Subagent task prompt without USER_REQUEST wrapper",
            }
        ],
    )
    os.utime(main_path, (1000, 1000))
    os.utime(sub_path, (2000, 2000))  # Newer mtime than main IDE session

    selected = select_active_interactive_ide_session(brain_dir)
    assert selected is not None
    assert selected[0] == "11111111-2222-3333-4444-555555555555"


def test_ide_sync_merges_turns_without_echo_loop_and_builds_delta_context(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    conv_id = "11111111-2222-3333-4444-555555555555"
    _write_transcript(
        brain_dir,
        conv_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T17:00:00Z",
                "content": "<USER_REQUEST>\nCheck fleet status\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-14T17:00:04Z",
                "content": "All 6 crews are healthy.",
            },
        ],
    )

    state = UberAgentState()
    mutated, sig = sync_ide_transcript_into_state(state, brain_dir=brain_dir, last_stat=None)
    assert mutated is True
    assert sig is not None
    assert state.ide_linked_conversation_id == conv_id
    assert len(state.messages) == 2
    assert all(m.origin == "ide" for m in state.messages)

    # Zero echo loop: IDE-originated turns MUST NOT be offered back to IDE via handoff-to-ide
    handoff = build_uber_to_ide_handoff(state, uploads_dir=tmp_path / "uploads")
    assert handoff.available is False
    assert handoff.new_messages_count == 0

    # Pending IDE delta context for next HQ phone turn includes both IDE turns
    delta_ctx, newest_id = build_pending_ide_delta_context(state)
    assert delta_ctx is not None
    assert "Check fleet status" in delta_ctx
    assert "All 6 crews are healthy." in delta_ctx
    assert newest_id == state.messages[-1].id

    # Once marked sent, no duplicate delta context is emitted
    state.last_ide_context_sent_msg_id = newest_id
    delta_again, _ = build_pending_ide_delta_context(state)
    assert delta_again is None

    # Adding a web/phone turn SHOULD be offered to IDE via handoff-to-ide
    state.messages.append(
        UberAgentMessage(
            id="web-msg-1",
            role="user",
            content="Deploy from Pixel 7a",
            timestamp="2026-12-14T17:02:00Z",
            origin="web",
        )
    )
    handoff2 = build_uber_to_ide_handoff(state, uploads_dir=tmp_path / "uploads")
    assert handoff2.available is True
    assert handoff2.new_messages_count == 1
    assert "Deploy from Pixel 7a" in handoff2.handoff_markdown
    assert "All 6 crews are healthy." not in handoff2.handoff_markdown


def test_ide_sync_notify_and_toggle_routes(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    conv_id = "22222222-3333-4444-5555-666666666666"
    _write_transcript(
        brain_dir,
        conv_id,
        [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-12-14T17:10:00Z",
                "content": "<USER_REQUEST>\nPing from IDE\n</USER_REQUEST>",
            }
        ],
    )
    settings = DashboardSettings(
        ide_brain_dir=brain_dir,
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "cli-brain",
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        r_notify = client.post(
            "/api/uber-agent/ide-sync/notify",
            json={"conversation_id": conv_id, "event": "stop"},
        )
        assert r_notify.status_code == 200
        body = r_notify.json()
        assert body["ide_linked_conversation_id"] == conv_id
        assert any(
            m["content"] == "Ping from IDE" and m["origin"] == "ide" for m in body["messages"]
        )

        r_off = client.post("/api/uber-agent/ide-sync/toggle", json={"enabled": False})
        assert r_off.status_code == 200
        assert r_off.json()["ide_auto_sync"] is False
        assert r_off.json()["ide_live_status"] == "unavailable"

        r_on = client.post("/api/uber-agent/ide-sync/toggle", json={"enabled": True})
        assert r_on.status_code == 200
        assert r_on.json()["ide_auto_sync"] is True


def test_codex_expired_5h_window_resets_to_100_percent() -> None:
    stale_5h = QuotaBucket(
        provider_group="OpenAI Codex (Plus)",
        window_label="Five Hour Limit Remaining",
        remaining_pct=25,
        used_pct=75,
        resets_at="2026-12-14T17:00:00Z",
        severity="warn",
    )
    active_weekly = QuotaBucket(
        provider_group="OpenAI Codex (Plus)",
        window_label="Weekly Limit Remaining",
        remaining_pct=88,
        used_pct=12,
        resets_at="2026-12-21T12:00:00Z",
        severity="ok",
    )
    codex_rl = CodexRateLimitSnapshot(
        1797267000.0,
        "2026-12-14T16:50:00Z",
        (active_weekly, stale_5h),
    )
    base = QuotaSnapshot(status="ok", fetched_at="2026-12-14T17:33:00Z", buckets=[])
    merged = _merge_codex_quotas(base, codex_rl, datetime(2026, 12, 14, 17, 33, 0, tzinfo=UTC))

    by_label = {b.window_label: b for b in merged.buckets}
    assert by_label["Five Hour Limit Remaining"].remaining_pct == 100
    assert by_label["Five Hour Limit Remaining"].used_pct == 0
    assert by_label["Five Hour Limit Remaining"].resets_at is None
    assert by_label["Five Hour Limit Remaining"].severity == "ok"
    assert by_label["Weekly Limit Remaining"].remaining_pct == 88
    assert by_label["Weekly Limit Remaining"].resets_at == "2026-12-21T12:00:00Z"


def test_audit_modal_primary_rows_allow_wrapping_without_overlap() -> None:
    css = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "nostromo_hq"
        / "static"
        / "css"
        / "audit-loop-shared.css"
    ).read_text(encoding="utf-8")
    block_start = css.index(".project-modal-sec-primary-row .project-modal-design-meta")
    block_end = css.index("}", block_start)
    block = css[block_start:block_end]
    assert "flex-wrap: wrap;" in block
    assert "flex-wrap: nowrap;" not in block
