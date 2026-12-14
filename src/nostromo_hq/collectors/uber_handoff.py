"""Bidirectional Uber Chat <-> Antigravity IDE delta handoff helpers."""

from __future__ import annotations

import re
from pathlib import Path

from nostromo_hq.collectors.ide_mirror import (
    HANDOFF_MAX_TURNS,
    HANDOFF_MAX_UTF8_BYTES,
    _collapse_inline,
    _truncate_utf8,
    validate_conversation_id,
)
from nostromo_hq.collectors.uber_agent_io import _UPLOAD_FILENAME_RE, _now_iso
from nostromo_hq.models import (
    IdeLiveSessionPayload,
    UberAgentMessage,
    UberAgentState,
    UberToIdeHandoffPayload,
)

_TICKET_KEY_RE = re.compile(r"\bTKT-\d{4}\b")


def filter_ide_delta_payload(
    payload: IdeLiveSessionPayload,
    *,
    last_conv_id: str | None,
    last_msg_id: str | None,
) -> tuple[IdeLiveSessionPayload, bool]:
    """Slice an IDE payload to only turns newer than the last handoff watermark when applicable."""
    if (
        not payload.conversation_id
        or not last_conv_id
        or not last_msg_id
        or payload.conversation_id != last_conv_id
        or not payload.messages
    ):
        return payload, False

    for idx, msg in enumerate(payload.messages):
        if msg.id == last_msg_id:
            newer = payload.messages[idx + 1 :]
            if newer:
                return payload.model_copy(update={"messages": newer}), True
            return payload, False

    return payload, False


def _extract_touched_tickets(messages: list[UberAgentMessage]) -> list[str]:
    """Return deduplicated TKT-XXXX references in order of appearance."""
    seen: set[str] = set()
    ordered: list[str] = []
    for msg in messages:
        for match in _TICKET_KEY_RE.findall(msg.content or ""):
            if match not in seen:
                seen.add(match)
                ordered.append(match)
    return ordered


def _resolve_safe_attachment_paths(
    messages: list[UberAgentMessage],
    uploads_dir: Path,
) -> list[str]:
    """Return resolved non-symlinked upload paths for screenshots referenced in messages."""
    if not uploads_dir.is_dir():
        return []
    try:
        resolved_base = uploads_dir.resolve(strict=True)
    except OSError:
        return []

    seen: set[str] = set()
    paths: list[str] = []
    for msg in messages:
        for att in msg.attachments:
            fname = att.filename
            if not isinstance(fname, str) or not _UPLOAD_FILENAME_RE.fullmatch(fname):
                continue
            candidate = uploads_dir / fname
            if candidate.is_symlink():
                continue
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            if resolved.parent != resolved_base or not resolved.is_file():
                continue
            resolved_str = str(resolved)
            if resolved_str not in seen:
                seen.add(resolved_str)
                paths.append(resolved_str)
    return paths


def _format_uber_message_block(msg: UberAgentMessage) -> str:
    speaker = "User" if msg.role == "user" else "Assistant"
    body = (msg.content or "").strip()
    if msg.attachments:
        att_names = [att.original_name or att.filename for att in msg.attachments]
        att_line = f"[Attachments: {', '.join(att_names)}]"
        body = f"{body}\n{att_line}" if body else att_line
    return f"{speaker}:\n{body}" if body else ""


def _select_handoff_turns(
    visible_turns: list[UberAgentMessage],
    *,
    full: bool,
    last_synced_id: str | None,
) -> tuple[list[UberAgentMessage], str | None, bool]:
    """Slice visible turns to either the unsynced delta or the full conversation."""
    if not full and last_synced_id:
        for idx, msg in enumerate(visible_turns):
            if msg.id == last_synced_id:
                return visible_turns[idx + 1 :], last_synced_id, True
    return visible_turns, None, False


def _collect_handoff_context_sections(
    state: UberAgentState,
    bounded_turns: list[UberAgentMessage],
    *,
    uploads_dir: Path,
    is_delta: bool,
) -> tuple[str, list[str], list[str]]:
    """Build the Markdown handoff header, touched ticket IDs, and safe attachment paths."""
    touched_tickets = _extract_touched_tickets(bounded_turns)
    attachment_paths = _resolve_safe_attachment_paths(bounded_turns, uploads_dir)
    conv_label = state.conversation_id or "none"
    plural = "" if len(bounded_turns) == 1 else "s"
    scope_label = (
        f"delta ({len(bounded_turns)} new turn{plural})"
        if is_delta
        else f"recent ({len(bounded_turns)} turn{plural})"
    )
    header_lines = [
        "[Synced from nostromo-hq Uber Chat]",
        f"Uber conversation: `{conv_label}` | Scope: {scope_label}",
    ]
    if touched_tickets:
        header_lines.append(f"Tickets mentioned: {', '.join(touched_tickets)}")
    if attachment_paths:
        header_lines.append("Attached screenshots (inspect with read_file):")
        header_lines.extend(f"- {path}" for path in attachment_paths)
    header_lines.extend(["", "Continue seamlessly from the Uber Chat turns below:"])
    return "\n".join(header_lines) + "\n\n", touched_tickets, attachment_paths


