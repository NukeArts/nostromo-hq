"""Tests for TKT-0081: Collapsible Uber Agent Chat Sidebar."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from collections.abc import AsyncIterator
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import uber_agent
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOAD_BYTES,
    UberAgentError,
    UberAgentManager,
    detect_image_format,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentMessageRequest
from tests._static_bundle import (
    materialized_app_js_path,
)
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import find_node_binary as _find_node_binary
from tests._test_helpers import make_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def _wait_until_idle(client: TestClient, timeout: float = 3.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get("/api/uber-agent/state").json()
        if data["status"] != "running":
            return data
        time.sleep(0.02)
    return client.get("/api/uber-agent/state").json()


def test_settings_env_vars_for_uber_agent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """AC-1: DashboardSettings.from_env reads Uber Agent chat, uploads, and agy binary paths."""
    chat_file = tmp_path / "custom-chat.json"
    uploads_dir = tmp_path / "custom-uploads"
    monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_CHAT_FILE", str(chat_file))
    monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_UPLOADS_DIR", str(uploads_dir))
    monkeypatch.setenv("NOSTROMO_HQ_AGY_BIN", "/opt/bin/agy")

    settings = DashboardSettings.from_env()
    assert settings.uber_agent_chat_file == chat_file
    assert settings.uber_agent_uploads_dir == uploads_dir
    assert settings.agy_bin == "/opt/bin/agy"


def test_persistence_reconciles_stale_running_and_corrupt_json(tmp_path: Path) -> None:
    """AC-1: Restart reconciles stale running status safely and recovers from corrupt JSON."""
    settings = make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    settings.uber_agent_chat_file.parent.mkdir(parents=True, exist_ok=True)

    # 1. Corrupt JSON recovers cleanly to idle
    settings.uber_agent_chat_file.write_text("{broken json", encoding="utf-8")
    mgr_corrupt = UberAgentManager(settings)
    assert mgr_corrupt.get_state().status == "idle"
    assert mgr_corrupt.get_state().messages == []

    # 2. Stale running state from a prior process crash reconciles to idle + interrupted message
    stale_payload = {
        "conversation_id": "conv-stale-1",
        "status": "running",
        "activity_ticker": "Running git status",
        "started_at": "2026-12-12T10:00:00+00:00",
        "partial_reply": "Halfway through checking...",
        "active_steps": [{"label": "Check git status", "tool": "run_command"}],
        "messages": [
            {
                "id": "u1",
                "role": "user",
                "content": "Status?",
                "timestamp": "2026-12-12T10:00:00+00:00",
            }
        ],
    }
    settings.uber_agent_chat_file.write_text(json.dumps(stale_payload), encoding="utf-8")
    mgr_recovered = UberAgentManager(settings)
    recovered = mgr_recovered.get_state()
    assert recovered.status == "idle"
    assert recovered.conversation_id == "conv-stale-1"
    assert recovered.partial_reply == ""
    assert recovered.active_steps == []
    assert len(recovered.messages) == 2
    assert recovered.messages[1].role == "assistant"
    assert recovered.messages[1].interrupted is True
    assert recovered.messages[1].content == "Halfway through checking..."


def test_multi_turn_streaming_preamble_context_and_persistence(tmp_path: Path) -> None:
    """AC-1..3: Turn-1 preamble, NDJSON streaming, --conversation continuity, reload sync."""
    recorded_argvs: list[list[str]] = []

    async def fake_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        recorded_argvs.append(list(argv))
        turn_num = len(recorded_argvs)
        yield "not valid json at all\n"  # malformed line must be ignored gracefully
        yield json.dumps(
            {"type": "init", "conversation_id": "11111111-2222-3333-4444-555555555555"}
        )
        yield json.dumps(
            {
                "type": "step_update",
                "tool": "run_command",
                "toolSummary": "Check active crews\x1b[31m\x07",
            }
        )
        yield json.dumps({"type": "agent_response", "text_delta": f"Turn {turn_num} reply: "})
        yield json.dumps({"type": "agent_response", "text_delta": "all good on `TKT-0081`."})
        yield json.dumps(
            {"type": "result", "conversation_id": "11111111-2222-3333-4444-555555555555"}
        )

    settings = make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    app = create_app(settings, uber_agent_runner=fake_runner)

    with TestClient(app) as client:
        # Initial empty state
        initial = client.get("/api/uber-agent/state")
        assert initial.status_code == 200
        assert initial.json()["status"] == "idle"
        assert initial.json()["messages"] == []

        # Turn 1 with view context enabled
        resp1 = client.post(
            "/api/uber-agent/message",
            json={
                "message": "How are the crews doing?",
                "context": {"tab": "boss", "ticket_key": "TKT-0081", "project": "nostromo-hq"},
                "attachments": [],
            },
        )
        assert resp1.status_code == 202
        state1 = _wait_until_idle(client)
        assert state1["status"] == "idle"
        assert state1["conversation_id"] == "11111111-2222-3333-4444-555555555555"
        assert len(state1["messages"]) == 2
        assert state1["messages"][0]["role"] == "user"
        assert state1["messages"][1]["role"] == "assistant"
        assert state1["messages"][1]["content"] == "Turn 1 reply: all good on `TKT-0081`."
        assert state1["messages"][1]["interrupted"] is False
        assert state1["messages"][1]["duration_seconds"] >= 0.0
        # ANSI/control characters stripped from step summaries
        assert state1["messages"][1]["steps"][0]["label"] == "Check active crews"

        # Verify Turn 1 argv & preamble
        argv1 = recorded_argvs[0]
        assert "--output-format" in argv1 and "stream-json" in argv1
        assert "--dangerously-skip-permissions" not in argv1
        assert "--print-timeout" in argv1 and "300s" in argv1
        assert "--conversation" not in argv1
        prompt1 = argv1[argv1.index("-p") + 1]
        assert "~/.gemini/GEMINI.md" in prompt1
        assert "tkt" in prompt1
        assert "flock" in prompt1
        assert "merge.lock" in prompt1
        assert (
            "[Current nostromo-hq view: tab=boss, ticket=TKT-0081, project=nostromo-hq]" in prompt1
        )

        # Turn 2 with context disabled -> uses --conversation, omits Turn-1 preamble & view context
        resp2 = client.post(
            "/api/uber-agent/message",
            json={"message": "And host memory?", "context": None, "attachments": []},
        )
        assert resp2.status_code == 202
        state2 = _wait_until_idle(client)
        assert len(state2["messages"]) == 4
        argv2 = recorded_argvs[1]
        assert "--conversation" in argv2
        assert argv2[argv2.index("--conversation") + 1] == "11111111-2222-3333-4444-555555555555"
        prompt2 = argv2[argv2.index("-p") + 1]
        assert "~/.gemini/GEMINI.md" not in prompt2
        assert "[Current nostromo-hq view:" not in prompt2
        assert prompt2 == "And host memory?"

    # Reload from disk on a fresh app instance -> state persists across devices/reloads
    app_reloaded = create_app(settings, uber_agent_runner=fake_runner)
    with TestClient(app_reloaded) as client2:
        reloaded = client2.get("/api/uber-agent/state").json()
        assert reloaded["conversation_id"] == "11111111-2222-3333-4444-555555555555"
        assert len(reloaded["messages"]) == 4

        # Reset clears conversation_id and messages
        reset_resp = client2.post("/api/uber-agent/reset")
        assert reset_resp.status_code == 200
        reset_data = reset_resp.json()
        assert reset_data["conversation_id"] is None
        assert reset_data["messages"] == []
        assert reset_data["status"] == "idle"


def test_single_flight_409_live_streaming_stop_and_reset_guard(tmp_path: Path) -> None:
    """AC-2, AC-3 & GÖDEL: Single-flight 409 lock, live partial_reply/ticker, stop, reset 409."""
    release_gate = asyncio.Event()
    started_gate = asyncio.Event()
    call_count = 0

    async def slow_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        nonlocal call_count
        call_count += 1
        yield json.dumps({"type": "init", "conversation_id": "conv-live-99"})
        yield json.dumps(
            {"type": "step_update", "toolSummary": "Reading SPEC.md", "tool": "read_file"}
        )
        yield json.dumps({"type": "agent_response", "text_delta": "Partial answer so far"})
        started_gate.set()
        while not stop_event.is_set() and not release_gate.is_set():
            await asyncio.sleep(0.01)

    settings = make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    app = create_app(settings, uber_agent_runner=slow_runner)

    with TestClient(app) as client:
        r1 = client.post("/api/uber-agent/message", json={"message": "Long task"})
        assert r1.status_code == 202
        assert r1.json()["status"] == "running"

        # Wait briefly for partial streaming state to populate
        deadline = time.monotonic() + 2.0
        live = {}
        while time.monotonic() < deadline:
            live = client.get("/api/uber-agent/state").json()
            if live.get("partial_reply"):
                break
            time.sleep(0.01)
        assert live["status"] == "running"
        assert live["activity_ticker"] == "Reading SPEC.md"
        assert live["partial_reply"] == "Partial answer so far"
        assert live["active_steps"][0]["label"] == "Reading SPEC.md"

        # Concurrent message rejected with 409 Conflict
        r_conflict = client.post("/api/uber-agent/message", json={"message": "Concurrent"})
        assert r_conflict.status_code == 409
        assert call_count == 1

        # Reset while running rejected with 409 Conflict
        r_reset_conflict = client.post("/api/uber-agent/reset")
        assert r_reset_conflict.status_code == 409

        # Stop terminates cleanly and persists interrupted reply + steps
        r_stop = client.post("/api/uber-agent/stop")
        assert r_stop.status_code == 200
        stopped = r_stop.json()
        assert stopped["status"] == "idle"
        assert stopped["partial_reply"] == ""
        assert len(stopped["messages"]) == 2
        assert stopped["messages"][1]["interrupted"] is True
        assert stopped["messages"][1]["content"] == "Partial answer so far"
        assert stopped["messages"][1]["steps"][0]["label"] == "Reading SPEC.md"


def test_error_event_and_turn_timeout_handling(tmp_path: Path) -> None:
    """AC-2 & GÖDEL: NDJSON error events and turn timeouts set error state without wedging."""

    async def error_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "agent_response", "text_delta": "Starting analysis..."})
        yield json.dumps({"type": "error", "error": "Upstream quota exceeded"})

    settings_err = make_settings(
        tmp_path / "err_case", uber_agent_chat_file=tmp_path / "err_case" / "uber-agent-chat.json"
    )
    app_err = create_app(settings_err, uber_agent_runner=error_runner)
    with TestClient(app_err) as client:
        assert (
            client.post("/api/uber-agent/message", json={"message": "Run check"}).status_code == 202
        )
        after_err = _wait_until_idle(client)
        assert after_err["status"] == "error"
        assert "Upstream quota exceeded" in str(after_err["error"])
        assert after_err["messages"][-1]["interrupted"] is True
        assert after_err["messages"][-1]["content"] == "Starting analysis..."

    async def timeout_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "agent_response", "text_delta": "Slow partial"})
        await asyncio.sleep(5.0)

    settings_to = make_settings(
        tmp_path / "timeout_case",
        uber_agent_chat_file=tmp_path / "timeout_case" / "uber-agent-chat.json",
    )
    mgr = UberAgentManager(settings_to, runner=timeout_runner, turn_timeout_seconds=0.15)

    async def _run_timeout() -> None:
        await mgr.start_turn(UberAgentMessageRequest(message="Hang please"))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and mgr.get_state().status == "running":
            await asyncio.sleep(0.02)
        st = mgr.get_state()
        assert st.status == "error"
        assert st.error and "timed out" in st.error.lower()
        assert st.messages[-1].interrupted is True
        assert st.messages[-1].content == "Slow partial"

    asyncio.run(_run_timeout())


def test_real_subprocess_orphan_group_termination_on_stop(tmp_path: Path) -> None:
    """GÖDEL: Real subprocess + spawned child process group are terminated cleanly on Stop."""
    child_pid_file = tmp_path / "grandchild.pid"
    fake_agy = tmp_path / "fake-agy.py"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import json, subprocess, sys, time\n"
        f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(child_pid_file)!r}, 'w').write(str(child.pid))\n"
        "print(json.dumps({'type': 'init', 'conversation_id': 'proc-conv-1'}), flush=True)\n"
        "print(json.dumps({'type': 'agent_response', 'text_delta': 'Started child'}), flush=True)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)

    settings = make_settings(
        tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json", agy_bin=str(fake_agy)
    )
    mgr = UberAgentManager(settings, turn_timeout_seconds=15.0)

    async def _run() -> None:
        await mgr.start_turn(UberAgentMessageRequest(message="Spawn test"))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not child_pid_file.exists():
            await asyncio.sleep(0.02)
        assert child_pid_file.exists(), "Fake agy did not launch grandchild"
        grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())

        stopped = await mgr.stop_turn()
        assert stopped.status == "idle"
        assert stopped.messages[-1].interrupted is True

        # Confirm grandchild process was terminated (no orphan left behind)
        alive = True
        check_deadline = time.monotonic() + 2.0
        while time.monotonic() < check_deadline:
            try:
                os.kill(grandchild_pid, 0)
                await asyncio.sleep(0.05)
            except ProcessLookupError:
                alive = False
                break
        assert alive is False, f"Grandchild PID {grandchild_pid} leaked as orphan!"

    asyncio.run(_run())


def test_uploads_validation_magic_bytes_multipart_raw_and_traversal(tmp_path: Path) -> None:
    """AC-3 & GÖDEL: PNG/JPEG/WebP magic bytes, 5 MiB limit, spoofing & path traversal defense."""
    recorded_prompts: list[str] = []

    async def capture_runner(argv: list[str], stop_event: asyncio.Event) -> AsyncIterator[str]:
        recorded_prompts.append(argv[argv.index("-p") + 1])
        yield json.dumps({"type": "result", "result": "Looked at screenshot."})

    settings = make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    app = create_app(settings, uber_agent_runner=capture_runner)

    assert detect_image_format(PNG_BYTES) == (".png", "image/png")
    assert detect_image_format(JPEG_BYTES) == (".jpg", "image/jpeg")
    assert detect_image_format(WEBP_BYTES) == (".webp", "image/webp")
    assert detect_image_format(b"<svg><script>alert(1)</script></svg>") is None
    assert detect_image_format(b"GIF89a...") is None

    with TestClient(app) as client:
        # 1. Valid raw binary PNG upload (plain + percent-encoded Unicode/macOS filename header)
        r_png = client.post(
            "/api/uber-agent/upload",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png", "X-Upload-Filename": "../../evil/shot.png"},
        )
        assert r_png.status_code == 201
        att_png = r_png.json()
        assert re.fullmatch(r"[0-9a-f]{32}\.png", att_png["filename"])
        assert att_png["media_type"] == "image/png"
        assert att_png["original_name"] == "shot.png"

        r_mac = client.post(
            "/api/uber-agent/upload",
            content=PNG_BYTES,
            headers={
                "Content-Type": "image/png",
                "X-Upload-Filename": (
                    "..%2F..%2FDesktop%2FScreenshot%202026-12-12%20at%208.00.00%E2%80%AFPM.png"
                ),
            },
        )
        assert r_mac.status_code == 201
        assert r_mac.json()["original_name"] == "Screenshot 2026-12-12 at 8.00.00 PM.png"

        # 2. Valid multipart JPEG + WebP uploads
        r_jpg = client.post(
            "/api/uber-agent/upload",
            files={"file": ("photo.jpg", JPEG_BYTES, "image/jpeg")},
        )
        assert r_jpg.status_code == 201
        assert r_jpg.json()["media_type"] == "image/jpeg"

        r_webp = client.post(
            "/api/uber-agent/upload",
            files={"file": ("clip.webp", WEBP_BYTES, "image/webp")},
        )
        assert r_webp.status_code == 201
        assert r_webp.json()["media_type"] == "image/webp"

        # 3. Serve uploaded PNG with strict security headers
        r_get = client.get(att_png["url"])
        assert r_get.status_code == 200
        assert r_get.content == PNG_BYTES
        assert r_get.headers.get("x-content-type-options") == "nosniff"
        assert r_get.headers.get("cache-control") == "no-store"

        # 4. Spoofed SVG / HTML / empty / > 5 MiB rejected with 400
        r_svg = client.post(
            "/api/uber-agent/upload",
            content=b"<svg onload=alert(1)></svg>",
            headers={"Content-Type": "image/png"},
        )
        assert r_svg.status_code == 400

        r_empty = client.post(
            "/api/uber-agent/upload",
            content=b"",
            headers={"Content-Type": "image/png"},
        )
        assert r_empty.status_code == 400

        oversized = PNG_BYTES + (b"\x00" * (MAX_UPLOAD_BYTES + 16))
        r_big = client.post(
            "/api/uber-agent/upload",
            content=oversized,
            headers={"Content-Type": "image/png"},
        )
        assert r_big.status_code == 400

        # 5. Path traversal & symlink defense on GET /uploads/{filename}
        for bad_name in (
            "../uber-agent-chat.json",
            "..%2Fuber-agent-chat.json",
            "sub/0123456789abcdef0123456789abcdef.png",
            "not-a-uuid.png",
            "0123456789abcdef0123456789abcdef.svg",
        ):
            r_bad = client.get(f"/api/uber-agent/uploads/{bad_name}")
            assert r_bad.status_code in (400, 404), (
                f"Unexpected status for {bad_name}: {r_bad.status_code}"
            )

        # Symlink inside uploads dir pointing outside must be rejected
        secret = tmp_path / "secret.png"
        secret.write_bytes(PNG_BYTES)
        sym_name = "a" * 32 + ".png"
        (settings.uber_agent_uploads_dir / sym_name).symlink_to(secret)
        assert client.get(f"/api/uber-agent/uploads/{sym_name}").status_code == 404

        # 6. Sending a message with validated attachment injects absolute path for read_file
        r_msg = client.post(
            "/api/uber-agent/message",
            json={"message": "Inspect this UI", "attachments": [att_png["filename"]]},
        )
        assert r_msg.status_code == 202
        final_state = _wait_until_idle(client)
        assert len(final_state["messages"][0]["attachments"]) == 1
        assert str(settings.uber_agent_uploads_dir / att_png["filename"]) in recorded_prompts[0]
        assert "read_file" in recorded_prompts[0]

        # Message with invalid attachment filename rejected cleanly with 400
        r_bad_att = client.post(
            "/api/uber-agent/message",
            json={"message": "Bad att", "attachments": ["../etc/passwd"]},
        )
        assert r_bad_att.status_code == 400


def _seed_upload(path: Path, size: int, age_order: int) -> None:
    with path.open("wb") as upload:
        upload.truncate(size)
    timestamp = 1_700_000_000 + age_order
    os.utime(path, (timestamp, timestamp))


def test_upload_file_count_cap_evicts_oldest(tmp_path: Path) -> None:
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    existing = [uploads / f"{i:03}.png" for i in range(200)]
    for i, path in reversed(list(enumerate(existing))):
        _seed_upload(path, 1, i)

    attachment = manager.save_upload(PNG_BYTES)
    saved = uploads / attachment.filename

    assert set(uploads.iterdir()) == {*existing[1:], saved}
    assert saved.read_bytes() == PNG_BYTES


@pytest.mark.parametrize("overflow", [0, 4], ids=["exactly-at-cap", "evict-two"])
def test_upload_byte_cap(tmp_path: Path, overflow: int) -> None:
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    oldest, middle, newest = (uploads / name for name in ("z.png", "y.png", "a.png"))
    byte_limit = 100 * 1024 * 1024
    _seed_upload(newest, byte_limit - len(PNG_BYTES) - 8 + overflow, 2)
    _seed_upload(oldest, 3, 0)
    _seed_upload(middle, 5, 1)

    attachment = manager.save_upload(PNG_BYTES)
    saved = uploads / attachment.filename
    expected = {newest, saved} if overflow else {oldest, middle, newest, saved}

    assert set(uploads.iterdir()) == expected
    assert sum(path.stat().st_size for path in expected) <= byte_limit
    assert saved.read_bytes() == PNG_BYTES


def test_upload_pruning_ignores_uninspectable_and_non_file_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG_BYTES)
    link = uploads / "link.png"
    link.symlink_to(outside)
    nested = uploads / "nested"
    nested.mkdir()
    (nested / "child.png").write_bytes(PNG_BYTES)
    unreadable = uploads / "unreadable.png"
    oldest = uploads / "old.png"
    newer = uploads / "newer.png"
    for order, path in enumerate((unreadable, oldest, newer)):
        _seed_upload(path, 1, order)

    lstat = Path.lstat

    def fail_one_stat(path: Path) -> os.stat_result:
        if path == unreadable:
            raise PermissionError("test stat failure")
        return lstat(path)

    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_FILES", 2)
    monkeypatch.setattr(Path, "lstat", fail_one_stat)

    attachment = manager.save_upload(PNG_BYTES)
    saved = uploads / attachment.filename

    assert set(uploads.iterdir()) == {link, nested, unreadable, newer, saved}
    assert link.is_symlink()
    assert outside.read_bytes() == (nested / "child.png").read_bytes() == PNG_BYTES
    assert saved.read_bytes() == PNG_BYTES


@pytest.mark.parametrize("can_recover", [True, False], ids=["try-next", "insufficient-storage"])
def test_upload_eviction_handles_unlink_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, can_recover: bool
) -> None:
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.mkdir(parents=True)
    protected = uploads / "protected.png"
    _seed_upload(protected, 1, 0)
    newer = uploads / "newer.png"
    if can_recover:
        _seed_upload(newer, 1, 1)

    unlink = Path.unlink

    def fail_one_unlink(path: Path, missing_ok: bool = False) -> None:
        if path == protected:
            raise PermissionError("test unlink failure")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_FILES", 2 if can_recover else 1)
    monkeypatch.setattr(Path, "unlink", fail_one_unlink)

    if can_recover:
        attachment = manager.save_upload(PNG_BYTES)
        saved = uploads / attachment.filename
        assert set(uploads.iterdir()) == {protected, saved}
        assert saved.read_bytes() == PNG_BYTES
    else:
        with pytest.raises(UberAgentError) as error:
            manager.save_upload(PNG_BYTES)
        assert error.value.status_code == 507
        assert set(uploads.iterdir()) == {protected}


def test_upload_rejects_symlinked_storage_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = UberAgentManager(make_settings(tmp_path))
    uploads = manager.uploads_dir
    uploads.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    existing = outside / "existing.png"
    existing.write_bytes(PNG_BYTES)
    uploads.symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(uber_agent, "MAX_UPLOADS_FILES", 1)

    with pytest.raises(UberAgentError, match="symbolic link"):
        manager.save_upload(PNG_BYTES)

    assert uploads.is_symlink()
    assert list(outside.iterdir()) == [existing]
    assert existing.read_bytes() == PNG_BYTES


class _SidebarHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.title_attr_tags: list[str] = []
        self.header_control_buttons: list[str] = []
        self._in_header_controls = False
        self._header_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if "title" in amap:
            self.title_attr_tags.append(tag)
        if amap.get("id"):
            self.elements_by_id[str(amap["id"])] = (tag, amap)
        cls_tokens = (amap.get("class") or "").split()
        if "header-controls" in cls_tokens:
            self._in_header_controls = True
            self._header_depth = 1
        elif self._in_header_controls:
            self._header_depth += 1
            if tag == "button" and amap.get("id"):
                self.header_control_buttons.append(str(amap["id"]))

    def handle_endtag(self, tag: str) -> None:
        if self._in_header_controls:
            self._header_depth -= 1
            if self._header_depth <= 0:
                self._in_header_controls = False


def test_sidebar_html_css_tokens_wcag_and_security_invariants(tmp_path: Path) -> None:
    """AC-4, AC-5, AC-8 & DES-1..8: Markup, zero hard-coded CSS colors, WCAG AA >= 4.5:1."""
    app = create_app(
        make_settings(tmp_path, uber_agent_chat_file=tmp_path / "uber-agent-chat.json")
    )
    client = TestClient(app)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text
    assert re.search(r"/static/styles\.css\?v=[0-9a-f]{8}", html)
    assert re.search(r"/static/app\.js\?v=[0-9a-f]{8}", html)

    parser = _SidebarHtmlParser()
    parser.feed(html)

    assert parser.title_attr_tags == [], "Zero native title attributes allowed"
    assert parser.header_control_buttons[-2:] == ["refresh-btn", "uber-agent-toggle-btn"]

    for required_id in (
        "uber-agent-toggle-btn",
        "uber-agent-trigger-dot",
        "uber-agent-drawer",
        "uber-agent-chat-title",
        "uber-agent-new-chat-btn",
        "uber-agent-close-btn",
        "uber-agent-reset-confirm",
        "uber-agent-thread",
        "uber-agent-scroll-bottom-btn",
        "uber-agent-error",
        "uber-agent-composer-form",
        "uber-agent-file-input",
        "uber-agent-attachments-preview",
        "uber-agent-input",
        "uber-agent-attach-btn",
        "uber-agent-context-btn",
        "uber-agent-submit-btn",
        "uber-agent-lightbox",
    ):
        assert required_id in parser.elements_by_id, f"Missing DOM id {required_id!r}"

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert css_resp.headers.get("cache-control") == "no-cache"
    css = css_resp.text

    # Zero hard-coded hex/rgb colors inside the Uber Agent sidebar CSS section
    marker = "Uber Agent Collapsible Chat Sidebar (TKT-0081)"
    assert marker in css
    uber_css = css[css.index(marker) :]
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", uber_css) is None, "Hard-coded hex color in Uber CSS"
    assert re.search(r"\brgba?\s*\(", uber_css) is None, "Hard-coded rgb()/rgba() in Uber CSS"
    assert "z-index: 1050;" in uber_css
    assert "overscroll-behavior: contain;" in uber_css
    assert "border-radius: 14px;" in uber_css

    # Verify WCAG AA >= 4.5:1 for all drawer text/surface/CTA token pairings
    root_match = re.search(r":root\s*\{([^}]+)\}", css)
    assert root_match is not None
    tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", root_match.group(1)))
    for fg_tok, bg_tok in (
        ("--text-primary", "--bg-panel"),
        ("--text-primary", "--bg-card"),
        ("--text-primary", "--bg-input"),
        ("--text-secondary", "--bg-panel"),
        ("--text-muted", "--bg-panel"),
        ("--text-muted", "--bg-input"),
        ("--accent-ink", "--accent-strong"),
        ("--danger-text", "--danger-bg"),
    ):
        ratio = _contrast_ratio(tokens[fg_tok], tokens[bg_tok])
        assert ratio >= 4.5, f"WCAG AA contrast failed for {fg_tok} on {bg_tok}: {ratio:.2f}"

    # Zero XSS sinks in app.js
    js = client.get("/static/app.js").text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js


_NODE_SIDEBAR_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appJsPath = process.argv[2];
const code = fs.readFileSync(appJsPath, "utf8");

let innerHtmlSets = 0;
const byId = Object.create(null);
const docListeners = new Map();
const winListeners = new Map();
const fetchLog = [];
const historyCalls = [];
const scrollToCalls = [];
let currentScrollY = 240;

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
    checked: false,
    disabled: false,
    hidden: false,
    open: false,
    tabIndex: 0,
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
    set className(val) {
      node.classList = makeClassList(String(val || "").split(/\s+/).filter(Boolean));
    },
    get textContent() {
      if (node._text !== undefined) return node._text;
      return children.map((c) => c.textContent || "").join("");
    },
    set textContent(val) {
      children.length = 0;
      node._text = String(val === null || val === undefined ? "" : val);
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
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        node.dataset[camel] = String(v);
      }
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
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
        stopPropagation() {},
      }, event || {});
      for (const fn of listeners.get(e.type) || []) fn(e);
      return !e.defaultPrevented;
    },
    focus() { documentMock.activeElement = node; },
    click() { node.dispatchEvent({ type: "click" }); },
    scrollTo(opts) {
      if (opts && typeof opts.top === "number") node.scrollTop = opts.top;
    },
    scrollIntoView() {},
    closest(selector) {
      let cur = node;
      const inputs = ["INPUT", "SELECT", "TEXTAREA"];
      while (cur) {
        if (selector === "input, select, textarea" && inputs.includes(cur.tagName)) {
          return cur;
        }
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) {
      function walk(curr) {
        for (const c of curr.children || []) {
          if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
          if (sel.startsWith(".") && c.classList && c.classList.contains(sel.slice(1))) {
            return c;
          }
          if (!sel.startsWith("#") && !sel.startsWith(".") && c.tagName === sel.toUpperCase()) {
            return c;
          }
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
          } else if (sel.startsWith("#") && c.id === sel.slice(1)) {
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

// Pre-create key DOM elements needed by app.js & Uber Agent sidebar
const requiredIds = [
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
  ["button", "uber-agent-reset-cancel-btn"], ["div", "uber-agent-thread"],
  ["button", "uber-agent-scroll-bottom-btn", ["hidden"]],
  ["div", "uber-agent-error", ["hidden"]],
  ["span", "uber-agent-error-text"], ["button", "uber-agent-error-dismiss"],
  ["form", "uber-agent-composer-form"], ["input", "uber-agent-file-input"],
  ["div", "uber-agent-attachments-preview", ["hidden"]], ["textarea", "uber-agent-input"],
  ["button", "uber-agent-attach-btn"], ["button", "uber-agent-context-btn"],
  ["span", "uber-agent-context-label"], ["button", "uber-agent-submit-btn"],
  ["span", "uber-agent-submit-icon"], ["div", "uber-agent-lightbox", ["hidden"]],
  ["button", "uber-agent-lightbox-close"], ["img", "uber-agent-lightbox-img"],
];
for (const [tag, id, cls] of requiredIds) makeNode(tag, id, cls || []);

const tabButtons = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"].map((t) => {
  const b = makeNode("button", `tab-${t}`, ["tab-btn"]);
  b.dataset.tab = t;
  return b;
});

const documentMock = {
  body: makeNode("body"),
  activeElement: null,
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return [];
  },
  createElement(tag) { return makeNode(tag); },
  createElementNS(_ns, tag) { return makeNode(tag); },
  createTextNode(t) { return { nodeType: 3, textContent: String(t) }; },
  createDocumentFragment() {
    const frag = {
      nodeType: 11,
      childNodes: [],
      appendChild(child) {
        if (child && child.nodeType === 11) {
          for (const sub of [...child.childNodes]) frag.childNodes.push(sub);
          child.childNodes.length = 0;
          return child;
        }
        frag.childNodes.push(child);
        return child;
      },
    };
    return frag;
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent(event) {
    const e = Object.assign({
      target: documentMock.body,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
    }, event || {});
    for (const fn of docListeners.get(e.type) || []) fn(e);
    return !e.defaultPrevented;
  },
};

let serverUberState = {
  conversation_id: null,
  status: "idle",
  activity_ticker: null,
  started_at: null,
  partial_reply: "",
  active_steps: [],
  messages: [],
  error: null,
};
let nextMessageStatus = 202;
let nextUploadStatus = 201;

const windowMock = {
  innerWidth: 390,
  innerHeight: 844,
  get scrollY() { return currentScrollY; },
  scrollTo(x, y) { scrollToCalls.push([x, y]); currentScrollY = y; },
  location: { hash: "" },
  history: {
    state: null,
    pushState(s, title) { historyCalls.push(["pushState", s]); this.state = s; },
    replaceState(s, title) { historyCalls.push(["replaceState", s]); this.state = s; },
    back() {
      historyCalls.push(["back"]);
      this.state = null;
      for (const fn of winListeners.get("popstate") || []) fn({ state: null });
    },
  },
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  setInterval() { return 1; },
  clearInterval() {},
};

const sandbox = {
  window: windowMock,
  document: documentMock,
  navigator: { clipboard: { writeText: async () => {} } },
  fetch: async (url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    fetchLog.push({ url: String(url), method, body: opts.body || null });
    if (String(url).startsWith("/api/dashboard")) {
      return {
        ok: true, status: 200,
        json: async () => ({
          generated_at: "2026-12-12T18:00:00Z",
          metrics: { status: "ok" },
          workspaces: { status: "ok", projects: [] },
          telemetry: {
            status: "ok", runs: [], available_projects: [], available_roles: [],
            available_statuses: [], available_crews: [],
          },
          workloads: { status: "ok", processes: [], containers: [] },
          agents: { status: "ok", agents: [] },
          tickets: { status: "ok", tickets: [], by_status: {}, projects: [] },
          crew: { status: "ok", runs: [], active_projects: [] },
          autopilot: {
            enabled: true, paused: false, timer_active: true,
            sweep_running: false, pause_file: "/tmp/p",
          },
          containers: { available: true, containers: [] },
        }),
      };
    }
    if (String(url) === "/api/uber-agent/state") {
      const clone = JSON.parse(JSON.stringify(serverUberState));
      return { ok: true, status: 200, json: async () => clone };
    }
    if (String(url) === "/api/uber-agent/upload") {
      if (nextUploadStatus !== 201) {
        return {
          ok: false, status: nextUploadStatus,
          json: async () => ({ detail: "Unsupported image format." }),
        };
      }
      return {
        ok: true, status: 201,
        json: async () => ({
          filename: "0123456789abcdef0123456789abcdef.png",
          url: "/api/uber-agent/uploads/0123456789abcdef0123456789abcdef.png",
          media_type: "image/png",
          size_bytes: 68,
          original_name: "pasted.png",
        }),
      };
    }
    if (String(url) === "/api/uber-agent/message") {
      if (nextMessageStatus !== 202) {
        return {
          ok: false, status: nextMessageStatus,
          json: async () => ({ detail: "Already running" }),
        };
      }
      const req = JSON.parse(opts.body);
      const nowIso = new Date().toISOString();
      serverUberState = {
        conversation_id: "conv-vm-1",
        status: "running",
        activity_ticker: "Inspecting crews",
        started_at: nowIso,
        partial_reply:
          "Working on `TKT-0081` and `.agent-board/SPEC.md` <script>alert(1)</script>",
        active_steps: [
          { label: "Check crews <img src=x onerror=alert(1)>", tool: "run_command" },
        ],
        messages: [
          { id: "m1", role: "user", content: req.message, timestamp: nowIso, attachments: [] },
        ],
        error: null,
      };
      const clone = JSON.parse(JSON.stringify(serverUberState));
      return { ok: true, status: 202, json: async () => clone };
    }
    if (String(url) === "/api/uber-agent/stop") {
      const nowIso = new Date().toISOString();
      serverUberState = {
        conversation_id: "conv-vm-1",
        status: "idle",
        activity_ticker: null,
        started_at: null,
        partial_reply: "",
        active_steps: [],
        messages: [
          { id: "m1", role: "user", content: "Hello", timestamp: nowIso, attachments: [] },
          {
            id: "m2", role: "assistant",
            content:
              "Check `TKT-0081` and `.agent-board/SPEC.md`\n\n```js\nconst wide = 123;\n```",
            timestamp: nowIso,
            duration_seconds: 12.0,
            steps: [{ label: "Read SPEC.md", tool: "read_file" }],
            interrupted: true,
          },
        ],
        error: null,
      };
      const clone = JSON.parse(JSON.stringify(serverUberState));
      return { ok: true, status: 200, json: async () => clone };
    }
    if (String(url) === "/api/uber-agent/reset") {
      serverUberState = {
        conversation_id: null, status: "idle", activity_ticker: null, started_at: null,
        partial_reply: "", active_steps: [], messages: [], error: null,
      };
      const clone = JSON.parse(JSON.stringify(serverUberState));
      return { ok: true, status: 200, json: async () => clone };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  },
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math, JSON,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval: () => {},
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

async function flush() {
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
}

(async () => {
  vm.runInContext(code, sandbox);
  await flush();

  // 1. Open via Ctrl+Shift+K -> pushes history, renders empty starter chips
  documentMock.dispatchEvent({
    type: "keydown", key: "K", ctrlKey: true, shiftKey: true, altKey: false,
  });
  await flush();
  const openedByShortcut = !byId["uber-agent-drawer"].classList.contains("hidden");
  const starterChipCount = byId["uber-agent-thread"].querySelectorAll(".uber-starter-chip").length;
  const pushedHistoryOnOpen = historyCalls.some(
    (c) => c[0] === "pushState" && c[1].__uberAgentDrawer === true
  );

  // 2. Paste screenshot -> attaches preview; invalid upload shows error without wiping draft
  byId["uber-agent-input"].value = "Check screenshot";
  const goodFile = { name: "pasted.png", type: "image/png", size: 68 };
  byId["uber-agent-input"].dispatchEvent({
    type: "paste",
    clipboardData: { items: [{ type: "image/png", getAsFile: () => goodFile }] },
  });
  await flush();
  const previewWrap = byId["uber-agent-attachments-preview"];
  const attachedThumbs = previewWrap.querySelectorAll(".uber-attachment-item").length;

  nextUploadStatus = 400;
  const badFile = { name: "bad.svg", type: "image/svg+xml", size: 40 };
  byId["uber-agent-input"].dispatchEvent({
    type: "paste",
    clipboardData: { items: [{ type: "image/svg+xml", getAsFile: () => badFile }] },
  });
  await flush();
  const uploadErrShown = !byId["uber-agent-error"].classList.contains("hidden");
  const draftPreservedAfterErr = byId["uber-agent-input"].value === "Check screenshot";

  // 3. Context toggle pill & Enter to send -> enters running state with Stop button
  const contextLabelOn = byId["uber-agent-context-label"].textContent;
  byId["uber-agent-context-btn"].click();
  const contextLabelOff = byId["uber-agent-context-label"].textContent;
  byId["uber-agent-context-btn"].click();

  byId["uber-agent-input"].dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false });
  await flush();
  const isStopButtonWhileRunning =
    byId["uber-agent-submit-btn"].classList.contains("is-stop") &&
    byId["uber-agent-submit-icon"].textContent === "■";
  const newChatEnabledWhileRunning = byId["uber-agent-new-chat-btn"].disabled === false;
  const sentReq = fetchLog.find((f) => f.url === "/api/uber-agent/message");
  const sentPayload = JSON.parse(sentReq.body);

  // 4. Close via Escape while running -> pulse dot appears on collapsed trigger
  documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
  await flush();
  const closedByEsc = byId["uber-agent-drawer"].classList.contains("hidden");
  const dotVisibleWhileRunningCollapsed =
    !byId["uber-agent-trigger-dot"].classList.contains("hidden");

  // 5. Reopen via Alt+A -> dot hides, stop turn -> Worked for 12s + Interrupted + jump chips
  documentMock.dispatchEvent({
    type: "keydown", key: "a", altKey: true, ctrlKey: false, shiftKey: false,
  });
  await flush();
  const dotHiddenWhenOpen = byId["uber-agent-trigger-dot"].classList.contains("hidden");
  byId["uber-agent-submit-btn"].click();
  await flush();
  const traceToggle = byId["uber-agent-thread"].querySelector(".uber-trace-toggle");
  const traceLabel = traceToggle ? traceToggle.textContent : "";
  const hasInterruptedNote = byId["uber-agent-thread"].textContent.includes("Interrupted");

  // 6. Horizontal swipe inside wide <pre> must NOT dismiss mobile drawer
  const preNode = byId["uber-agent-thread"].querySelector("pre");
  if (preNode) { preNode.scrollWidth = 900; preNode.clientWidth = 300; }
  const drawer = byId["uber-agent-drawer"];
  const preTarget = preNode || drawer;
  drawer.dispatchEvent({
    type: "touchstart", target: preTarget, touches: [{ clientX: 20, clientY: 200 }],
  });
  drawer.dispatchEvent({
    type: "touchmove", target: preTarget, touches: [{ clientX: 160, clientY: 205 }],
  });
  drawer.dispatchEvent({ type: "touchend" });
  const stayedOpenAfterPreSwipe = !drawer.classList.contains("hidden");

  // 7. Right swipe on drawer canvas (dx >= 72) dismisses drawer cleanly
  drawer.dispatchEvent({
    type: "touchstart", target: drawer, touches: [{ clientX: 20, clientY: 200 }],
  });
  drawer.dispatchEvent({
    type: "touchmove", target: drawer, touches: [{ clientX: 140, clientY: 210 }],
  });
  drawer.dispatchEvent({ type: "touchend" });
  const dismissedByRightSwipe = drawer.classList.contains("hidden");

  // 8. Reopen, test popstate Back-swipe close & scroll restoration
  currentScrollY = 415;
  byId["uber-agent-toggle-btn"].click();
  await flush();
  currentScrollY = 0;
  for (const fn of winListeners.get("popstate") || []) fn({ state: null });
  const closedByPopstate = drawer.classList.contains("hidden");
  const restoredScrollY = currentScrollY;

  // 9. Reopen on mobile (390px), click TKT-0081 jump chip -> auto-closes drawer
  byId["uber-agent-toggle-btn"].click();
  await flush();
  const ticketJumpBtn = byId["uber-agent-thread"].querySelector(".note-token-ticket");
  if (ticketJumpBtn) ticketJumpBtn.click();
  await flush();
  const autoClosedOnMobileJump = drawer.classList.contains("hidden");

  // 10. Reopen, click '+' New Chat -> inline confirmation; first Escape dismisses confirm only
  byId["uber-agent-toggle-btn"].click();
  await flush();
  byId["uber-agent-new-chat-btn"].click();
  const confirmVisible = !byId["uber-agent-reset-confirm"].classList.contains("hidden");
  documentMock.dispatchEvent({ type: "keydown", key: "Escape" });
  const confirmClosedByEsc = byId["uber-agent-reset-confirm"].classList.contains("hidden");
  const drawerStillOpenAfterFirstEsc = !drawer.classList.contains("hidden");

  console.log(JSON.stringify({
    innerHtmlSets,
    openedByShortcut,
    starterChipCount,
    pushedHistoryOnOpen,
    attachedThumbs,
    uploadErrShown,
    draftPreservedAfterErr,
    contextLabelOn,
    contextLabelOff,
    isStopButtonWhileRunning,
    newChatEnabledWhileRunning,
    sentPayload,
    closedByEsc,
    dotVisibleWhileRunningCollapsed,
    dotHiddenWhenOpen,
    traceLabel,
    hasInterruptedNote,
    stayedOpenAfterPreSwipe,
    dismissedByRightSwipe,
    closedByPopstate,
    restoredScrollY,
    autoClosedOnMobileJump,
    confirmVisible,
    confirmClosedByEsc,
    drawerStillOpenAfterFirstEsc,
  }));
})();
"""


