"""Shared transcript turn-merging and UTF-8 budget packing helpers for Uber Chat sync."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Literal

from nostromo_hq.collectors.ide_mirror import _truncate_utf8
from nostromo_hq.collectors.uber_agent_io import _now_iso
from nostromo_hq.models import IdeLiveMessage, UberAgentMessage, UberAgentState

_VIEW_CTX_SUFFIX_RE = re.compile(r"\n*\s*\[Current nostromo-hq view:[^\]]*\]\s*$")


def _normalize_for_dedupe(role: str, content: str) -> tuple[str, str]:
    """Normalize role and message content for cross-channel turn deduplication."""
    text = (content or "").strip()
    if role == "user":
        text = _VIEW_CTX_SUFFIX_RE.sub("", text).strip()
    return (role, " ".join(text.split()))


def merge_transcript_turns_into_state(
    state: UberAgentState,
    visible_turns: Sequence[IdeLiveMessage],
    *,
    conv_id: str,
    watermark_id: str | None,
    msg_id_prefix: str,
    origin: Literal["web", "terminal", "ide"],
    fallback_tail: int,
    dedupe_window: int,
    initial_tail: int | None = None,
    strip_view_ctx: bool = False,
) -> tuple[bool, str, str]:
    """Slice new transcript turns past ``watermark_id`` and append non-duplicate turns.

    Returns ``(added, latest_id, now_iso)``. Callers remain responsible for updating
    their channel-specific watermark field and ``state.updated_at``.
    """
    if not visible_turns:
        return (False, "", "")

    latest_id = visible_turns[-1].id
    if watermark_id:
        if watermark_id == latest_id:
            return (False, latest_id, "")
        found_idx: int | None = None
        for idx, msg in enumerate(visible_turns):
            if msg.id == watermark_id:
                found_idx = idx
                break
        candidates = (
            visible_turns[found_idx + 1 :]
            if found_idx is not None
            else visible_turns[-max(1, fallback_tail) :]
        )
    elif initial_tail is not None:
        candidates = visible_turns[-max(1, initial_tail) :]
    else:
        candidates = visible_turns

    existing_non_handoff = [m for m in state.messages if not m.is_handoff]
    recent_signatures = {
        _normalize_for_dedupe(m.role, m.content)
        for m in existing_non_handoff[-max(1, dedupe_window) :]
    }
    existing_ids = {m.id for m in state.messages}

    added = False
    now_iso = _now_iso()
    for turn in candidates:
        clean_content = (turn.content or "").strip()
        if strip_view_ctx and turn.role == "user":
            clean_content = _VIEW_CTX_SUFFIX_RE.sub("", clean_content).strip()
        if not clean_content:
            continue

        msg_id = f"{msg_id_prefix}-{conv_id[:8]}-{turn.id}"
        sig = _normalize_for_dedupe(turn.role, clean_content)
        if msg_id in existing_ids or sig in recent_signatures:
            continue

        state.messages.append(
            UberAgentMessage(
                id=msg_id,
                role=turn.role,
                content=clean_content,
                timestamp=turn.timestamp or now_iso,
                steps=list(turn.steps),
                origin=origin,
            )
        )
        existing_ids.add(msg_id)
        recent_signatures.add(sig)
        added = True

    return (added, latest_id, now_iso)


def _default_format_turn_block(msg: UberAgentMessage) -> str:
    body = (msg.content or "").strip()
    if not body:
        return ""
    speaker = "User" if msg.role == "user" else "Assistant"
    return f"{speaker}:\n{body}"


def pack_turn_blocks_utf8(
    turns: Sequence[UberAgentMessage],
    remaining_budget: int,
    *,
    format_block: Callable[[UberAgentMessage], str] = _default_format_turn_block,
    sep: str = "\n\n",
) -> list[str]:
    """Pack the newest formatted turn blocks into ``remaining_budget`` UTF-8 bytes."""
    packed_reversed: list[str] = []
    sep_bytes = len(sep.encode("utf-8"))

    for msg in reversed(turns):
        block = format_block(msg)
        if not block:
            continue
        extra_sep = sep_bytes if packed_reversed else 0
        block_bytes = len(block.encode("utf-8"))
        if block_bytes + extra_sep <= remaining_budget:
            packed_reversed.append(block)
            remaining_budget -= block_bytes + extra_sep
        elif not packed_reversed:
            speaker = "User" if msg.role == "user" else "Assistant"
            prefix = f"{speaker}:\n"
            prefix_bytes = len(prefix.encode("utf-8"))
            if remaining_budget > prefix_bytes + 16:
                body = block[len(prefix) :] if block.startswith(prefix) else block
                clipped = _truncate_utf8(body, remaining_budget - prefix_bytes)
                packed_reversed.append(f"{prefix}{clipped}")
            break
        else:
            break

    return list(reversed(packed_reversed))
