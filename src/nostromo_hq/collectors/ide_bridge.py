"""Direct Phone -> Antigravity IDE live bridge state, inbox queue, and socket wakeup."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.ide_mirror import (
    IdeMirrorError,
    _parse_iso_utc,
    validate_conversation_id,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import IdeBridgeSendResponse, IdeLiveMessage

logger = logging.getLogger(__name__)

BRIDGE_STATE_FILENAME = "ide-bridge.json"
BRIDGE_INBOX_FILENAME = "ide-bridge-inbox.jsonl"
BRIDGE_HISTORY_FILENAME = "ide-bridge-history.jsonl"
BRIDGE_SOCKET_FILENAME = "ide-bridge.sock"
MAX_BRIDGE_HISTORY_BYTES = 512 * 1024
MAX_BRIDGE_MESSAGE_CHARS = 8000


def _bridge_dir(settings: DashboardSettings) -> Path:
    return settings.uber_agent_chat_file.parent


def _now_utc_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_bridge_state(settings: DashboardSettings) -> dict[str, Any] | None:
    state_path = _bridge_dir(settings) / BRIDGE_STATE_FILENAME
    if not state_path.exists() or state_path.is_symlink():
        return None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def get_ide_bridge_status(
    settings: DashboardSettings,
    conversation_id: str | None,
    *,
    now: datetime | None = None,
) -> tuple[bool, str | None, Path | None]:
    """Return ``(armed, armed_at, socket_path)`` for the given IDE conversation_id."""
    if not conversation_id:
        return (False, None, None)
    data = _read_bridge_state(settings)
    if not data:
        return (False, None, None)

    bridge_conv = str(data.get("conversation_id") or "").strip()
    if bridge_conv != conversation_id.strip():
        return (False, None, None)

    armed_at = (
        data.get("armed_at").strip()
        if isinstance(data.get("armed_at"), str) and data.get("armed_at").strip()
        else None
    )
    raw_sock = data.get("socket_path")
    sock_path: Path | None = None
    if isinstance(raw_sock, str) and raw_sock.strip():
        candidate = Path(raw_sock.strip())
        base_dir = _bridge_dir(settings).resolve()
        try:
            if not candidate.is_symlink() and candidate.parent.resolve() == base_dir:
                sock_path = candidate
        except OSError:
            sock_path = None

    pid = data.get("pid")
    if isinstance(pid, int) and not isinstance(pid, bool) and _is_pid_alive(pid):
        return (True, armed_at, sock_path)

    # Grace window while the IDE agent is actively processing a delivered phone turn.
    if str(data.get("state") or "").strip().lower() == "processing":
        until_dt = _parse_iso_utc(data.get("processing_until"))
        now_utc = (now or datetime.now(UTC)).astimezone(UTC)
        if until_dt is not None and now_utc <= until_dt:
            return (True, armed_at, None)

    return (False, None, None)


def _append_jsonl_line(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise IdeMirrorError(400, "Symlinks are not permitted for IDE bridge files.")
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _wake_unix_socket(sock_path: Path | None) -> bool:
    if sock_path is None or not sock_path.exists() or sock_path.is_symlink():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(sock_path))
            client.sendall(b'{"wake":true}\n')
            with contextlib.suppress(OSError):
                client.recv(64)
        return True
    except OSError as exc:
        logger.debug("IDE bridge socket wakeup skipped (%s): %s", sock_path, exc)
        return False


def send_ide_bridge_message(
    settings: DashboardSettings,
    *,
    conversation_id: str,
    message: str,
) -> IdeBridgeSendResponse:
    """Queue a phone/web message for an armed Antigravity IDE conversation and wake its listener."""
    cid = validate_conversation_id(conversation_id)
    cleaned = message.strip()
    if not cleaned:
        raise IdeMirrorError(400, "Message must not be empty.")
    if len(cleaned) > MAX_BRIDGE_MESSAGE_CHARS:
        raise IdeMirrorError(400, f"Message exceeds {MAX_BRIDGE_MESSAGE_CHARS} characters.")

    armed, _armed_at, sock_path = get_ide_bridge_status(settings, cid)
    if not armed:
        raise IdeMirrorError(
            409,
            "IDE Bridge is not armed for this IDE session. "
            "Run /ide-bridge in Antigravity IDE first.",
        )

    msg_id = f"bridge-{uuid.uuid4().hex[:12]}"
    ts = _now_utc_iso()
    record = {
        "id": msg_id,
        "conversation_id": cid,
        "content": cleaned,
        "timestamp": ts,
    }

    bridge_root = _bridge_dir(settings)
    _append_jsonl_line(bridge_root / BRIDGE_HISTORY_FILENAME, record)
    _append_jsonl_line(bridge_root / BRIDGE_INBOX_FILENAME, record)
    woke = _wake_unix_socket(sock_path)

    return IdeBridgeSendResponse(
        ok=True,
        id=msg_id,
        conversation_id=cid,
        timestamp=ts,
        woke_listener=woke,
        queued=True,
    )


def load_ide_bridge_history(
    settings: DashboardSettings,
    conversation_id: str | None,
) -> list[IdeLiveMessage]:
    """Read recent phone-sent IDE bridge user bubbles for the selected conversation."""
    if not conversation_id:
        return []
    hist_path = _bridge_dir(settings) / BRIDGE_HISTORY_FILENAME
    if not hist_path.is_file() or hist_path.is_symlink():
        return []
    try:
        with hist_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            if size <= 0:
                return []
            if size > MAX_BRIDGE_HISTORY_BYTES:
                fh.seek(size - MAX_BRIDGE_HISTORY_BYTES)
                raw = fh.read(MAX_BRIDGE_HISTORY_BYTES)
                nl = raw.find(b"\n")
                raw = raw[nl + 1 :] if nl != -1 else b""
            else:
                fh.seek(0)
                raw = fh.read()
    except OSError:
        return []

    messages: list[IdeLiveMessage] = []
    for chunk in raw.split(b"\n"):
        if not chunk:
            continue
        try:
            item = json.loads(chunk.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict) or item.get("conversation_id") != conversation_id:
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        messages.append(
            IdeLiveMessage(
                id=str(item.get("id") or f"bridge-{len(messages)}"),
                role="user",
                content=content,
                timestamp=(
                    item.get("timestamp").strip()
                    if isinstance(item.get("timestamp"), str) and item.get("timestamp").strip()
                    else None
                ),
                steps=[],
            )
        )
    return messages


def merge_ide_and_bridge_messages(
    transcript_messages: list[IdeLiveMessage],
    bridge_messages: list[IdeLiveMessage],
) -> list[IdeLiveMessage]:
    """Merge phone-sent IDE bridge user bubbles chronologically into transcript messages."""
    if not bridge_messages:
        return transcript_messages
    combined: list[tuple[float, int, IdeLiveMessage]] = []
    fallback_epoch = 0.0
    for idx, msg in enumerate(transcript_messages):
        dt = _parse_iso_utc(msg.timestamp)
        ts_val = dt.timestamp() if dt is not None else fallback_epoch + idx * 0.001
        fallback_epoch = max(fallback_epoch, ts_val)
        combined.append((ts_val, idx, msg))

    offset = len(transcript_messages)
    for b_idx, msg in enumerate(bridge_messages):
        dt = _parse_iso_utc(msg.timestamp)
        ts_val = dt.timestamp() if dt is not None else fallback_epoch + (b_idx + 1) * 0.001
        combined.append((ts_val, offset + b_idx, msg))

    combined.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in combined]
