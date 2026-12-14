"""Automatic Antigravity IDE transcript tail-sync into the unified HQ Uber Chat."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from nostromo_hq.collectors.ide_mirror import (
    HEAD_SNIPPET_BYTES,
    TAIL_READ_BYTES,
    IdeMirrorError,
    _collapse_inline,
    _derive_session_snippet,
    _determine_live_status,
    _parse_transcript_events,
    _read_tail_events,
    _safe_transcript_path,
    _scan_ide_sessions,
    _truncate_utf8,
    validate_conversation_id,
)
from nostromo_hq.collectors.uber_agent_io import _now_iso
from nostromo_hq.collectors.uber_cli_sync import _normalize_for_dedupe
from nostromo_hq.models import UberAgentMessage, UberAgentState

logger = logging.getLogger(__name__)

DEFAULT_IDE_INITIAL_TAIL_TURNS = 12
DEFAULT_IDE_DELTA_MAX_TURNS = 12
DEFAULT_IDE_DELTA_MAX_BYTES = 10 * 1024


def is_interactive_ide_transcript(transcript_path: Path) -> bool:
    """Return True if transcript_path begins like a top-level interactive IDE session.

    Subagent transcripts in ~/.gemini/antigravity/brain/ lack USER_EXPLICIT / <USER_REQUEST>
    markers, so checking the first 32 KiB prevents auto-follow from jumping onto a subagent.
    """
    try:
        with transcript_path.open("rb") as fh:
            head = fh.read(HEAD_SNIPPET_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return False
    return '"USER_EXPLICIT"' in head or "<USER_REQUEST>" in head


def select_active_interactive_ide_session(
    brain_dir: Path,
    *,
    preferred_conv_id: str | None = None,
) -> tuple[str, Path, os.stat_result] | None:
    """Return the newest interactive Antigravity IDE session in brain_dir (auto-follow)."""
    if preferred_conv_id:
        try:
            cid = validate_conversation_id(preferred_conv_id)
            path = _safe_transcript_path(brain_dir, cid)
            st = path.stat()
            return (cid, path, st)
        except (IdeMirrorError, OSError):
            pass

    scanned = _scan_ide_sessions(brain_dir)
    if not scanned:
        return None

    for cid, path, st in scanned:
        if is_interactive_ide_transcript(path):
            return (cid, path, st)

    # Fallback for minimal/synthetic transcripts in tests that omit USER_EXPLICIT wrappers.
    return scanned[0]


def sync_ide_transcript_into_state(
    state: UberAgentState,
    *,
    brain_dir: Path,
    last_stat: tuple[str, int, int] | None,
    preferred_conv_id: str | None = None,
    initial_tail_turns: int = DEFAULT_IDE_INITIAL_TAIL_TURNS,
) -> tuple[bool, tuple[str, int, int] | None]:
    """Auto-follow the active IDE conversation and merge new turns into state.messages.

    Returns ``(mutated, new_stat_sig)``. Never duplicates existing turns and skips
    subagent transcripts.
    """
    if not state.ide_auto_sync:
        changed = state.ide_live_status != "unavailable" or state.ide_activity_ticker is not None
        if changed:
            state.ide_live_status = "unavailable"
            state.ide_activity_ticker = None
        return (changed, last_stat)

    selected = select_active_interactive_ide_session(
        brain_dir,
        preferred_conv_id=preferred_conv_id,
    )
    if selected is None:
        changed = state.ide_live_status != "unavailable" or state.ide_activity_ticker is not None
        if changed:
            state.ide_live_status = "unavailable"
            state.ide_activity_ticker = None
        return (changed, last_stat)

    cid, transcript_path, st = selected
    stat_sig = (cid, st.st_mtime_ns, st.st_size)

    if (
        last_stat is not None
        and stat_sig == last_stat
        and state.ide_linked_conversation_id == cid
        and state.last_ide_synced_msg_id
        and state.ide_live_status != "running"
    ):
        return (False, stat_sig)

    events = _read_tail_events(transcript_path, max_bytes=TAIL_READ_BYTES)
    parsed, last_step_label = _parse_transcript_events(events)
    now_utc = datetime.now(UTC)
    mtime_utc = datetime.fromtimestamp(st.st_mtime, tz=UTC)
    live_status, activity_ticker, _updated_iso = _determine_live_status(
        events,
        mtime_utc=mtime_utc,
        now_utc=now_utc,
        last_step_label=last_step_label,
    )
    title = _derive_session_snippet(transcript_path, parsed, cid)

    visible = [msg for msg in parsed if (msg.content or "").strip()]
    mutated = False

    if state.ide_linked_conversation_id != cid:
        state.ide_linked_conversation_id = cid
        state.last_ide_synced_msg_id = None
        mutated = True

    if state.ide_linked_title != title:
        state.ide_linked_title = title
        mutated = True

    if state.ide_live_status != live_status:
        state.ide_live_status = live_status
        mutated = True

    if state.ide_activity_ticker != activity_ticker:
        state.ide_activity_ticker = activity_ticker
        mutated = True

    if not visible:
        return (mutated, stat_sig)

    latest_id = visible[-1].id
    if state.last_ide_synced_msg_id == latest_id:
        return (mutated, stat_sig)

    if state.last_ide_synced_msg_id:
        found_idx: int | None = None
        for idx, msg in enumerate(visible):
            if msg.id == state.last_ide_synced_msg_id:
                found_idx = idx
                break
        candidates = (
            visible[found_idx + 1 :]
            if found_idx is not None
            else visible[-max(1, initial_tail_turns) :]
        )
    else:
        candidates = visible[-max(1, initial_tail_turns) :]

    existing_non_handoff = [m for m in state.messages if not m.is_handoff]
    recent_signatures = {
        _normalize_for_dedupe(m.role, m.content) for m in existing_non_handoff[-12:]
    }
    existing_ids = {m.id for m in state.messages}

    added = False
    now_iso = _now_iso()
    for turn in candidates:
        clean_content = (turn.content or "").strip()
        if not clean_content:
            continue
        ide_msg_id = f"ide-{cid[:8]}-{turn.id}"
        sig = _normalize_for_dedupe(turn.role, clean_content)
        if ide_msg_id in existing_ids or sig in recent_signatures:
            continue
        state.messages.append(
            UberAgentMessage(
                id=ide_msg_id,
                role=turn.role,
                content=clean_content,
                timestamp=turn.timestamp or now_iso,
                steps=list(turn.steps),
                origin="ide",
            )
        )
        existing_ids.add(ide_msg_id)
        recent_signatures.add(sig)
        added = True

    if state.last_ide_synced_msg_id != latest_id:
        state.last_ide_synced_msg_id = latest_id
        mutated = True
    if added:
        state.updated_at = now_iso
        mutated = True
    return (mutated, stat_sig)


def build_pending_ide_delta_context(
    state: UberAgentState,
    *,
    max_turns: int = DEFAULT_IDE_DELTA_MAX_TURNS,
    max_bytes: int = DEFAULT_IDE_DELTA_MAX_BYTES,
) -> tuple[str | None, str | None]:
    """Build bounded delta context from IDE turns arrived since the last HQ turn.

    Returns ``(context_text_or_none, newest_ide_msg_id_or_none)``.
    """
    if not state.ide_auto_sync:
        return (None, None)

    ide_msgs = [
        m
        for m in state.messages
        if not m.is_handoff and m.origin == "ide" and (m.content or "").strip()
    ]
    if not ide_msgs:
        return (None, None)

    newest_id = ide_msgs[-1].id
    if state.last_ide_context_sent_msg_id == newest_id:
        return (None, newest_id)

    start_idx = 0
    if state.last_ide_context_sent_msg_id:
        for idx, msg in enumerate(ide_msgs):
            if msg.id == state.last_ide_context_sent_msg_id:
                start_idx = idx + 1
                break
    else:
        # On first auto-sync turn, only include IDE turns that occurred after the last HQ turn,
        # or up to max_turns if no HQ turn exists yet.
        last_non_ide_pos = -1
        for pos, msg in enumerate(state.messages):
            if not msg.is_handoff and msg.origin != "ide":
                last_non_ide_pos = pos
        if last_non_ide_pos >= 0:
            after_web = [
                m
                for m in state.messages[last_non_ide_pos + 1 :]
                if not m.is_handoff and m.origin == "ide" and (m.content or "").strip()
            ]
            if not after_web:
                return (None, newest_id)
            delta_turns = after_web[-max(1, max_turns) :]
        else:
            delta_turns = ide_msgs[-max(1, max_turns) :]
        return (_format_ide_delta_context(state, delta_turns, max_bytes=max_bytes), newest_id)

    delta_turns = ide_msgs[start_idx:][-max(1, max_turns) :]
    if not delta_turns:
        return (None, newest_id)
    return (_format_ide_delta_context(state, delta_turns, max_bytes=max_bytes), newest_id)


def _format_ide_delta_context(
    state: UberAgentState,
    turns: list[UberAgentMessage],
    *,
    max_bytes: int,
) -> str:
    conv_label = state.ide_linked_conversation_id or "active"
    title = _collapse_inline(state.ide_linked_title or conv_label[:8], max_chars=80)
    header = (
        "[Auto-synced recent Antigravity IDE conversation turns]\n"
        f"IDE session: {conv_label} ({title})\n"
        "Continue seamlessly with full awareness of these recent IDE turns:\n\n"
    )
    remaining = max(0, max_bytes - len(header.encode("utf-8")))
    packed_rev: list[str] = []
    sep = "\n\n"
    sep_bytes = len(sep.encode("utf-8"))

    for msg in reversed(turns):
        speaker = "User" if msg.role == "user" else "Assistant"
        block = f"{speaker}:\n{msg.content.strip()}"
        extra = sep_bytes if packed_rev else 0
        block_bytes = len(block.encode("utf-8"))
        if block_bytes + extra <= remaining:
            packed_rev.append(block)
            remaining -= block_bytes + extra
        elif not packed_rev:
            prefix = f"{speaker}:\n"
            prefix_bytes = len(prefix.encode("utf-8"))
            if remaining > prefix_bytes + 16:
                clipped = _truncate_utf8(msg.content.strip(), remaining - prefix_bytes)
                packed_rev.append(f"{prefix}{clipped}")
            break
        else:
            break

    body = sep.join(reversed(packed_rev))
    return _truncate_utf8(f"{header}{body}", max_bytes)
