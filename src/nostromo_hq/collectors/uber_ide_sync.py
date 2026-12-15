"""Automatic Antigravity IDE transcript tail-sync into the unified HQ Uber Chat."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from nostromo_hq.collectors.ide_mirror import (
    HEAD_SNIPPET_BYTES,
    QUICK_STATUS_TAIL_BYTES,
    TAIL_READ_BYTES,
    IdeMirrorError,
    _collapse_inline,
    _derive_session_snippet,
    _determine_live_status,
    _format_utc_iso,
    _parse_transcript_events,
    _read_tail_events,
    _safe_transcript_path,
    _scan_ide_sessions,
    _truncate_utf8,
    validate_conversation_id,
)
from nostromo_hq.collectors.uber_sync_common import (
    merge_transcript_turns_into_state,
    pack_turn_blocks_utf8,
)
from nostromo_hq.models import UberAgentMessage, UberAgentState, UberIdeSessionItem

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
    strict_preferred: bool = False,
) -> tuple[str, Path, os.stat_result] | None:
    """Return the newest interactive Antigravity IDE session in brain_dir (or pinned session)."""
    if preferred_conv_id:
        try:
            cid = validate_conversation_id(preferred_conv_id)
            path = _safe_transcript_path(brain_dir, cid)
            st = path.stat()
            return (cid, path, st)
        except (IdeMirrorError, OSError):
            if strict_preferred:
                return None

    scanned = _scan_ide_sessions(brain_dir)
    if not scanned:
        return None

    for cid, path, st in scanned:
        if is_interactive_ide_transcript(path):
            return (cid, path, st)

    # Fallback for minimal/synthetic transcripts in tests that omit USER_EXPLICIT wrappers.
    return scanned[0]


def list_recent_ide_sessions(
    brain_dir: Path,
    *,
    linked_conv_id: str | None = None,
    limit: int = 10,
) -> list[UberIdeSessionItem]:
    """Return recent interactive Antigravity IDE conversations for the Chats switcher."""
    scanned = _scan_ide_sessions(brain_dir)
    if not scanned:
        return []

    interactive = [item for item in scanned if is_interactive_ide_transcript(item[1])]
    candidates = interactive if interactive else scanned
    now_utc = datetime.now(UTC)
    items: list[UberIdeSessionItem] = []

    for cid, transcript_path, st in candidates[: max(1, limit)]:
        events = _read_tail_events(transcript_path, max_bytes=QUICK_STATUS_TAIL_BYTES)
        parsed, last_step_label = _parse_transcript_events(events)
        mtime_utc = datetime.fromtimestamp(st.st_mtime, tz=UTC)
        live_status, _ticker, updated_iso = _determine_live_status(
            events,
            mtime_utc=mtime_utc,
            now_utc=now_utc,
            last_step_label=last_step_label,
        )
        title = _derive_session_snippet(transcript_path, parsed, cid)
        items.append(
            UberIdeSessionItem(
                conversation_id=cid,
                title=title,
                updated_at=updated_iso or _format_utc_iso(mtime_utc),
                live_status=live_status,
                is_linked=(cid == linked_conv_id),
            )
        )
    return items


def _mark_ide_unavailable(state: UberAgentState) -> bool:
    """Mark the IDE unavailable and discard metadata for a conflicting pin."""
    changed = state.ide_live_status != "unavailable" or state.ide_activity_ticker is not None
    state.ide_live_status = "unavailable"
    state.ide_activity_ticker = None
    if state.ide_pinned_conversation_id not in (None, state.ide_linked_conversation_id):
        changed |= any(
            field is not None
            for field in (
                state.ide_linked_conversation_id,
                state.ide_linked_title,
                state.last_ide_synced_msg_id,
            )
        )
        state.ide_linked_conversation_id = None
        state.ide_linked_title = None
        state.last_ide_synced_msg_id = None
    return changed


def apply_session_ide_preferences(current: UberAgentState, target: UberAgentState) -> None:
    """Carry the global IDE selection across chats and keep compatible sync metadata."""
    target.ide_auto_sync = current.ide_auto_sync
    target.ide_pinned_conversation_id = current.ide_pinned_conversation_id
    if target.ide_pinned_conversation_id not in (None, target.ide_linked_conversation_id):
        _mark_ide_unavailable(target)


def _reconcile_ide_session_metadata(
    state: UberAgentState,
    *,
    cid: str,
    title: str,
    live_status: str,
    activity_ticker: str | None,
) -> bool:
    """Update IDE session metadata fields on state; return True if any field changed."""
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
    return mutated


def preserve_ide_watermark_on_reset(
    state: UberAgentState,
    *,
    previous_state: UberAgentState,
    brain_dir: Path,
) -> tuple[str, int, int] | None:
    """Capture the active IDE session's latest message watermark on a fresh reset state.

    Keeps ``IDE · Auto`` linked to the current IDE conversation at its latest visible
    message so subsequent polls do not backfill cleared history, while still syncing
    any future IDE turns that arrive after the reset.
    """
    if not state.ide_auto_sync:
        return None

    # Keep the last known boundary if the IDE transcript is temporarily unreadable.
    state.ide_pinned_conversation_id = previous_state.ide_pinned_conversation_id
    state.ide_linked_conversation_id = previous_state.ide_linked_conversation_id
    state.ide_linked_title = previous_state.ide_linked_title
    state.last_ide_synced_msg_id = previous_state.last_ide_synced_msg_id

    pinned_id = state.ide_pinned_conversation_id
    selected = select_active_interactive_ide_session(
        brain_dir,
        preferred_conv_id=pinned_id,
        strict_preferred=bool(pinned_id),
    )
    if selected is None:
        _mark_ide_unavailable(state)
        return None

    cid, transcript_path, st = selected
    stat_sig = (cid, st.st_mtime_ns, st.st_size)

    events = _read_tail_events(transcript_path, max_bytes=TAIL_READ_BYTES)
    if not events:
        return None

    parsed, last_step_label = _parse_transcript_events(events)
    live_status, activity_ticker, _updated_iso = _determine_live_status(
        events,
        mtime_utc=datetime.fromtimestamp(st.st_mtime, tz=UTC),
        now_utc=datetime.now(UTC),
        last_step_label=last_step_label,
    )
    title = _derive_session_snippet(transcript_path, parsed, cid)
    visible = [msg for msg in parsed if (msg.content or "").strip()]

    _reconcile_ide_session_metadata(
        state,
        cid=cid,
        title=title,
        live_status=live_status,
        activity_ticker=activity_ticker,
    )
    if visible:
        state.last_ide_synced_msg_id = visible[-1].id
    return stat_sig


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
        return (_mark_ide_unavailable(state), last_stat)

    pinned_id = state.ide_pinned_conversation_id
    if pinned_id:
        # Pinned IDE session resists hijacking by competing IDE notify hooks.
        effective_preferred: str | None = pinned_id
        strict_preferred = True
    else:
        effective_preferred = preferred_conv_id
        strict_preferred = False

    selected = select_active_interactive_ide_session(
        brain_dir,
        preferred_conv_id=effective_preferred,
        strict_preferred=strict_preferred,
    )
    if selected is None:
        return (_mark_ide_unavailable(state), None)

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
    live_status, activity_ticker, _updated_iso = _determine_live_status(
        events,
        mtime_utc=datetime.fromtimestamp(st.st_mtime, tz=UTC),
        now_utc=datetime.now(UTC),
        last_step_label=last_step_label,
    )
    title = _derive_session_snippet(transcript_path, parsed, cid)
    mutated = _reconcile_ide_session_metadata(
        state,
        cid=cid,
        title=title,
        live_status=live_status,
        activity_ticker=activity_ticker,
    )

    visible = [msg for msg in parsed if (msg.content or "").strip()]
    if not visible:
        return (mutated, stat_sig)

    added, latest_id, now_iso = merge_transcript_turns_into_state(
        state,
        visible,
        conv_id=cid,
        watermark_id=state.last_ide_synced_msg_id,
        msg_id_prefix="ide",
        origin="ide",
        fallback_tail=initial_tail_turns,
        initial_tail=initial_tail_turns,
        dedupe_window=12,
        strip_view_ctx=False,
    )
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
    packed = pack_turn_blocks_utf8(turns, remaining)
    body = "\n\n".join(packed)
    return _truncate_utf8(f"{header}{body}", max_bytes)
