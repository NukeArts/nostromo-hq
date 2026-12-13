"""Fast tail-seeking Antigravity IDE transcript mirror & handoff snapshot builder."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    IdeLiveMessage,
    IdeLiveSessionPayload,
    IdeLiveSessionSummary,
    UberAgentStep,
)

logger = logging.getLogger(__name__)

TAIL_READ_BYTES = 512 * 1024  # 512 KiB max seek from EOF
HEAD_SNIPPET_BYTES = 32 * 1024
QUICK_STATUS_TAIL_BYTES = 16 * 1024
LIVE_RUNNING_WINDOW_SECONDS = 90.0
DEFAULT_IDE_LIMIT = 40
MIN_IDE_LIMIT = 1
MAX_IDE_LIMIT = 100
MAX_AVAILABLE_SESSIONS = 5
MAX_STEPS_PER_MESSAGE = 32
MAX_STEP_LABEL_CHARS = 96
MAX_SNIPPET_CHARS = 72
HANDOFF_MAX_TURNS = 16
HANDOFF_MAX_UTF8_BYTES = 12 * 1024

_CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
_STRIP_XML_BLOCKS: tuple[re.Pattern[str], ...] = (
    re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.DOTALL),
    re.compile(r"<CONTEXT_SUMMARY>.*?</CONTEXT_SUMMARY>", re.DOTALL),
    re.compile(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", re.DOTALL),
    re.compile(r"<ADDITIONAL_METADATA>.*\Z", re.DOTALL),
    re.compile(r"<CONTEXT_SUMMARY>.*\Z", re.DOTALL),
    re.compile(r"<USER_SETTINGS_CHANGE>.*\Z", re.DOTALL),
)
_TERMINAL_EVENT_STATUSES = frozenset(
    {"DONE", "CANCELED", "CANCELLED", "ERROR", "FAILED", "STOPPED"}
)
_PATH_ARG_KEYS: tuple[str, ...] = (
    "Path",
    "path",
    "TargetFile",
    "file_path",
    "AbsolutePath",
    "DirectoryPath",
    "SearchPath",
)
_TEXT_ARG_KEYS: tuple[str, ...] = (
    "CommandLine",
    "command",
    "query",
    "Query",
    "Role",
    "Pattern",
)


class IdeMirrorError(Exception):
    """Structured error raised for invalid IDE conversation requests or missing sessions."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def validate_conversation_id(conversation_id: str) -> str:
    """Validate an IDE conversation identifier, rejecting traversal, slashes, and null bytes."""
    if not isinstance(conversation_id, str):
        raise IdeMirrorError(400, "Invalid conversation_id.")
    if (
        not conversation_id
        or conversation_id != conversation_id.strip()
        or ".." in conversation_id
        or "/" in conversation_id
        or "\\" in conversation_id
        or "\x00" in conversation_id
        or not _CONVERSATION_ID_RE.fullmatch(conversation_id)
    ):
        raise IdeMirrorError(400, "Invalid conversation_id.")
    return conversation_id


