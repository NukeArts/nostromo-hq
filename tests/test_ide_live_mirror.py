"""Comprehensive unit, API, security, and frontend tests for TKT-0113 IDE Live Mirror."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.ide_mirror import (
    HANDOFF_MAX_UTF8_BYTES,
    IdeMirrorError,
    build_ide_handoff_snapshot,
    collect_ide_live_session,
)
from nostromo_hq.collectors.uber_agent import UberAgentError, UberAgentManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessageRequest, UberAgentState
from tests._static_bundle import materialized_app_js_path, materialized_styles_css_path

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def _write_transcript(
    brain_dir: Path,
    conversation_id: str,
    events: list[dict[str, Any]],
    *,
    mtime_epoch: float | None = None,
) -> Path:
    path = brain_dir / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(ev, ensure_ascii=False) for ev in events]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    if mtime_epoch is not None:
        os.utime(path, (mtime_epoch, mtime_epoch))
    return path


def _make_settings(tmp_path: Path, brain_dir: Path | None = None) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=tmp_path / "workspace",
        telemetry_file=tmp_path / "runs.jsonl",
        uber_agent_chat_file=tmp_path / "uber-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
        ide_brain_dir=brain_dir if brain_dir is not None else (tmp_path / "ide-brain"),
        metrics_history_db=tmp_path / "metrics.db",
        metrics_sample_interval_sec=0.0,
    )


def _contrast_ratio(hex1: str, hex2: str) -> float:
    def _lum(code: str) -> float:
        code = code.lstrip("#")
        channels = [int(code[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    l1, l2 = sorted((_lum(hex1), _lum(hex2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def test_settings_ide_brain_dir_env_and_backward_compat_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    custom_brain = tmp_path / "custom-ide-brain"
    monkeypatch.setenv("NOSTROMO_HQ_IDE_BRAIN_DIR", str(custom_brain))
    settings = DashboardSettings.from_env()
    assert settings.ide_brain_dir == custom_brain

    monkeypatch.setenv("NOSTROMO_HQ_IDE_BRAIN_DIR", "   ")
    fallback = DashboardSettings.from_env()
    assert fallback.ide_brain_dir == Path.home() / ".gemini" / "antigravity" / "brain"

    # Legacy persisted UberAgentState JSON without handoff_context / is_handoff still loads cleanly.
    legacy = {
        "conversation_id": "conv-legacy",
        "status": "idle",
        "messages": [
            {
                "id": "m1",
                "role": "user",
                "content": "Hello",
                "timestamp": "2026-12-13T10:00:00Z",
            }
        ],
    }
    state = UberAgentState.model_validate(legacy)
    assert state.handoff_context is None
    assert state.messages[0].is_handoff is False


def test_collect_ide_missing_and_empty_brain_dir(tmp_path: Path) -> None:
    missing_dir = tmp_path / "does-not-exist"
    settings = _make_settings(tmp_path, brain_dir=missing_dir)
    payload = collect_ide_live_session(settings)
    assert payload.available is False
    assert payload.status == "unavailable"
    assert payload.messages == []
    assert payload.available_sessions == []

    empty_dir = tmp_path / "empty-brain"
    empty_dir.mkdir()
    payload_empty = collect_ide_live_session(_make_settings(tmp_path, brain_dir=empty_dir))
    assert payload_empty.available is False
    assert payload_empty.status == "unavailable"


def test_transcript_parsing_strips_metadata_hides_thinking_and_formats_tools(
    tmp_path: Path,
) -> None:
    brain_dir = tmp_path / "brain"
    now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
    _write_transcript(
        brain_dir,
        "sess-alpha-1234",
        [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T17:55:00Z",
                "content": (
                    "<USER_REQUEST>\nFix the timeline zoom bug\n</USER_REQUEST>\n"
                    "<ADDITIONAL_METADATA>secret meta</ADDITIONAL_METADATA>\n"
                    "<CONTEXT_SUMMARY>internal summary</CONTEXT_SUMMARY>"
                ),
            },
            {
                "step_index": 1,
                "type": "USER_INPUT",
                "source": "SYSTEM",
                "status": "DONE",
                "created_at": "2026-12-13T17:55:01Z",
                "content": "Internal system injection should be ignored",
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T17:55:05Z",
                "thinking": "PRIVATE_CHAIN_OF_THOUGHT_MUST_NEVER_LEAK",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": "/home/secret/repo/src/app.py"}},
                    {
                        "name": "run_command",
                        "args": {"CommandLine": "uv run pytest", "toolSummary": "Run unit tests"},
                    },
                ],
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T17:55:08Z",
                "content": "Raw tool output",
            },
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T17:55:12Z",
                "thinking": "ANOTHER_HIDDEN_THOUGHT",
                "content": "Fixed the zoom math and verified all tests pass.",
            },
            {
                "step_index": 5,
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T17:56:00Z",
                "content": (
                    "Plain user prompt without tags\n"
                    "<ADDITIONAL_METADATA>strip me</ADDITIONAL_METADATA>"
                ),
            },
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T17:56:10Z",
                "content": "Done!",
            },
        ],
    )

    payload = collect_ide_live_session(_make_settings(tmp_path, brain_dir), now=now)
    assert payload.available is True
    assert payload.conversation_id == "sess-alpha-1234"
    assert payload.status == "idle"
    assert payload.session_title == "Fix the timeline zoom bug"
    assert len(payload.messages) == 4

    assert payload.messages[0].role == "user"
    assert payload.messages[0].content == "Fix the timeline zoom bug"
    assert "secret meta" not in payload.messages[0].content
    assert "internal summary" not in payload.messages[0].content

    assert payload.messages[1].role == "assistant"
    assert payload.messages[1].content == "Fixed the zoom math and verified all tests pass."
    step_labels = [s.label for s in payload.messages[1].steps]
    assert step_labels == ["read_file: app.py", "run_command: Run unit tests"]
    assert "/home/secret" not in json.dumps(payload.model_dump())
    assert "PRIVATE_CHAIN_OF_THOUGHT_MUST_NEVER_LEAK" not in json.dumps(payload.model_dump())
    assert "ANOTHER_HIDDEN_THOUGHT" not in json.dumps(payload.model_dump())

    assert payload.messages[2].role == "user"
    assert payload.messages[2].content == "Plain user prompt without tags"
    assert "strip me" not in payload.messages[2].content
    assert payload.messages[3].content == "Done!"


def test_tail_seek_large_multibyte_file_fast_and_safe(tmp_path: Path) -> None:
    """GÖDEL: >1.5 MiB transcript where 512 KiB seek lands mid-JSON and mid-UTF-8 multibyte."""
    brain_dir = tmp_path / "brain"
    path = brain_dir / "huge-session" / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)

    # Build > 1.5 MiB of JSONL padded with 3-byte/4-byte UTF-8 characters so the 512 KiB boundary
    # is guaranteed to split inside a line with multibyte sequences.
    multibyte_blob = ("日本語🚀é" * 200).strip()
    lines: list[str] = []
    for i in range(650):
        lines.append(
            json.dumps(
                {
                    "step_index": i * 2,
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": "2026-12-13T17:00:00Z",
                    "content": f"<USER_REQUEST>Turn {i} {multibyte_blob}</USER_REQUEST>",
                },
                ensure_ascii=False,
            )
        )
        lines.append(
            json.dumps(
                {
                    "step_index": i * 2 + 1,
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": "2026-12-13T17:00:01Z",
                    "content": f"Reply {i} {multibyte_blob}",
                },
                ensure_ascii=False,
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert path.stat().st_size > 1_500_000

    t0 = time.perf_counter()
    payload = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir),
        limit=10,
        now=datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC),
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 100.0, f"Tail seek too slow: {elapsed_ms:.1f} ms"
    assert payload.available is True
    assert len(payload.messages) == 10
    assert payload.messages[-1].role == "assistant"
    assert payload.messages[-1].content.startswith("Reply 649")
    assert payload.messages[-2].role == "user"
    assert payload.messages[-2].content.startswith("Turn 649")


def test_live_running_vs_idle_heuristics(tmp_path: Path) -> None:
    brain_dir = tmp_path / "brain"
    now = datetime(2026, 12, 13, 19, 0, 0, tzinfo=UTC)
    fresh_iso = (now - timedelta(seconds=20)).isoformat().replace("+00:00", "Z")
    stale_iso = (now - timedelta(seconds=120)).isoformat().replace("+00:00", "Z")

    # 1. Last event USER_INPUT fresh -> running
    _write_transcript(
        brain_dir,
        "s-user-fresh",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": fresh_iso,
                "content": "Are you there?",
            }
        ],
    )
    p1 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="s-user-fresh", now=now
    )
    assert p1.status == "running"
    assert p1.activity_ticker == "Thinking…"

    # 2. Last event USER_INPUT stale (>90s) -> idle
    _write_transcript(
        brain_dir,
        "s-user-stale",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": stale_iso,
                "content": "Old question",
            }
        ],
    )
    p2 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="s-user-stale", now=now
    )
    assert p2.status == "idle"
    assert p2.activity_ticker is None

    # 3. Last event GENERIC RUNNING fresh -> running
    _write_transcript(
        brain_dir,
        "s-generic-running",
        [
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": fresh_iso,
                "tool_calls": [{"name": "run_command", "args": {"toolSummary": "Run pytest"}}],
            },
            {
                "type": "GENERIC",
                "source": "MODEL",
                "status": "RUNNING",
                "created_at": fresh_iso,
                "content": "running...",
            },
        ],
    )
    p3 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="s-generic-running", now=now
    )
    assert p3.status == "running"
    assert p3.activity_ticker == "run_command: Run pytest"

    # 4. Last event PLANNER_RESPONSE with tool_calls & empty content fresh -> running
    _write_transcript(
        brain_dir,
        "s-planner-tools",
        [
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": fresh_iso,
                "tool_calls": [{"name": "edit_file", "args": {"Path": "/tmp/foo/bar.py"}}],
                "content": "",
            }
        ],
    )
    p4 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="s-planner-tools", now=now
    )
    assert p4.status == "running"
    assert p4.activity_ticker == "edit_file: bar.py"

    # 5. Last event PLANNER_RESPONSE with CANCELED status fresh -> idle
    _write_transcript(
        brain_dir,
        "s-planner-canceled",
        [
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "CANCELED",
                "created_at": fresh_iso,
                "content": "",
            }
        ],
    )
    p5 = collect_ide_live_session(
        _make_settings(tmp_path, brain_dir), conversation_id="s-planner-canceled", now=now
    )
    assert p5.status == "idle"


def test_available_sessions_top_five_and_api_security_fuzzing(tmp_path: Path) -> None:
    """AC-4 & GÖDEL: top 5 sessions, empty query param, traversal/null/symlink rejection."""
    brain_dir = tmp_path / "brain"
    base_ts = 1_797_100_000.0
    for idx in range(7):
        _write_transcript(
            brain_dir,
            f"session-{idx}",
            [
                {
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "status": "DONE",
                    "created_at": "2026-12-13T18:00:00Z",
                    "content": f"<USER_REQUEST>Session prompt {idx}</USER_REQUEST>",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "status": "DONE",
                    "created_at": "2026-12-13T18:00:05Z",
                    "content": f"Reply {idx}",
                },
            ],
            mtime_epoch=base_ts + idx * 10,
        )

    # Create an external secret transcript and symlink it inside brain_dir
    outside_dir = tmp_path / "outside-secret"
    outside_transcript = outside_dir / ".system_generated" / "logs" / "transcript.jsonl"
    outside_transcript.parent.mkdir(parents=True)
    outside_transcript.write_text(
        json.dumps(
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "content": "LEAKED_SECRET",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    os.symlink(outside_dir, brain_dir / "symlink-session")

    # Also create a valid session dir whose transcript.jsonl itself is a symlink
    symlink_file_dir = brain_dir / "symlink-file-session" / ".system_generated" / "logs"
    symlink_file_dir.mkdir(parents=True)
    os.symlink(outside_transcript, symlink_file_dir / "transcript.jsonl")

    app = create_app(_make_settings(tmp_path, brain_dir))
    client = TestClient(app)

    # Default GET returns newest non-symlink session and top 5 sessions
    resp = client.get("/api/uber-agent/ide-live?conversation_id=&limit=40")
    assert resp.status_code == 200
    data = resp.json()
    assert data["available"] is True
    assert data["conversation_id"] == "session-6"
    assert len(data["available_sessions"]) == 5
    assert [s["conversation_id"] for s in data["available_sessions"]] == [
        "session-6",
        "session-5",
        "session-4",
        "session-3",
        "session-2",
    ]
    assert "LEAKED_SECRET" not in resp.text

    # Select an older valid session
    older = client.get("/api/uber-agent/ide-live?conversation_id=session-1&limit=1")
    assert older.status_code == 200
    assert older.json()["conversation_id"] == "session-1"
    assert len(older.json()["messages"]) == 1

    # Fuzz invalid conversation_id values on BOTH GET and POST
    bad_ids = [
        "../outside-secret",
        "foo/bar",
        "foo\\bar",
        "..",
        ".",
        "a..b",
        "bad\x00null",
        "   ",
        "symlink-session",
        "symlink-file-session",
    ]
    for bad in bad_ids:
        get_bad = client.get("/api/uber-agent/ide-live", params={"conversation_id": bad})
        assert get_bad.status_code in {400, 404}, (
            f"GET accepted bad id {bad!r}: {get_bad.status_code}"
        )
        post_bad = client.post(
            "/api/uber-agent/handoff-from-ide",
            json={"conversation_id": bad},
        )
        assert post_bad.status_code in {400, 404}, (
            f"POST accepted bad id {bad!r}: {post_bad.status_code}"
        )

    # Nonexistent valid ID returns 404
    assert client.get("/api/uber-agent/ide-live?conversation_id=missing-123").status_code == 404
    assert (
        client.post(
            "/api/uber-agent/handoff-from-ide",
            json={"conversation_id": "missing-123"},
        ).status_code
        == 404
    )

    # Direct collector raises IdeMirrorError on invalid/symlinked IDs
    with pytest.raises(IdeMirrorError) as exc_info:
        collect_ide_live_session(
            _make_settings(tmp_path, brain_dir), conversation_id="symlink-session"
        )
    assert exc_info.value.status_code == 400


def test_handoff_utf8_cap_409_conflict_and_oneshot_prompt_injection(tmp_path: Path) -> None:
    """AC-5 & GÖDEL: <= 12 KiB UTF-8 cap on giant message, 409 while running, one-shot consume."""
    brain_dir = tmp_path / "brain"
    giant_multibyte = "日本語🚀" * 4000  # ~40 KiB UTF-8
    _write_transcript(
        brain_dir,
        "giant-conv",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T18:10:00Z",
                "content": "<USER_REQUEST>Earlier question</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T18:10:05Z",
                "thinking": "MUST_NOT_APPEAR_IN_HANDOFF",
                "content": giant_multibyte,
            },
        ],
    )

    settings = _make_settings(tmp_path, brain_dir)
    payload = collect_ide_live_session(settings, conversation_id="giant-conv")
    handoff_ctx, summary_md = build_ide_handoff_snapshot(payload)
    assert len(handoff_ctx.encode("utf-8")) <= HANDOFF_MAX_UTF8_BYTES
    assert "MUST_NOT_APPEAR_IN_HANDOFF" not in handoff_ctx
    assert "giant-co" in summary_md

    # Test UberAgentManager handoff persistence, one-shot prompt prepend, and 409 while running.
    captured_prompts: list[str] = []
    release_turn = asyncio.Event()

    async def fake_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        prompt_idx = argv.index("-p") + 1
        captured_prompts.append(argv[prompt_idx])
        yield json.dumps({"type": "init", "conversation_id": "uber-conv-1"}) + "\n"
        if len(captured_prompts) == 1:
            await release_turn.wait()
        yield json.dumps({"type": "agent_response", "delta": "Continued cleanly."}) + "\n"
        yield json.dumps({"type": "result", "result": "Continued cleanly."}) + "\n"

    async def _exercise() -> None:
        mgr = UberAgentManager(settings, runner=fake_runner)
        handed = mgr.handoff_from_ide(conversation_id="giant-conv")
        assert handed.handoff_context is not None
        assert len(handed.handoff_context.encode("utf-8")) <= HANDOFF_MAX_UTF8_BYTES
        assert len(handed.messages) == 1
        assert handed.messages[0].is_handoff is True
        assert handed.messages[0].role == "assistant"

        # Persisted to disk — verify reload retains handoff_context & is_handoff
        reloaded = UberAgentManager(settings, runner=fake_runner)
        assert reloaded.get_state().handoff_context == handed.handoff_context
        assert reloaded.get_state().messages[0].is_handoff is True

        # Turn 1 consumes & clears handoff_context; while running, handoff returns 409
        await reloaded.start_turn(UberAgentMessageRequest(message="Finish the fix"))
        with pytest.raises(UberAgentError) as conflict_err:
            reloaded.handoff_from_ide(conversation_id="giant-conv")
        assert conflict_err.value.status_code == 409

        release_turn.set()
        for _ in range(50):
            if reloaded.get_state().status != "running":
                break
            await asyncio.sleep(0.02)

        assert reloaded.get_state().status == "idle"
        assert reloaded.get_state().handoff_context is None
        assert "[Imported Antigravity IDE conversation context]" in captured_prompts[0]
        assert "Finish the fix" in captured_prompts[0]

        # Turn 2 must NOT duplicate handoff_context
        await reloaded.start_turn(UberAgentMessageRequest(message="Second follow-up"))
        for _ in range(50):
            if reloaded.get_state().status != "running":
                break
            await asyncio.sleep(0.02)
        assert "[Imported Antigravity IDE conversation context]" not in captured_prompts[1]
        assert "Second follow-up" in captured_prompts[1]

    asyncio.run(_exercise())


def test_handoff_endpoint_404_on_missing_ide_session_and_200_on_valid(tmp_path: Path) -> None:
    empty_brain = tmp_path / "empty-brain"
    empty_brain.mkdir()
    app_empty = create_app(_make_settings(tmp_path, empty_brain))
    client_empty = TestClient(app_empty)
    assert client_empty.post("/api/uber-agent/handoff-from-ide").status_code == 404

    brain = tmp_path / "valid-brain"
    _write_transcript(
        brain,
        "valid-conv-42",
        [
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "status": "DONE",
                "created_at": "2026-12-13T18:20:00Z",
                "content": "<USER_REQUEST>Build IDE live mirror</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "status": "DONE",
                "created_at": "2026-12-13T18:20:08Z",
                "content": "Working on it now.",
            },
        ],
    )
    app = create_app(_make_settings(tmp_path, brain))
    client = TestClient(app)
    resp = client.post("/api/uber-agent/handoff-from-ide", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["handoff_context"] is not None
    assert "Build IDE live mirror" in body["handoff_context"]
    assert body["messages"][-1]["is_handoff"] is True


class _GuardrailHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.title_attrs: list[str] = []
        self.checkboxes: list[str] = []
        self.btn_primaries: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        el_id = attr_map.get("id") or ""
        if el_id:
            self.ids.add(el_id)
        if "title" in attr_map:
            self.title_attrs.append(f"{tag}#{el_id}")
        if tag == "input" and (attr_map.get("type") or "").lower() == "checkbox":
            self.checkboxes.append(el_id)
        cls_tokens = (attr_map.get("class") or "").split()
        if "btn-primary" in cls_tokens and el_id.startswith("uber-"):
            self.btn_primaries.append(el_id)


def test_frontend_guardrails_css_tokens_wcag_and_file_size_limits(tmp_path: Path) -> None:
    """AC-8 & DES-3: Zero hex/rgb/999px, WCAG AA Dark/Light, zero XSS, files <= 800 lines."""
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)
    html = client.get("/").text

    parser = _GuardrailHtmlParser()
    parser.feed(html)
    assert parser.title_attrs == []
    assert parser.btn_primaries == []
    for req_id in (
        "uber-mode-switcher",
        "uber-mode-tab-chat",
        "uber-mode-tab-ide",
        "uber-ide-live-dot",
        "uber-chat-thread-wrap",
        "uber-ide-pane",
        "uber-ide-session-bar",
        "uber-ide-session-title",
        "uber-ide-session-select",
        "uber-ide-status-meta",
        "uber-ide-activity-bar",
        "uber-ide-thread",
        "uber-ide-scroll-bottom-btn",
        "uber-composer-dock",
        "uber-ide-action-dock",
        "uber-ide-handoff-btn",
    ):
        assert req_id in parser.ids, f"Missing IDE mirror DOM id: {req_id}"

    # Check dedicated CSS file strictly uses var(--...) with zero hex/rgb/999px
    ide_css_path = STATIC_DIR / "css" / "23-uber-ide-mirror.css"
    ide_css = ide_css_path.read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", ide_css) is None
    assert re.search(r"\brgba?\s*\(", ide_css) is None
    assert "border-radius: 999px" not in ide_css
    assert "border-radius: 50%" in ide_css

    # Check dual-theme WCAG AA contrast (>= 4.5:1) on IDE Mirror token pairings
    full_css = materialized_styles_css_path().read_text(encoding="utf-8")
    light_block = re.findall(r'html\[data-theme="light"\]\s*\{([^}]+)\}', full_css)[0]
    dark_block = re.findall(r"\n:root\s*\{([^}]+)\}", full_css)[0]
    light_tok = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", light_block))
    dark_tok = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", dark_block))

    for theme_name, tok in (("dark", dark_tok), ("light", light_tok)):
        for fg, bg in (
            ("--text-primary", "--bg-card"),
            ("--text-secondary", "--bg-input"),
            ("--text-muted", "--bg-card"),
            ("--accent-ink", "--accent-strong"),
            ("--info-text", "--info-bg"),
            ("--info-text", "--bg-card"),
        ):
            ratio = _contrast_ratio(tok[fg], tok[bg])
            assert ratio >= 4.5, f"{theme_name} {fg} on {bg} contrast {ratio:.2f} < 4.5"

    # Check JS module guardrails: zero innerHTML, zero dynamic <input>/<a>, zero keydown
    ide_js_path = STATIC_DIR / "js" / "38d-uber-ide-mirror.js"
    ide_js = ide_js_path.read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "keydown"):
        assert forbidden not in ide_js
    assert re.search(r'(?:createElement|el)\s*\(\s*["\'](?:input|a)["\']', ide_js) is None
    assert "title" not in re.findall(r'setAttribute\s*\(\s*["\']([^"\']+)["\']', ide_js)

    # Verify all new/modified files stay <= 800 lines
    for rel_path in (
        "src/nostromo_hq/config.py",
        "src/nostromo_hq/models/ide_mirror.py",
        "src/nostromo_hq/models/agents.py",
        "src/nostromo_hq/collectors/ide_mirror.py",
        "src/nostromo_hq/collectors/uber_agent.py",
        "src/nostromo_hq/routes/operations.py",
        "src/nostromo_hq/static/partials/07-uber-agent-drawer.html",
        "src/nostromo_hq/static/css/23-uber-ide-mirror.css",
        "src/nostromo_hq/static/js/38d-uber-ide-mirror.js",
        "src/nostromo_hq/static/js/33-build-uber-message-node.js",
        "src/nostromo_hq/static/js/34-close-uber-agent-drawer.js",
    ):
        line_count = len((REPO_ROOT / rel_path).read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{rel_path} exceeds 800 lines ({line_count})"


_NODE_IDE_MIRROR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const code = fs.readFileSync(appJsPath, "utf8");

let innerHtmlSets = 0;
const byId = Object.create(null);
const fetchLog = [];
const activeIntervals = new Map();
let nextIntervalId = 1;

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toArray() { return Array.from(set); },
  };
}

function makeNode(tag, id = "", classes = []) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    id,
    value: "",
    disabled: false,
    scrollTop: 0,
    scrollHeight: 200,
    clientHeight: 200,
    scrollWidth: 360,
    clientWidth: 360,
    style: {},
    dataset: {},
    parentElement: null,
    parentNode: null,
    classList: makeClassList(classes),
    children,
    childNodes: children,
    get className() { return node.classList.toArray().join(" "); },
    set className(v) {
      node.classList = makeClassList(String(v || "").split(/\s+/).filter(Boolean));
    },
    get textContent() {
      if (node._text !== undefined) return node._text;
      return children.map((c) => c.textContent || "").join("");
    },
    set textContent(v) {
      children.length = 0;
      node._text = String(v === null || v === undefined ? "" : v);
    },
    get firstChild() { return children[0] || null; },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlSets += 1; },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11) {
        for (const sub of [...child.childNodes]) node.appendChild(sub);
        child.childNodes.length = 0;
        return child;
      }
      if (node._text !== undefined) delete node._text;
      child.parentNode = node;
      child.parentElement = node;
      children.push(child);
      if (child.id) byId[child.id] = child;
      return child;
    },
    removeChild(child) {
      const idx = children.indexOf(child);
      if (idx >= 0) {
        children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
      }
      return child;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "id") { node.id = String(v); byId[node.id] = node; }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      const e = Object.assign({
        target: node,
        currentTarget: node,
        preventDefault() {},
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
    },
    focus() { documentMock.activeElement = node; },
    click() { node.dispatchEvent({ type: "click" }); },
    scrollTo(opts) { if (opts && typeof opts.top === "number") node.scrollTop = opts.top; },
    querySelector(sel) {
      function walk(curr) {
        for (const c of curr.children || []) {
          if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
          if (sel.startsWith(".") && c.classList && c.classList.contains(sel.slice(1))) return c;
          const nested = walk(c);
          if (nested) return nested;
        }
        return null;
      }
      return walk(node);
    },
    querySelectorAll(sel) {
      const found = [];
      function walk(curr) {
        for (const c of curr.children || []) {
          if (sel.startsWith(".") && c.classList && c.classList.contains(sel.slice(1))) {
            found.push(c);
          }
          walk(c);
        }
      }
      walk(node);
      return found;
    },
  };
  if (id) byId[id] = node;
  return node;
}

const domIds = [
  ["div", "overall-health-badge"], ["time", "last-updated"], ["div", "live-refresh-pill"],
  ["button", "live-refresh-toggle"], ["span", "live-refresh-label"], ["select", "refresh-interval"],
  ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["select", "filter-project"], ["select", "filter-role"], ["select", "filter-crew"],
  ["select", "filter-status"], ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "panel-tab-overview"], ["section", "panel-tab-boss"],
  ["section", "panel-tab-ui-designer"], ["section", "panel-tab-dev"],
  ["section", "panel-tab-qa"], ["section", "panel-tab-ui-grader"],
  ["div", "boss-agent-core"], ["div", "nostromo-tooltip", ["hidden"]],
  ["button", "uber-agent-toggle-btn"], ["span", "uber-agent-trigger-dot", ["hidden"]],
  ["aside", "uber-agent-drawer", ["uber-drawer", "hidden"]],
  ["span", "uber-agent-chat-title", ["hidden"]],
  ["button", "uber-agent-new-chat-btn"], ["button", "uber-agent-close-btn"],
  ["div", "uber-agent-reset-confirm", ["hidden"]], ["button", "uber-agent-reset-confirm-btn"],
  ["button", "uber-agent-reset-cancel-btn"],
  ["div", "uber-chat-thread-wrap"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["div", "uber-composer-dock"], ["form", "uber-agent-composer-form"],
  ["input", "uber-agent-file-input"], ["div", "uber-agent-attachments-preview", ["hidden"]],
  ["textarea", "uber-agent-input"], ["button", "uber-agent-attach-btn"],
  ["button", "uber-agent-context-btn"], ["span", "uber-agent-context-label"],
  ["button", "uber-agent-submit-btn"], ["span", "uber-agent-submit-icon"],
  ["div", "uber-agent-lightbox", ["hidden"]], ["button", "uber-agent-lightbox-close"],
  ["img", "uber-agent-lightbox-img"],
  ["div", "uber-mode-switcher"], ["button", "uber-mode-tab-chat", ["is-active"]],
  ["button", "uber-mode-tab-ide"], ["span", "uber-ide-live-dot", ["hidden"]],
  ["div", "uber-ide-pane", ["hidden"]], ["div", "uber-ide-session-bar"],
  ["span", "uber-ide-session-title"], ["select", "uber-ide-session-select", ["hidden"]],
  ["span", "uber-ide-status-meta"], ["div", "uber-ide-activity-bar", ["hidden"]],
  ["span", "uber-ide-activity-text"], ["div", "uber-ide-thread"],
  ["button", "uber-ide-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-ide-action-dock", ["hidden"]], ["button", "uber-ide-handoff-btn"],
];
for (const [tag, id, cls] of domIds) makeNode(tag, id, cls || []);

const documentMock = {
  body: makeNode("body"),
  documentElement: makeNode("html"),
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) { return { nodeType: 3, textContent: String(t) }; },
  createDocumentFragment() {
    const childNodes = [];
    return { nodeType: 11, childNodes, appendChild(c) { childNodes.push(c); return c; } };
  },
  addEventListener() {},
};

let idePayload = {
  available: true,
  status: "running",
  conversation_id: "ide-conv-1",
  session_title: "Fix drawer mode switcher",
  updated_at: "2026-12-13T19:00:00Z",
  activity_ticker: "run_command: Run pytest",
  messages: [
    {
      id: "u1",
      role: "user",
      content: "Fix drawer mode switcher",
      timestamp: "2026-12-13T18:59:50Z",
      steps: [],
    },
    {
      id: "a1",
      role: "assistant",
      content: "Inspecting tests now.",
      timestamp: "2026-12-13T18:59:55Z",
      steps: [{ label: "run_command: Run pytest", tool: "run_command" }],
    },
  ],
  available_sessions: [
    {
      conversation_id: "ide-conv-1",
      snippet: "Fix drawer mode switcher",
      updated_at: "2026-12-13T19:00:00Z",
      status: "running",
    },
    {
      conversation_id: "ide-conv-2",
      snippet: "Second session",
      updated_at: "2026-12-13T18:00:00Z",
      status: "idle",
    },
  ],
};
let handoffStatus = 409;

const setIntervalMock = (fn, ms) => {
  const id = nextIntervalId++;
  activeIntervals.set(id, { fn, ms });
  return id;
};
const clearIntervalMock = (id) => {
  activeIntervals.delete(id);
};

const sandbox = {
  console,
  document: documentMock,
  window: {
    innerWidth: 390,
    innerHeight: 844,
    scrollY: 0,
    location: { hash: "", pathname: "/", search: "", hostname: "localhost", protocol: "http:" },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    addEventListener() {},
    scrollTo() {},
    matchMedia: () => ({ matches: false }),
    setTimeout,
    clearTimeout,
    setInterval: setIntervalMock,
    clearInterval: clearIntervalMock,
  },
  localStorage: { getItem: () => null, setItem() {} },
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url, opts = {}) => {
    fetchLog.push({ url, method: opts.method || "GET", body: opts.body || null });
    if (url.startsWith("/api/uber-agent/ide-live")) {
      return { ok: true, status: 200, json: async () => idePayload };
    }
    if (url === "/api/uber-agent/handoff-from-ide") {
      if (handoffStatus === 409) {
        return { ok: false, status: 409, json: async () => ({ detail: "Uber Agent is running" }) };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          conversation_id: null,
          status: "idle",
          handoff_context: "[Imported Antigravity IDE conversation context]",
          messages: [
            {
              id: "h1",
              role: "assistant",
              content: [
                "Imported IDE session `ide-conv` — 2 recent turns ready for your next message.",
                "",
                "- **Session:** Fix drawer mode switcher",
                "- **Last user prompt:** Fix drawer mode switcher",
              ].join("\n"),
              timestamp: "2026-12-13T19:00:10Z",
              is_handoff: true,
            },
          ],
        }),
      };
    }
    if (url === "/api/uber-agent/state") {
      return { ok: true, status: 200, json: async () => ({ status: "idle", messages: [] }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
  setInterval: setIntervalMock,
  clearInterval: clearIntervalMock,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();

  const count3sPolls = () =>
    Array.from(activeIntervals.values()).filter((i) => i.ms === 3000).length;

  // Open drawer in Uber Chat mode -> live dot turns on from initial silent check, no 3s poll yet
  byId["uber-agent-toggle-btn"].click();
  await flush();
  const dotVisibleWhileRunning = !byId["uber-ide-live-dot"].classList.contains("hidden");
  const idePollsInChatMode = count3sPolls();

  // Switch to IDE Live -> starts 3s polling, hides '+' New Chat, renders session selector & thread
  byId["uber-mode-tab-ide"].click();
  await flush();
  const newChatHiddenInIde = byId["uber-agent-new-chat-btn"].classList.contains("hidden");
  const idePollsInIdeMode = count3sPolls();
  const selectVisibleWithTwoSessions =
    !byId["uber-ide-session-select"].classList.contains("hidden");
  const activityVisibleWhileRunning = !byId["uber-ide-activity-bar"].classList.contains("hidden");
  const handoffEnabled = byId["uber-ide-handoff-btn"].disabled === false;

  // Scroll UP -> poll updates with new message -> scrollTop preserved & jump button visible
  const ideThread = byId["uber-ide-thread"];
  ideThread.scrollHeight = 1200;
  ideThread.clientHeight = 400;
  ideThread.scrollTop = 120;
  ideThread.dispatchEvent({ type: "scroll" });
  const scrollBtnVisibleAfterScrollUp =
    !byId["uber-ide-scroll-bottom-btn"].classList.contains("hidden");

  idePayload = {
    ...idePayload,
    status: "idle",
    activity_ticker: null,
    messages: [
      ...idePayload.messages,
      {
        id: "a2",
        role: "assistant",
        content: "All checks green!",
        timestamp: "2026-12-13T19:00:03Z",
        steps: [],
      },
    ],
  };
  const pollEntry = Array.from(activeIntervals.values()).find((i) => i.ms === 3000);
  pollEntry.fn();
  await flush();
  const scrollTopPreservedAfterPoll = ideThread.scrollTop;
  const dotHiddenWhenIdle = byId["uber-ide-live-dot"].classList.contains("hidden");
  const activityHiddenWhenIdle = byId["uber-ide-activity-bar"].classList.contains("hidden");

  // Click Continue in Uber Chat -> 409 shows error without clearing IDE thread
  byId["uber-ide-handoff-btn"].click();
  await flush();
  const errorShownOn409 = !byId["uber-agent-error"].classList.contains("hidden");
  const stayedInIdeAfter409 = !byId["uber-ide-pane"].classList.contains("hidden");

  // Click Continue -> 200 switches to Uber Chat, stops 3s poll, renders handoff card, focuses input
  handoffStatus = 200;
  byId["uber-ide-handoff-btn"].click();
  await flush();
  const switchedToChatAfterHandoff = byId["uber-ide-pane"].classList.contains("hidden");
  const idePollsStoppedAfterSwitch = count3sPolls();
  const handoffCard = byId["uber-agent-thread"].querySelector(".uber-handoff-card");
  const handoffCardRendered = Boolean(handoffCard);
  const handoffHeadlineText = handoffCard && handoffCard.querySelector(".uber-handoff-headline")
    ? handoffCard.querySelector(".uber-handoff-headline").textContent
    : "";
  const handoffDetailsBodyText =
    handoffCard && handoffCard.querySelector(".uber-handoff-details-body")
      ? handoffCard.querySelector(".uber-handoff-details-body").textContent
      : "";
  const handoffDetailsHasChevron = Boolean(
    handoffCard && handoffCard.querySelector(".uber-handoff-chevron")
  );
  const handoffDetailsNoRepeat =
    Boolean(handoffDetailsBodyText) && !handoffDetailsBodyText.includes(handoffHeadlineText);
  const composerFocusedAfterHandoff = documentMock.activeElement === byId["uber-agent-input"];
  const newChatRestoredInChat = !byId["uber-agent-new-chat-btn"].classList.contains("hidden");

  // Switch back to IDE Live and close drawer -> polling stops on close
  byId["uber-mode-tab-ide"].click();
  await flush();
  byId["uber-agent-close-btn"].click();
  await flush();
  const idePollsStoppedOnClose = count3sPolls();

  console.log(JSON.stringify({
    innerHtmlSets,
    dotVisibleWhileRunning,
    idePollsInChatMode,
    newChatHiddenInIde,
    idePollsInIdeMode,
    selectVisibleWithTwoSessions,
    activityVisibleWhileRunning,
    handoffEnabled,
    scrollBtnVisibleAfterScrollUp,
    scrollTopPreservedAfterPoll,
    dotHiddenWhenIdle,
    activityHiddenWhenIdle,
    errorShownOn409,
    stayedInIdeAfter409,
    switchedToChatAfterHandoff,
    idePollsStoppedAfterSwitch,
    handoffCardRendered,
    handoffDetailsHasChevron,
    handoffDetailsNoRepeat,
    composerFocusedAfterHandoff,
    newChatRestoredInChat,
    idePollsStoppedOnClose,
  }));
})();
"""


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def test_frontend_ide_live_mirror_runtime_behavior(tmp_path: Path) -> None:
    """AC-6, AC-7 & DES-1..6: Mode switch, 3s polling, scroll lock, 409 & 1-click handoff."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "ide_mirror_harness.js"
    harness.write_text(_NODE_IDE_MIRROR_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())

    assert res["innerHtmlSets"] == 0
    assert res["dotVisibleWhileRunning"] is True
    assert res["idePollsInChatMode"] == 0
    assert res["newChatHiddenInIde"] is True
    assert res["idePollsInIdeMode"] == 1
    assert res["selectVisibleWithTwoSessions"] is True
    assert res["activityVisibleWhileRunning"] is True
    assert res["handoffEnabled"] is True
    assert res["scrollBtnVisibleAfterScrollUp"] is True
    assert res["scrollTopPreservedAfterPoll"] == 120
    assert res["dotHiddenWhenIdle"] is True
    assert res["activityHiddenWhenIdle"] is True
    assert res["errorShownOn409"] is True
    assert res["stayedInIdeAfter409"] is True
    assert res["switchedToChatAfterHandoff"] is True
    assert res["idePollsStoppedAfterSwitch"] == 0
    assert res["handoffCardRendered"] is True
    assert res["handoffDetailsHasChevron"] is True
    assert res["handoffDetailsNoRepeat"] is True
    assert res["composerFocusedAfterHandoff"] is True
    assert res["newChatRestoredInChat"] is True
    assert res["idePollsStoppedOnClose"] == 0