def _pack_handoff_turns(
    bounded_turns: list[UberAgentMessage],
    remaining_budget: int,
) -> list[str]:
    """Pack the newest message blocks into ``remaining_budget`` UTF-8 bytes."""
    packed_reversed: list[str] = []
    sep_bytes = len(b"\n\n")

    for msg in reversed(bounded_turns):
        block = _format_uber_message_block(msg)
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
                clipped = _truncate_utf8(block[len(prefix) :], remaining_budget - prefix_bytes)
                packed_reversed.append(f"{prefix}{clipped}")
            break
        else:
            break
    return list(reversed(packed_reversed))


def build_uber_to_ide_handoff(
    state: UberAgentState,
    *,
    uploads_dir: Path,
    full: bool = False,
    max_turns: int = HANDOFF_MAX_TURNS,
    max_bytes: int = HANDOFF_MAX_UTF8_BYTES,
) -> UberToIdeHandoffPayload:
    """Build a bounded Markdown handoff snapshot from Uber Chat for Antigravity IDE."""
    visible_turns = [
        msg
        for msg in state.messages
        if not msg.is_handoff
        and msg.origin != "ide"
        and ((msg.content or "").strip() or msg.attachments)
    ]
    total_visible = len(visible_turns)
    if total_visible == 0:
        return UberToIdeHandoffPayload(
            available=False,
            conversation_id=state.conversation_id,
            updated_at=state.updated_at,
            total_messages=0,
            new_messages_count=0,
            since_message_id=state.last_synced_to_ide_msg_id,
            last_message_id=None,
            is_delta=False,
            touched_tickets=[],
            attachment_paths=[],
            handoff_markdown="",
            summary="No Uber Chat messages available to sync yet.",
        )

    latest_msg_id = visible_turns[-1].id
    selected_turns, since_id, is_delta = _select_handoff_turns(
        visible_turns, full=full, last_synced_id=state.last_synced_to_ide_msg_id
    )
    if is_delta and not selected_turns:
        return UberToIdeHandoffPayload(
            available=True,
            conversation_id=state.conversation_id,
            updated_at=state.updated_at,
            total_messages=total_visible,
            new_messages_count=0,
            since_message_id=since_id,
            last_message_id=latest_msg_id,
            is_delta=True,
            touched_tickets=[],
            attachment_paths=[],
            handoff_markdown="",
            summary="Already up to date with Uber Chat (0 new turns since last IDE sync).",
        )

    bounded_turns = selected_turns[-max(1, max_turns) :]
    header, touched_tickets, attachment_paths = _collect_handoff_context_sections(
        state, bounded_turns, uploads_dir=uploads_dir, is_delta=is_delta
    )
    remaining_budget = max(0, max_bytes - len(header.encode("utf-8")))
    packed_turns = _pack_handoff_turns(bounded_turns, remaining_budget)
    handoff_markdown = _truncate_utf8(f"{header}{'\n\n'.join(packed_turns)}", max_bytes)

    latest_user = next(
        ((m.content or "").strip() for m in reversed(bounded_turns) if m.role == "user"),
        "",
    )
    summary_parts = [
        f"Ready to sync {len(packed_turns)} "
        f"{'new ' if is_delta else ''}Uber Chat turn{'' if len(packed_turns) == 1 else 's'} "
        f"into Antigravity IDE."
    ]
    if latest_user:
        summary_parts.append(f"Last user message: {_collapse_inline(latest_user, max_chars=120)}")

    return UberToIdeHandoffPayload(
        available=True,
        conversation_id=state.conversation_id,
        updated_at=state.updated_at,
        total_messages=total_visible,
        new_messages_count=len(selected_turns),
        since_message_id=since_id,
        last_message_id=latest_msg_id,
        is_delta=is_delta,
        touched_tickets=touched_tickets,
        attachment_paths=attachment_paths,
        handoff_markdown=handoff_markdown,
        summary=" ".join(summary_parts),
    )


def apply_ide_sync_ack(
    state: UberAgentState,
    *,
    last_message_id: str,
    ide_conversation_id: str | None = None,
) -> None:
    """Validate and record the newest Uber Chat message ID synced into Antigravity IDE."""
    clean_msg_id = validate_conversation_id(last_message_id)
    clean_ide_conv_id = (
        validate_conversation_id(ide_conversation_id)
        if ide_conversation_id is not None and ide_conversation_id != ""
        else None
    )
    now_iso = _now_iso()
    state.last_synced_to_ide_msg_id = clean_msg_id
    state.last_synced_to_ide_at = now_iso
    if clean_ide_conv_id is not None:
        state.last_synced_to_ide_conv_id = clean_ide_conv_id
    state.updated_at = now_iso
