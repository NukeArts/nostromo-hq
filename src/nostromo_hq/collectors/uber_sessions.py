"""Multi-session persistence for HQ Uber Chat (`uber-agent-sessions/`)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import stat
import uuid
from pathlib import Path

from nostromo_hq.collectors.uber_agent_io import (
    MAX_STATE_FILE_BYTES,
    UberAgentError,
    _now_iso,
    _sanitize_inline_text,
)
from nostromo_hq.models import (
    UberAgentMessage,
    UberAgentState,
    UberSessionSummary,
)

logger = logging.getLogger(__name__)

SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_VIEW_CONTEXT_RE = re.compile(r"\s*\[Current nostromo-hq view:[^\]]*\]\s*")
DEFAULT_SESSION_TITLE = "New chat"
MAX_TITLE_CHARS = 64
MAX_PREVIEW_CHARS = 120
MAX_LISTED_SESSIONS = 200


def validate_session_id(session_id: str) -> str:
    """Validate a strict Uber Chat session identifier, rejecting traversal and symlinks."""
    if not isinstance(session_id, str):
        raise UberAgentError(400, "Invalid session_id.")
    if (
        not session_id
        or session_id != session_id.strip()
        or ".." in session_id
        or "/" in session_id
        or "\\" in session_id
        or "\x00" in session_id
        or not SESSION_ID_RE.fullmatch(session_id)
    ):
        raise UberAgentError(400, "Invalid session_id.")
    return session_id


def generate_session_id() -> str:
    """Generate a new URL-safe Uber Chat session identifier."""
    return f"sess-{uuid.uuid4().hex[:12]}"


def ensure_session_id(state: UberAgentState) -> str:
    """Ensure ``state.active_session_id`` holds a valid session ID and return it."""
    if state.active_session_id and SESSION_ID_RE.fullmatch(state.active_session_id):
        return state.active_session_id
    sid = generate_session_id()
    state.active_session_id = sid
    return sid


def _strip_view_context(text: str) -> str:
    """Remove appended ``[Current nostromo-hq view: ...]`` tags from message text."""
    return _VIEW_CONTEXT_RE.sub(" ", text).strip()


def derive_session_title(
    messages: list[UberAgentMessage],
    *,
    fallback: str = DEFAULT_SESSION_TITLE,
) -> str:
    """Derive a concise title from the first non-empty user message (preferring non-IDE turns)."""
    for msg in messages:
        if msg.role == "user" and not msg.is_handoff and msg.origin != "ide":
            cleaned = _sanitize_inline_text(
                _strip_view_context(msg.content or ""),
                max_len=MAX_TITLE_CHARS,
            )
            if cleaned:
                return cleaned
    for msg in messages:
        if msg.role == "user" and not msg.is_handoff:
            cleaned = _sanitize_inline_text(
                _strip_view_context(msg.content or ""),
                max_len=MAX_TITLE_CHARS,
            )
            if cleaned:
                return cleaned
    for msg in messages:
        if not msg.is_handoff:
            cleaned = _sanitize_inline_text(
                _strip_view_context(msg.content or ""),
                max_len=MAX_TITLE_CHARS,
            )
            if cleaned:
                return cleaned
    return fallback


def derive_session_preview(messages: list[UberAgentMessage]) -> str:
    """Derive a 1-line preview from the most recent non-empty message."""
    for msg in reversed(messages):
        cleaned = _sanitize_inline_text(
            _strip_view_context(msg.content or ""),
            max_len=MAX_PREVIEW_CHARS,
        )
        if cleaned:
            return cleaned
    return ""


def is_non_empty_session(state: UberAgentState) -> bool:
    """Return True if the session has persisted messages, partial output, or a CLI conversation."""
    return bool(state.messages or state.conversation_id or (state.partial_reply or "").strip())


def _ensure_safe_sessions_dir(sessions_dir: Path, *, create: bool) -> Path:
    """Verify ``sessions_dir`` is not a symlink; optionally create it with 0700 perms."""
    if sessions_dir.is_symlink():
        raise UberAgentError(500, "Session storage directory is a symbolic link.")
    if create:
        sessions_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with contextlib.suppress(OSError):
            os.chmod(sessions_dir, 0o700)
    if not sessions_dir.exists():
        return sessions_dir
    if not sessions_dir.is_dir():
        raise UberAgentError(500, "Session storage path is not a directory.")
    return sessions_dir.resolve(strict=True)


def _atomic_write_json_0600(path: Path, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` with strict 0600 permissions, rejecting symlinks."""
    if path.parent.is_symlink():
        raise UberAgentError(500, "Session storage directory is a symbolic link.")
    if path.is_symlink():
        raise UberAgentError(400, "Symlinks are not permitted in session storage.")

    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except Exception:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise
        with contextlib.suppress(OSError):
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def _safe_session_path(
    sessions_dir: Path,
    session_id: str,
    *,
    must_exist: bool = False,
) -> Path:
    """Resolve ``<sessions_dir>/<session_id>.json`` safely, rejecting symlinks and escapes."""
    sid = validate_session_id(session_id)
    if sessions_dir.is_symlink():
        raise UberAgentError(500, "Session storage directory is a symbolic link.")
    if not sessions_dir.exists():
        if must_exist:
            raise UberAgentError(404, "Saved chat session not found.")
        return sessions_dir / f"{sid}.json"
    if not sessions_dir.is_dir():
        raise UberAgentError(500, "Session storage path is not a directory.")

    resolved_dir = sessions_dir.resolve(strict=True)
    candidate = sessions_dir / f"{sid}.json"
    if candidate.is_symlink():
        raise UberAgentError(400, "Symlinks are not permitted in session storage.")

    if must_exist:
        try:
            st = candidate.lstat()
        except FileNotFoundError as exc:
            raise UberAgentError(404, "Saved chat session not found.") from exc
        except OSError as exc:
            raise UberAgentError(404, "Saved chat session not found.") from exc
        if not stat.S_ISREG(st.st_mode):
            raise UberAgentError(400, "Saved session path is not a regular file.")
        resolved = candidate.resolve(strict=True)
        if resolved.parent != resolved_dir:
            raise UberAgentError(400, "Invalid session_id.")
        return resolved

    if candidate.exists():
        resolved = candidate.resolve(strict=True)
        if resolved.parent != resolved_dir:
            raise UberAgentError(400, "Invalid session_id.")
        return resolved
    return resolved_dir / f"{sid}.json"


