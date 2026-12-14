"""Live CLI transcript tail-sync and terminal lock detection for hybrid Uber Chat."""

from __future__ import annotations

import contextlib
import json
import logging
import os
from pathlib import Path

from nostromo_hq.collectors.ide_mirror import (
    TAIL_READ_BYTES,
    IdeMirrorError,
    _parse_transcript_events,
    _read_tail_events,
    _safe_transcript_path,
)
from nostromo_hq.collectors.uber_agent_io import UberAgentError
from nostromo_hq.collectors.uber_sync_common import (
    _VIEW_CTX_SUFFIX_RE,
    _normalize_for_dedupe,
    merge_transcript_turns_into_state,
)
from nostromo_hq.models import UberAgentState

logger = logging.getLogger(__name__)

TERMINAL_LOCK_FILENAME = "uber-terminal.lock"
__all__ = [
    "TERMINAL_LOCK_FILENAME",
    "_VIEW_CTX_SUFFIX_RE",
    "_normalize_for_dedupe",
    "detect_active_terminal_session",
    "ensure_terminal_not_active",
    "get_terminal_lock_path",
    "read_latest_cli_transcript_msg_id",
    "refresh_state_with_cli_sync",
    "sync_cli_transcript_into_state",
]


def get_terminal_lock_path(chat_file: Path) -> Path:
    """Return the companion lockfile path used by ~/.local/bin/uber-resume."""
    return chat_file.parent / TERMINAL_LOCK_FILENAME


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


def detect_active_terminal_session(
    lock_file: Path,
    conversation_id: str | None,
) -> tuple[bool, int | None]:
    """Detect whether an interactive uber-resume terminal session holds the lock."""
    if not lock_file.exists() or lock_file.is_symlink():
        return (False, None)
    try:
        raw = json.loads(lock_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return (False, None)
    if not isinstance(raw, dict):
        return (False, None)

    pid = raw.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return (False, None)

    if not _is_pid_alive(pid):
        with contextlib.suppress(OSError):
            lock_file.unlink()
        return (False, None)

    lock_conv_id = raw.get("conversation_id")
    if (
        isinstance(lock_conv_id, str)
        and lock_conv_id.strip()
        and conversation_id
        and lock_conv_id.strip() != conversation_id.strip()
    ):
        return (False, None)

    return (True, pid)


def read_latest_cli_transcript_msg_id(
    transcripts_dir: Path,
    conversation_id: str | None,
) -> tuple[str | None, tuple[int, int] | None]:
    """Return the latest visible message ID and (mtime_ns, size) of a CLI transcript."""
    if not conversation_id:
        return (None, None)
    try:
        transcript_path = _safe_transcript_path(transcripts_dir, conversation_id)
        st = transcript_path.stat()
    except (IdeMirrorError, OSError):
        return (None, None)

    stat_sig = (st.st_mtime_ns, st.st_size)
    events = _read_tail_events(transcript_path, max_bytes=TAIL_READ_BYTES)
    parsed, _ = _parse_transcript_events(events)
    visible = [msg for msg in parsed if (msg.content or "").strip()]
    if not visible:
        return (None, stat_sig)
    return (visible[-1].id, stat_sig)


def sync_cli_transcript_into_state(
    state: UberAgentState,
    *,
    transcripts_dir: Path,
    last_stat: tuple[int, int] | None,
) -> tuple[bool, tuple[int, int] | None]:
    """Merge new turns from ~/.gemini/antigravity-cli/brain/<conv>/transcript.jsonl into state.

    Returns ``(mutated, new_stat_sig)``. Never duplicates turns already captured by web UI.
    """
    if not state.conversation_id or state.status == "running":
        return (False, last_stat)

    try:
        transcript_path = _safe_transcript_path(transcripts_dir, state.conversation_id)
        st = transcript_path.stat()
    except (IdeMirrorError, OSError):
        return (False, last_stat)

    stat_sig = (st.st_mtime_ns, st.st_size)
    if last_stat is not None and stat_sig == last_stat and state.last_cli_transcript_msg_id:
        return (False, stat_sig)

    events = _read_tail_events(transcript_path, max_bytes=TAIL_READ_BYTES)
    parsed, _ = _parse_transcript_events(events)
    visible = [msg for msg in parsed if (msg.content or "").strip()]
    if not visible:
        return (False, stat_sig)

    latest_id = visible[-1].id
    existing_non_handoff = [m for m in state.messages if not m.is_handoff]

    # First-time baseline on a pre-existing web chat: record watermark without duplicating history.
    if not state.last_cli_transcript_msg_id and existing_non_handoff:
        state.last_cli_transcript_msg_id = latest_id
        return (True, stat_sig)

    added, latest_id, now_iso = merge_transcript_turns_into_state(
        state,
        visible,
        conv_id=state.conversation_id,
        watermark_id=state.last_cli_transcript_msg_id,
        msg_id_prefix="cli",
        origin="terminal",
        fallback_tail=6,
        initial_tail=None,
        dedupe_window=8,
        strip_view_ctx=True,
    )

    watermark_changed = state.last_cli_transcript_msg_id != latest_id
    state.last_cli_transcript_msg_id = latest_id
    if added:
        state.updated_at = now_iso
    return (added or watermark_changed, stat_sig)


def refresh_state_with_cli_sync(
    state: UberAgentState,
    *,
    chat_file: Path,
    transcripts_dir: Path,
    last_stat: tuple[int, int] | None,
) -> tuple[bool, tuple[int, int] | None]:
    """Update terminal lock status and ingest any new CLI transcript turns into state."""
    active, pid = detect_active_terminal_session(
        get_terminal_lock_path(chat_file),
        state.conversation_id,
    )
    state.terminal_active = active
    state.terminal_pid = pid
    return sync_cli_transcript_into_state(
        state,
        transcripts_dir=transcripts_dir,
        last_stat=last_stat,
    )


def ensure_terminal_not_active(chat_file: Path, conversation_id: str | None) -> None:
    """Raise 409 UberAgentError if an interactive uber-resume terminal session holds the lock."""
    active, pid = detect_active_terminal_session(
        get_terminal_lock_path(chat_file),
        conversation_id,
    )
    if active:
        pid_label = f" (PID {pid})" if pid else ""
        raise UberAgentError(
            409,
            f"Interactive uber-resume terminal session{pid_label} is active on this conversation. "
            "Exit it (Ctrl+D / /exit) before sending from HQ.",
        )
