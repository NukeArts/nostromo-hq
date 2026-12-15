"""Isolated state, mock runners, and server helpers for Uber Chat sessions."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import time
from collections.abc import AsyncIterator
from pathlib import Path
from threading import Event
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.config import DashboardSettings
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


def _blocking_runner(started: Event):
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