def test_frontend_uber_agent_sidebar_runtime_behavior(tmp_path: Path) -> None:
    """AC-4..8 & GÖDEL: Node VM checks for shortcuts, paste, streaming, swipe, and popstate."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")

    app_js = materialized_app_js_path()
    harness = tmp_path / "uber_sidebar_harness.js"
    harness.write_text(_NODE_SIDEBAR_HARNESS, encoding="utf-8")

    proc = subprocess.run(
        [node_bin, str(harness), str(app_js)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())

    assert res["innerHtmlSets"] == 0
    assert res["openedByShortcut"] is True
    assert res["starterChipCount"] == 3
    assert res["pushedHistoryOnOpen"] is True
    assert res["attachedThumbs"] == 1
    assert res["uploadErrShown"] is True
    assert res["draftPreservedAfterErr"] is True
    assert res["contextLabelOn"] == "Context · Overview"
    assert res["contextLabelOff"] == "Context · Off"
    assert res["isStopButtonWhileRunning"] is True
    assert res["newChatEnabledWhileRunning"] is True
    assert res["sentPayload"]["context"]["tab"] == "overview"
    assert res["sentPayload"]["attachments"] == ["0123456789abcdef0123456789abcdef.png"]
    assert res["closedByEsc"] is True
    assert res["dotVisibleWhileRunningCollapsed"] is True
    assert res["dotHiddenWhenOpen"] is True
    assert "Worked for 12s" in res["traceLabel"]
    assert res["hasInterruptedNote"] is True
    assert res["stayedOpenAfterPreSwipe"] is True
    assert res["dismissedByRightSwipe"] is True
    assert res["closedByPopstate"] is True
    assert res["restoredScrollY"] == 415
    assert res["autoClosedOnMobileJump"] is True
    assert res["confirmVisible"] is True
    assert res["confirmClosedByEsc"] is True
    assert res["drawerStillOpenAfterFirstEsc"] is True