def _collapse_inline(text: str, *, max_chars: int) -> str:
    cleaned = " ".join(str(text).split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return f"{cleaned[: max(1, max_chars - 1)].rstrip()}…"


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _extract_user_request_text(raw: Any) -> str:
    """Extract clean user request text, stripping metadata and context summary blocks."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    matches = _USER_REQUEST_RE.findall(raw)
    text = "\n\n".join(part.strip() for part in matches if part.strip()) if matches else raw
    for pattern in _STRIP_XML_BLOCKS:
        text = pattern.sub("", text)
    return text.strip()


def _format_tool_call_step(
    tool_call: Any,
    *,
    status: str | None,
    timestamp: str | None,
) -> UberAgentStep | None:
    """Format a transcript tool_calls entry into a concise UberAgentStep."""
    if not isinstance(tool_call, dict):
        return None
    name = str(tool_call.get("name") or "").strip()
    if not name:
        return None
    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}

    detail = ""
    raw_summary = args.get("toolSummary")
    if isinstance(raw_summary, str) and raw_summary.strip():
        detail = _collapse_inline(raw_summary, max_chars=64)
    else:
        for key in _PATH_ARG_KEYS:
            raw_path = args.get(key)
            if isinstance(raw_path, str) and raw_path.strip():
                base = Path(raw_path.strip()).name or raw_path.strip()
                detail = _collapse_inline(base, max_chars=64)
                break
        if not detail:
            for key in _TEXT_ARG_KEYS:
                raw_val = args.get(key)
                if isinstance(raw_val, str) and raw_val.strip():
                    detail = _collapse_inline(raw_val, max_chars=48)
                    break

    label = f"{name}: {detail}" if detail else name
    label = _collapse_inline(label, max_chars=MAX_STEP_LABEL_CHARS)
    return UberAgentStep(label=label, tool=name, status=status, timestamp=timestamp)


def _safe_transcript_path(brain_dir: Path, conversation_id: str) -> Path:
    """Resolve a conversation's transcript.jsonl safely, rejecting symlinks and escapes."""
    cid = validate_conversation_id(conversation_id)
    if not brain_dir.is_dir():
        raise IdeMirrorError(404, "IDE conversation not found.")
    try:
        resolved_brain = brain_dir.resolve(strict=True)
    except OSError as exc:
        raise IdeMirrorError(404, "IDE conversation not found.") from exc

    session_dir = brain_dir / cid
    sys_dir = session_dir / ".system_generated"
    logs_dir = sys_dir / "logs"
    transcript = logs_dir / "transcript.jsonl"

    for component in (session_dir, sys_dir, logs_dir, transcript):
        if component.is_symlink():
            raise IdeMirrorError(400, "Symlinks are not permitted for IDE conversations.")

    if not transcript.is_file():
        raise IdeMirrorError(404, "IDE conversation not found.")

    try:
        resolved_transcript = transcript.resolve(strict=True)
    except OSError as exc:
        raise IdeMirrorError(404, "IDE conversation not found.") from exc

    if not resolved_transcript.is_relative_to(resolved_brain) or not resolved_transcript.is_file():
        raise IdeMirrorError(400, "Invalid conversation_id.")
    return resolved_transcript


def _scan_ide_sessions(brain_dir: Path) -> list[tuple[str, Path, os.stat_result]]:
    """Discover readable non-symlinked IDE transcripts sorted by most recently modified first."""
    if not brain_dir.is_dir():
        return []
    try:
        resolved_brain = brain_dir.resolve(strict=True)
    except OSError:
        return []

    found: list[tuple[str, Path, os.stat_result]] = []
    try:
        entries = list(os.scandir(brain_dir))
    except OSError as exc:
        logger.debug("Unable to scan IDE brain dir %s: %s", brain_dir, exc)
        return []

    for entry in entries:
        cid = entry.name
        if (
            not cid
            or ".." in cid
            or not _CONVERSATION_ID_RE.fullmatch(cid)
            or entry.is_symlink()
            or not entry.is_dir(follow_symlinks=False)
        ):
            continue
        session_dir = Path(entry.path)
        sys_dir = session_dir / ".system_generated"
        logs_dir = sys_dir / "logs"
        transcript = logs_dir / "transcript.jsonl"
        try:
            if (
                session_dir.is_symlink()
                or sys_dir.is_symlink()
                or logs_dir.is_symlink()
                or transcript.is_symlink()
                or not transcript.is_file()
            ):
                continue
            resolved = transcript.resolve(strict=True)
            if not resolved.is_relative_to(resolved_brain) or not resolved.is_file():
                continue
            stat_res = resolved.stat()
        except OSError:
            continue
        found.append((cid, resolved, stat_res))

    found.sort(key=lambda item: (item[2].st_mtime_ns, item[0]), reverse=True)
    return found


def _read_tail_events(path: Path, *, max_bytes: int = TAIL_READ_BYTES) -> list[dict[str, Any]]:
    """Seek at most max_bytes from EOF and parse complete JSONL event objects safely."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            file_size = fh.tell()
            if file_size <= 0:
                return []
            truncated = file_size > max_bytes
            if truncated:
                fh.seek(file_size - max_bytes)
                raw = fh.read(max_bytes)
                first_nl = raw.find(b"\n")
                if first_nl == -1:
                    return []
                raw = raw[first_nl + 1 :]
            else:
                fh.seek(0)
                raw = fh.read()
    except OSError as exc:
        logger.debug("Failed reading IDE transcript tail %s: %s", path, exc)
        return []

    events: list[dict[str, Any]] = []
    for chunk in raw.split(b"\n"):
        if not chunk:
            continue
        text = chunk.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def _extract_head_snippet(path: Path) -> str:
    """Fast bounded read from the start of a transcript to derive its conversation title."""
    try:
        with path.open("rb") as fh:
            raw = fh.read(HEAD_SNIPPET_BYTES)
    except OSError:
        return ""

    for chunk in raw.split(b"\n"):
        if not chunk:
            continue
        text = chunk.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        if parsed.get("type") == "USER_INPUT" and parsed.get("source") == "USER_EXPLICIT":
            extracted = _extract_user_request_text(parsed.get("content"))
            if extracted:
                first_line = extracted.splitlines()[0].strip()
                return _collapse_inline(first_line, max_chars=MAX_SNIPPET_CHARS)
    return ""


def _parse_transcript_events(
    events: list[dict[str, Any]],
) -> tuple[list[IdeLiveMessage], str | None]:
    """Convert raw transcript events into clean IdeLiveMessage turns (never exposing thinking)."""
    messages: list[IdeLiveMessage] = []
    pending_steps: list[UberAgentStep] = []
    pending_step_ts: str | None = None
    last_step_label: str | None = None

    for idx, event in enumerate(events):
        ev_type = str(event.get("type") or "").strip().upper()
        ev_source = str(event.get("source") or "").strip().upper()
        ev_status_raw = event.get("status")
        ev_status = str(ev_status_raw).strip().lower() if isinstance(ev_status_raw, str) else None
        created_at = (
            event.get("created_at").strip()
            if isinstance(event.get("created_at"), str) and event.get("created_at").strip()
            else None
        )
        step_index = event.get("step_index")
        msg_id = f"step-{step_index}" if isinstance(step_index, int) else f"ev-{idx}"

        if ev_type == "USER_INPUT":
            if ev_source != "USER_EXPLICIT":
                continue
            if pending_steps:
                messages.append(
                    IdeLiveMessage(
                        id=f"steps-before-{msg_id}",
                        role="assistant",
                        content="",
                        timestamp=pending_step_ts,
                        steps=list(pending_steps),
                    )
                )
                pending_steps = []
                pending_step_ts = None
            user_text = _extract_user_request_text(event.get("content"))
            if user_text:
                messages.append(
                    IdeLiveMessage(
                        id=msg_id,
                        role="user",
                        content=user_text,
                        timestamp=created_at,
                        steps=[],
                    )
                )
            continue

        if ev_type == "PLANNER_RESPONSE":
            raw_tool_calls = event.get("tool_calls")
            current_steps: list[UberAgentStep] = []
            if isinstance(raw_tool_calls, list):
                for tc in raw_tool_calls:
                    step = _format_tool_call_step(tc, status=ev_status, timestamp=created_at)
                    if step is not None:
                        current_steps.append(step)
                        last_step_label = step.label

            raw_content = event.get("content")
            visible_content = raw_content.strip() if isinstance(raw_content, str) else ""

            if visible_content:
                combined_steps = (pending_steps + current_steps)[:MAX_STEPS_PER_MESSAGE]
                pending_steps = []
                pending_step_ts = None
                messages.append(
                    IdeLiveMessage(
                        id=msg_id,
                        role="assistant",
                        content=visible_content,
                        timestamp=created_at,
                        steps=combined_steps,
                    )
                )
            elif current_steps:
                for step in current_steps:
                    if len(pending_steps) < MAX_STEPS_PER_MESSAGE:
                        pending_steps.append(step)
                if created_at:
                    pending_step_ts = created_at

    if pending_steps:
        messages.append(
            IdeLiveMessage(
                id="steps-tail",
                role="assistant",
                content="",
                timestamp=pending_step_ts,
                steps=list(pending_steps),
            )
        )

    return messages, last_step_label


def _determine_live_status(
    events: list[dict[str, Any]],
    *,
    mtime_utc: datetime,
    now_utc: datetime,
    last_step_label: str | None = None,
) -> tuple[Literal["running", "idle"], str | None, str]:
    """Determine whether an IDE session is actively running, plus ticker and updated_at."""
    updated_dt = mtime_utc
    if not events:
        return ("idle", None, _format_utc_iso(updated_dt))

    last = events[-1]
    event_dt = _parse_iso_utc(last.get("created_at"))
    if event_dt is not None:
        updated_dt = event_dt
    updated_iso = (
        last.get("created_at").strip()
        if isinstance(last.get("created_at"), str) and last.get("created_at").strip()
        else _format_utc_iso(updated_dt)
    )

    age_seconds = (now_utc - updated_dt).total_seconds()
    if age_seconds > LIVE_RUNNING_WINDOW_SECONDS:
        return ("idle", None, updated_iso)

    ev_type = str(last.get("type") or "").strip().upper()
    ev_status = str(last.get("status") or "").strip().upper()
    raw_content = last.get("content")
    visible_content = raw_content.strip() if isinstance(raw_content, str) else ""
    tool_calls = last.get("tool_calls") if isinstance(last.get("tool_calls"), list) else []

    if ev_type == "USER_INPUT":
        return ("running", "Thinking…", updated_iso)

    if (
        ev_type in {"GENERIC", "PLANNER_RESPONSE"}
        and ev_status
        and ev_status not in _TERMINAL_EVENT_STATUSES
    ):
        ticker = last_step_label
        if ev_type == "PLANNER_RESPONSE" and tool_calls:
            step = _format_tool_call_step(
                tool_calls[-1], status=ev_status.lower(), timestamp=updated_iso
            )
            if step is not None:
                ticker = step.label
        if not ticker:
            ticker = "Running tool…" if ev_type == "GENERIC" else "Responding…"
        return ("running", ticker, updated_iso)

    if (
        ev_type == "PLANNER_RESPONSE"
        and ev_status not in {"CANCELED", "CANCELLED", "ERROR", "FAILED", "STOPPED"}
        and len(tool_calls) > 0
        and not visible_content
    ):
        step = _format_tool_call_step(
            tool_calls[-1],
            status=ev_status.lower() if ev_status else None,
            timestamp=updated_iso,
        )
        ticker = step.label if step is not None else (last_step_label or "Running tool…")
        return ("running", ticker, updated_iso)

    return ("idle", None, updated_iso)


def _derive_session_snippet(
    path: Path,
    messages: list[IdeLiveMessage] | None,
    conversation_id: str,
) -> str:
    snippet = _extract_head_snippet(path)
    if snippet:
        return snippet
    if messages:
        for msg in messages:
            if msg.role == "user" and msg.content.strip():
                first_line = msg.content.strip().splitlines()[0].strip()
                return _collapse_inline(first_line, max_chars=MAX_SNIPPET_CHARS)
    return f"Session {conversation_id[:8]}"


def collect_ide_live_session(
    settings: DashboardSettings,
    *,
    conversation_id: str | None = None,
    limit: int = DEFAULT_IDE_LIMIT,
    brain_dir: Path | None = None,
    now: datetime | None = None,
) -> IdeLiveSessionPayload:
    """Read the active or requested Antigravity IDE session via fast 512 KiB tail seek."""
    resolved_brain_dir = brain_dir if brain_dir is not None else settings.ide_brain_dir
    bounded_limit = max(MIN_IDE_LIMIT, min(MAX_IDE_LIMIT, int(limit)))
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)

    selected_id: str | None = None
    selected_path: Path | None = None
    selected_stat: os.stat_result | None = None

    if conversation_id is not None:
        selected_id = validate_conversation_id(conversation_id)
        selected_path = _safe_transcript_path(resolved_brain_dir, selected_id)
        try:
            selected_stat = selected_path.stat()
        except OSError as exc:
            raise IdeMirrorError(404, "IDE conversation not found.") from exc

    scanned = _scan_ide_sessions(resolved_brain_dir)
    if selected_path is None:
        if not scanned:
            return IdeLiveSessionPayload(
                available=False,
                status="unavailable",
                conversation_id=None,
                session_title="",
                updated_at=None,
                activity_ticker=None,
                messages=[],
                available_sessions=[],
                error=None,
            )
        selected_id, selected_path, selected_stat = scanned[0]

    assert selected_id is not None and selected_path is not None and selected_stat is not None

    events = _read_tail_events(selected_path, max_bytes=TAIL_READ_BYTES)
    parsed_messages, last_step_label = _parse_transcript_events(events)
    mtime_utc = datetime.fromtimestamp(selected_stat.st_mtime, tz=UTC)
    live_status, activity_ticker, updated_iso = _determine_live_status(
        events,
        mtime_utc=mtime_utc,
        now_utc=now_utc,
        last_step_label=last_step_label,
    )
    selected_title = _derive_session_snippet(selected_path, parsed_messages, selected_id)

    top_sessions: list[IdeLiveSessionSummary] = []
    seen_ids: set[str] = set()
    for cid, path, st in scanned[:MAX_AVAILABLE_SESSIONS]:
        seen_ids.add(cid)
        if cid == selected_id:
            top_sessions.append(
                IdeLiveSessionSummary(
                    conversation_id=cid,
                    snippet=selected_title,
                    updated_at=updated_iso,
                    size_bytes=st.st_size,
                    status=live_status,
                )
            )
            continue
        other_events = _read_tail_events(path, max_bytes=QUICK_STATUS_TAIL_BYTES)
        other_mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC)
        other_status, _other_ticker, other_updated = _determine_live_status(
            other_events,
            mtime_utc=other_mtime,
            now_utc=now_utc,
        )
        other_msgs, _ = _parse_transcript_events(other_events)
        other_snippet = _derive_session_snippet(path, other_msgs, cid)
        top_sessions.append(
            IdeLiveSessionSummary(
                conversation_id=cid,
                snippet=other_snippet,
                updated_at=other_updated,
                size_bytes=st.st_size,
                status=other_status,
            )
        )

    if selected_id not in seen_ids:
        top_sessions.insert(
            0,
            IdeLiveSessionSummary(
                conversation_id=selected_id,
                snippet=selected_title,
                updated_at=updated_iso,
                size_bytes=selected_stat.st_size,
                status=live_status,
            ),
        )
        top_sessions = top_sessions[:MAX_AVAILABLE_SESSIONS]

    from nostromo_hq.collectors.ide_bridge import (
        get_ide_bridge_status,
        load_ide_bridge_history,
        merge_ide_and_bridge_messages,
    )

    bridge_armed, bridge_armed_at, _sock_path = get_ide_bridge_status(
        settings,
        selected_id,
        now=now_utc,
    )
    merged_messages = merge_ide_and_bridge_messages(
        parsed_messages,
        load_ide_bridge_history(settings, selected_id),
    )

    return IdeLiveSessionPayload(
        available=True,
        status=live_status,
        conversation_id=selected_id,
        session_title=selected_title,
        updated_at=updated_iso,
        activity_ticker=activity_ticker,
        bridge_armed=bridge_armed,
        bridge_armed_at=bridge_armed_at,
        messages=merged_messages[-bounded_limit:],
        available_sessions=top_sessions,
        error=None,
    )


def _truncate_utf8(text: str, max_bytes: int, suffix: str = "… [truncated]") -> str:
    """Truncate a UTF-8 string cleanly on a character boundary to <= max_bytes."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix_bytes = suffix.encode("utf-8")
    if max_bytes <= len(suffix_bytes):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(suffix_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return f"{prefix}{suffix}"


def build_ide_handoff_snapshot(
    payload: IdeLiveSessionPayload,
    *,
    max_turns: int = HANDOFF_MAX_TURNS,
    max_bytes: int = HANDOFF_MAX_UTF8_BYTES,
) -> tuple[str, str]:
    """Build (handoff_context <= 12 KiB UTF-8, visible summary_markdown) from an IDE session."""
    conv_id = payload.conversation_id or "unknown"
    short_id = conv_id[:8]
    title = _collapse_inline(payload.session_title or f"Session {short_id}", max_chars=96)

    visible_turns = [msg for msg in payload.messages if msg.content.strip()]
    recent_turns = visible_turns[-max(1, max_turns) :]

    header = (
        "[Imported Antigravity IDE conversation context]\n"
        f"Session: {conv_id} ({title})\n"
        "Continue seamlessly from the recent conversation below:\n\n"
    )
    header_bytes = len(header.encode("utf-8"))
    remaining_budget = max(0, max_bytes - header_bytes)

    packed_reversed: list[str] = []
    separator = "\n\n"
    sep_bytes = len(separator.encode("utf-8"))

    for msg in reversed(recent_turns):
        speaker = "User" if msg.role == "user" else "Assistant"
        block = f"{speaker}:\n{msg.content.strip()}"
        extra_sep = sep_bytes if packed_reversed else 0
        block_bytes = len(block.encode("utf-8"))

        if block_bytes + extra_sep <= remaining_budget:
            packed_reversed.append(block)
            remaining_budget -= block_bytes + extra_sep
        elif not packed_reversed:
            # Always preserve at least the latest turn, cleanly truncated to byte budget.
            prefix = f"{speaker}:\n"
            prefix_bytes = len(prefix.encode("utf-8"))
            if remaining_budget > prefix_bytes + 16:
                clipped = _truncate_utf8(msg.content.strip(), remaining_budget - prefix_bytes)
                packed_reversed.append(f"{prefix}{clipped}")
                remaining_budget = 0
            break
        else:
            break

    packed_turns = list(reversed(packed_reversed))
    if packed_turns:
        body = separator.join(packed_turns)
    else:
        # Fallback if a session only had tool steps and no visible text yet
        recent_steps = [step.label for msg in payload.messages[-3:] for step in msg.steps][-8:]
        body = (
            "Recent IDE tool activity:\n" + "\n".join(f"- {label}" for label in recent_steps)
            if recent_steps
            else "(No visible text turns captured yet.)"
        )

    handoff_context = _truncate_utf8(f"{header}{body}", max_bytes)

    included_count = len(packed_turns)
    latest_user = next(
        (m.content.strip() for m in reversed(recent_turns) if m.role == "user"),
        "",
    )
    latest_assistant = next(
        (m.content.strip() for m in reversed(recent_turns) if m.role == "assistant"),
        "",
    )

    summary_lines = [
        f"Imported IDE session `{short_id}` — {included_count} recent "
        f"turn{'' if included_count == 1 else 's'} ready for your next message.",
        "",
        f"- **Session:** {title}",
    ]
    if latest_user:
        summary_lines.append(
            f"- **Last user prompt:** {_collapse_inline(latest_user, max_chars=140)}"
        )
    if latest_assistant:
        summary_lines.append(
            f"- **Last IDE reply:** {_collapse_inline(latest_assistant, max_chars=160)}"
        )

    return handoff_context, "\n".join(summary_lines)