def save_session_snapshot(sessions_dir: Path, state: UberAgentState) -> str | None:
    """Persist ``state`` into ``sessions_dir`` if non-empty; return session_id or None."""
    if not is_non_empty_session(state):
        return None
    sid = ensure_session_id(state)
    if state.messages:
        state.title = derive_session_title(state.messages)
    elif not state.title:
        state.title = DEFAULT_SESSION_TITLE
    if not state.updated_at:
        state.updated_at = _now_iso()

    resolved_dir = _ensure_safe_sessions_dir(sessions_dir, create=True)
    target = _safe_session_path(resolved_dir, sid, must_exist=False)
    serialized = json.dumps(
        state.model_dump(mode="json"),
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
    if len(serialized) > MAX_STATE_FILE_BYTES:
        raise UberAgentError(413, "Session state exceeds maximum persisted size.")
    _atomic_write_json_0600(target, serialized)
    return sid


def _read_session_file(path: Path, session_id: str) -> UberAgentState:
    """Read and validate a single saved session JSON file with size/corrupt guards."""
    try:
        st = path.lstat()
    except FileNotFoundError as exc:
        raise UberAgentError(404, "Saved chat session not found.") from exc
    except OSError as exc:
        raise UberAgentError(404, "Saved chat session not found.") from exc

    if not stat.S_ISREG(st.st_mode):
        raise UberAgentError(400, "Saved session path is not a regular file.")
    if st.st_size > MAX_STATE_FILE_BYTES:
        raise UberAgentError(422, "Saved session file exceeds maximum allowed size.")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        loaded = UberAgentState.model_validate(raw)
    except Exception as exc:
        raise UberAgentError(422, "Saved session file is corrupt or unreadable.") from exc

    loaded.active_session_id = session_id
    if not loaded.title:
        loaded.title = derive_session_title(loaded.messages)
    if loaded.status == "running":
        loaded.status = "idle"
        loaded.activity_ticker = None
        loaded.started_at = None
        loaded.partial_reply = ""
        loaded.active_steps = []
    return loaded


def load_session_state(sessions_dir: Path, session_id: str) -> UberAgentState:
    """Load a saved Uber Chat session by ID, validating path safety and schema."""
    path = _safe_session_path(sessions_dir, session_id, must_exist=True)
    return _read_session_file(path, validate_session_id(session_id))


def delete_session_file(sessions_dir: Path, session_id: str) -> bool:
    """Delete a saved session JSON file; return True if removed, False if absent."""
    sid = validate_session_id(session_id)
    if sessions_dir.is_symlink():
        raise UberAgentError(500, "Session storage directory is a symbolic link.")
    if not sessions_dir.exists():
        return False
    if not sessions_dir.is_dir():
        raise UberAgentError(500, "Session storage path is not a directory.")

    candidate = sessions_dir / f"{sid}.json"
    if candidate.is_symlink():
        raise UberAgentError(400, "Symlinks are not permitted in session storage.")
    if not candidate.exists():
        return False
    resolved_dir = sessions_dir.resolve(strict=True)
    resolved = candidate.resolve(strict=True)
    if resolved.parent != resolved_dir:
        raise UberAgentError(400, "Invalid session_id.")
    try:
        resolved.unlink()
    except FileNotFoundError:
        return False
    return True


def _build_session_summary(
    session_id: str,
    session_state: UberAgentState,
    *,
    is_active: bool,
) -> UberSessionSummary:
    """Build a compact UI summary row from an ``UberAgentState``."""
    title = (
        _sanitize_inline_text(session_state.title, max_len=MAX_TITLE_CHARS)
        if session_state.title
        else ""
    ) or derive_session_title(session_state.messages)
    preview = derive_session_preview(session_state.messages)
    if not preview and (session_state.partial_reply or "").strip():
        preview = _sanitize_inline_text(session_state.partial_reply, max_len=MAX_PREVIEW_CHARS)
    return UberSessionSummary(
        session_id=session_id,
        conversation_id=session_state.conversation_id,
        title=title,
        preview=preview,
        message_count=len(session_state.messages),
        updated_at=session_state.updated_at,
        is_active=is_active,
        status=session_state.status if is_active else "idle",
    )


def load_chat_file_state(chat_file: Path) -> tuple[UberAgentState, bool]:
    """Load persisted active chat state from ``chat_file``; return ``(state, needs_persist)``."""
    if not chat_file.is_file():
        return (UberAgentState(active_session_id=generate_session_id()), False)
    try:
        size = chat_file.stat().st_size
        if size > MAX_STATE_FILE_BYTES:
            logger.warning(
                "Uber Agent chat state %s exceeds %d bytes; starting fresh.",
                chat_file,
                MAX_STATE_FILE_BYTES,
            )
            return (UberAgentState(active_session_id=generate_session_id()), False)
        raw = json.loads(chat_file.read_text(encoding="utf-8"))
        loaded = UberAgentState.model_validate(raw)
    except Exception as exc:
        logger.warning("Failed to load Uber Agent state from %s: %s", chat_file, exc)
        return (UberAgentState(active_session_id=generate_session_id()), False)

    ensure_session_id(loaded)
    if loaded.messages and not loaded.title:
        loaded.title = derive_session_title(loaded.messages)

    if loaded.status != "running":
        return (loaded, False)

    if loaded.partial_reply.strip() or loaded.active_steps:
        loaded.messages.append(
            UberAgentMessage(
                id=uuid.uuid4().hex,
                role="assistant",
                content=loaded.partial_reply,
                timestamp=_now_iso(),
                steps=list(loaded.active_steps),
                interrupted=True,
            )
        )
    loaded.status = "idle"
    loaded.activity_ticker = None
    loaded.started_at = None
    loaded.partial_reply = ""
    loaded.active_steps = []
    loaded.updated_at = _now_iso()
    return (loaded, True)


def resolve_sessions_dir(
    chat_file: Path,
    configured_sessions_dir: Path | None,
    *,
    default_chat_file: Path,
    default_sessions_dir: Path,
) -> Path:
    """Resolve the session storage directory, isolating test chat files automatically."""
    if configured_sessions_dir is not None:
        return configured_sessions_dir
    if chat_file == default_chat_file:
        return default_sessions_dir
    return chat_file.parent / "uber-agent-sessions"


def build_switched_session_state(
    sessions_dir: Path,
    current_state: UberAgentState,
    target_session_id: str,
) -> UberAgentState:
    """Load ``target_session_id``, archive ``current_state`` if non-empty, and return target."""
    sid = validate_session_id(target_session_id)
    if current_state.active_session_id == sid:
        return current_state
    target = load_session_state(sessions_dir, sid)
    if is_non_empty_session(current_state):
        save_session_snapshot(sessions_dir, current_state)
    target.ide_auto_sync = current_state.ide_auto_sync
    target.ide_pinned_conversation_id = current_state.ide_pinned_conversation_id
    return target


def delete_active_session_and_fallback(
    sessions_dir: Path,
    current_state: UberAgentState,
    session_id: str,
) -> tuple[UberAgentState, bool]:
    """Delete active ``session_id`` and return ``(next_state, is_fresh_empty)``."""
    existed = delete_session_file(sessions_dir, session_id)
    if not existed and not is_non_empty_session(current_state):
        raise UberAgentError(404, "Saved chat session not found.")
    remaining = list_saved_sessions(sessions_dir, UberAgentState(active_session_id=None))
    for summary in remaining:
        if summary.session_id == session_id:
            continue
        try:
            fallback = load_session_state(sessions_dir, summary.session_id)
        except UberAgentError:
            continue
        fallback.ide_auto_sync = current_state.ide_auto_sync
        fallback.ide_pinned_conversation_id = current_state.ide_pinned_conversation_id
        return (fallback, False)
    fresh = UberAgentState(
        active_session_id=generate_session_id(),
        ide_auto_sync=current_state.ide_auto_sync,
        ide_pinned_conversation_id=current_state.ide_pinned_conversation_id,
        updated_at=_now_iso(),
    )
    return (fresh, True)


def list_saved_sessions(
    sessions_dir: Path,
    active_state: UberAgentState,
) -> list[UberSessionSummary]:
    """List saved Uber Chat sessions sorted by ``updated_at`` descending.

    Safely skips symlinks, invalid filenames, oversized files, and corrupt JSON.
    """
    active_sid = active_state.active_session_id
    by_id: dict[str, tuple[UberSessionSummary, int]] = {}

    if sessions_dir.is_dir() and not sessions_dir.is_symlink():
        try:
            resolved_dir = sessions_dir.resolve(strict=True)
            entries = list(os.scandir(sessions_dir))
        except OSError as exc:
            logger.warning("Failed to scan Uber Agent sessions dir %s: %s", sessions_dir, exc)
            entries = []
            resolved_dir = None

        for entry in entries:
            if not entry.name.endswith(".json") or entry.name.startswith("."):
                continue
            sid = entry.name[:-5]
            if not SESSION_ID_RE.fullmatch(sid):
                continue
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                resolved = path.resolve(strict=True)
                if resolved_dir is None or resolved.parent != resolved_dir:
                    continue
                mtime_ns = resolved.stat().st_mtime_ns
                loaded = _read_session_file(resolved, sid)
            except (UberAgentError, OSError) as exc:
                logger.debug("Skipping unreadable Uber session %s: %s", entry.name, exc)
                continue
            by_id[sid] = (
                _build_session_summary(sid, loaded, is_active=(sid == active_sid)),
                mtime_ns,
            )

    if active_sid and SESSION_ID_RE.fullmatch(active_sid) and is_non_empty_session(active_state):
        existing_mtime = by_id[active_sid][1] if active_sid in by_id else 0
        by_id[active_sid] = (
            _build_session_summary(active_sid, active_state, is_active=True),
            existing_mtime,
        )

    ranked = list(by_id.values())
    ranked.sort(
        key=lambda pair: (pair[0].updated_at or "", pair[1], pair[0].is_active, pair[0].session_id),
        reverse=True,
    )
    return [pair[0] for pair in ranked[:MAX_LISTED_SESSIONS]]
