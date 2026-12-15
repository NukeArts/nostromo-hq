"""Persistent Uber Agent (Antigravity CLI) sidebar manager for nostromo-hq."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.ide_mirror import (
    IdeMirrorError,
    _safe_transcript_path,
    build_ide_handoff_snapshot,
    collect_ide_live_session,
    validate_conversation_id,
)
from nostromo_hq.collectors.uber_agent_io import (
    _MEDIA_TYPE_BY_EXT,
    _UPLOAD_FILENAME_RE,
    DEFAULT_TURN_TIMEOUT_SECONDS,
    MAX_ERROR_CHARS,
    MAX_TICKER_CHARS,
    MAX_UPLOAD_BYTES,
    UberAgentError,
    UberAgentRunner,
    _atomic_write_bytes,
    _now_iso,
    _prune_uploads_dir,
    _resolve_agy_binary,
    _sanitize_inline_text,
    _sanitize_original_filename,
    _terminate_process_group,
    detect_image_format,
    parse_upload_request_bytes,
    run_agy_subprocess_stream,
)
from nostromo_hq.collectors.uber_agent_stream import apply_ndjson_event, build_argv, build_prompt
from nostromo_hq.collectors.uber_cli_sync import (
    ensure_terminal_not_active,
    read_latest_cli_transcript_msg_id,
    refresh_state_with_cli_sync,
)
from nostromo_hq.collectors.uber_handoff import (
    apply_ide_sync_ack,
    build_uber_to_ide_handoff,
    filter_ide_delta_payload,
)
from nostromo_hq.collectors.uber_ide_sync import (
    apply_session_ide_preferences,
    build_pending_ide_delta_context,
    list_recent_ide_sessions,
    preserve_ide_watermark_on_reset,
    sync_ide_transcript_into_state,
)
from nostromo_hq.collectors.uber_sessions import (
    delete_session_file,
    derive_session_title,
    ensure_session_id,
    find_session_fallback,
    generate_session_id,
    is_non_empty_session,
    list_saved_sessions,
    load_chat_file_state,
    load_session_state,
    resolve_sessions_dir,
    save_session_snapshot,
    stage_active_session_delete,
    validate_session_id,
)
from nostromo_hq.config import (
    DEFAULT_UBER_AGENT_CHAT_FILE,
    DEFAULT_UBER_AGENT_SESSIONS_DIR,
    DashboardSettings,
)
from nostromo_hq.models import (
    UberAgentAttachment,
    UberAgentMessage,
    UberAgentMessageRequest,
    UberAgentState,
    UberSessionsPayload,
    UberToIdeHandoffPayload,
)

logger = logging.getLogger(__name__)

MAX_UPLOADS_FILES = 200
MAX_UPLOADS_TOTAL_BYTES = 100 * 1024 * 1024

__all__ = [
    "MAX_TICKER_CHARS",
    "MAX_UPLOAD_BYTES",
    "MAX_UPLOADS_FILES",
    "MAX_UPLOADS_TOTAL_BYTES",
    "UberAgentError",
    "UberAgentManager",
    "UberAgentRunner",
    "detect_image_format",
    "parse_upload_request_bytes",
]


class UberAgentManager:
    """Single-flight Uber Agent chat session manager with atomic disk persistence."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        runner: UberAgentRunner | None = None,
        turn_timeout_seconds: float = DEFAULT_TURN_TIMEOUT_SECONDS,
    ) -> None:
        self._settings = settings
        self._runner = runner
        self._turn_timeout_seconds = turn_timeout_seconds
        self._lock = threading.Lock()
        self._active_task: asyncio.Task[None] | None = None
        self._switch_target: str | None = None
        self._stop_event: asyncio.Event | None = None
        self._active_process: asyncio.subprocess.Process | None = None
        self._last_cli_transcript_stat: tuple[int, int] | None = None
        self._last_ide_transcript_stat: tuple[str, int, int] | None = None
        self._state = self._load_state_from_disk()

    @property
    def chat_file(self) -> Path:
        return self._settings.uber_agent_chat_file

    @property
    def sessions_dir(self) -> Path:
        return resolve_sessions_dir(
            self.chat_file,
            self._settings.uber_agent_sessions_dir,
            default_chat_file=DEFAULT_UBER_AGENT_CHAT_FILE,
            default_sessions_dir=DEFAULT_UBER_AGENT_SESSIONS_DIR,
        )

    @property
    def uploads_dir(self) -> Path:
        return self._settings.uber_agent_uploads_dir

    def _load_state_from_disk(self) -> UberAgentState:
        """Load persisted chat state safely, reconciling stale running states after restart."""
        loaded, needs_persist = load_chat_file_state(self.chat_file)
        if needs_persist:
            self._persist_state_unlocked(loaded)
        return loaded

    def _persist_state_unlocked(
        self, state_obj: UberAgentState, *, require_active_write: bool = False
    ) -> None:
        """Atomically write UberAgentState JSON to disk and sync non-empty session snapshot."""
        ensure_session_id(state_obj)
        if state_obj.messages:
            state_obj.title = derive_session_title(state_obj.messages)
        try:
            serialized = json.dumps(
                state_obj.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            _atomic_write_bytes(self.chat_file, serialized)
        except OSError as exc:
            logger.error("Failed to persist Uber Agent state to %s: %s", self.chat_file, exc)
            if require_active_write:
                raise UberAgentError(500, "Could not save the active Uber Chat.") from exc
        if is_non_empty_session(state_obj):
            try:
                save_session_snapshot(self.sessions_dir, state_obj)
            except (UberAgentError, OSError) as exc:
                logger.warning("Failed to persist Uber session snapshot: %s", exc)

    def get_state(self) -> UberAgentState:
        """Return a deep copy of the current live & persisted state (synced with CLI & IDE)."""
        with self._lock:
            cli_mutated, self._last_cli_transcript_stat = refresh_state_with_cli_sync(
                self._state,
                chat_file=self.chat_file,
                transcripts_dir=self._settings.transcripts_dir,
                last_stat=self._last_cli_transcript_stat,
            )
            ide_mutated, self._last_ide_transcript_stat = sync_ide_transcript_into_state(
                self._state,
                brain_dir=self._settings.ide_brain_dir,
                last_stat=self._last_ide_transcript_stat,
            )
            if cli_mutated or ide_mutated:
                self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    def save_upload(self, data: bytes, original_name: str | None = None) -> UberAgentAttachment:
        """Validate image magic bytes and <= 5 MiB limit, saving with a safe UUID filename."""
        if not data:
            raise UberAgentError(400, "Uploaded image is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise UberAgentError(
                400,
                f"Uploaded image exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB.",
            )
        detected = detect_image_format(data)
        if detected is None:
            raise UberAgentError(
                400,
                "Unsupported image format. Only PNG, JPEG, and WebP images are allowed.",
            )
        ext, media_type = detected
        filename = f"{uuid.uuid4().hex}{ext}"
        target = self.uploads_dir / filename
        with self._lock:
            _prune_uploads_dir(
                target.parent,
                len(data),
                max_files=MAX_UPLOADS_FILES,
                max_total_bytes=MAX_UPLOADS_TOTAL_BYTES,
            )
            _atomic_write_bytes(target, data)
        return UberAgentAttachment(
            filename=filename,
            url=f"/api/uber-agent/uploads/{filename}",
            media_type=media_type,
            size_bytes=len(data),
            original_name=_sanitize_original_filename(original_name),
        )

    def resolve_upload(self, filename: str) -> tuple[Path, str]:
        """Validate a strict UUID upload filename and return its safe file path + media type."""
        if not isinstance(filename, str) or not _UPLOAD_FILENAME_RE.fullmatch(filename):
            raise UberAgentError(400, "Invalid upload filename.")
        base_dir = self.uploads_dir.resolve()
        candidate = self.uploads_dir / filename
        if candidate.is_symlink():
            raise UberAgentError(404, "Uploaded image not found.")
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise UberAgentError(404, "Uploaded image not found.") from exc
        if resolved.parent != base_dir or not resolved.is_file():
            raise UberAgentError(404, "Uploaded image not found.")
        media_type = _MEDIA_TYPE_BY_EXT.get(resolved.suffix.lower())
        if not media_type:
            raise UberAgentError(400, "Invalid upload filename.")
        return (resolved, media_type)

    def _build_argv(self, prompt: str, conversation_id: str | None) -> list[str]:
        """Construct the agy CLI command line arguments."""
        agy_bin = self._settings.agy_bin if self._runner is not None else None
        if agy_bin is None:
            agy_bin = "agy" if self._runner is not None else _resolve_agy_binary(self._settings)
        return build_argv(
            agy_bin,
            prompt,
            conversation_id,
            skip_permissions=self._settings.uber_agent_skip_permissions,
        )

    async def _default_subprocess_runner(
        self,
        argv: list[str],
        stop_event: asyncio.Event,
    ) -> AsyncIterator[str]:
        """Execute agy asynchronously via create_subprocess_exec and stream NDJSON lines."""

        def _set_proc(proc: asyncio.subprocess.Process | None) -> None:
            with self._lock:
                self._active_process = proc

        async for line in run_agy_subprocess_stream(argv, stop_event, on_process=_set_proc):
            yield line

    async def start_turn(self, request: UberAgentMessageRequest) -> UberAgentState:
        """Validate inputs, enforce single-flight lock, and start an async agy turn."""
        resolved_attachments: list[UberAgentAttachment] = []
        attachment_paths: list[Path] = []
        seen_filenames: set[str] = set()
        for raw_name in request.attachments:
            if raw_name in seen_filenames:
                continue
            seen_filenames.add(raw_name)
            file_path, media_type = self.resolve_upload(raw_name)
            size_bytes = file_path.stat().st_size
            resolved_attachments.append(
                UberAgentAttachment(
                    filename=raw_name,
                    url=f"/api/uber-agent/uploads/{raw_name}",
                    media_type=media_type,
                    size_bytes=size_bytes,
                )
            )
            attachment_paths.append(file_path)

        # Verify binary exists before mutating state when using real subprocess runner.
        if self._runner is None:
            _resolve_agy_binary(self._settings)

        stop_event = asyncio.Event()
        now_iso = _now_iso()

        with self._lock:
            self._ensure_no_switch_unlocked()
            if self._is_running_unlocked():
                raise UberAgentError(409, "Uber Agent is already running a turn.")
            ensure_terminal_not_active(self.chat_file, self._state.conversation_id)

            _, self._last_ide_transcript_stat = sync_ide_transcript_into_state(
                self._state,
                brain_dir=self._settings.ide_brain_dir,
                last_stat=self._last_ide_transcript_stat,
            )
            ide_delta_ctx, newest_ide_ctx_id = build_pending_ide_delta_context(self._state)

            existing_conversation_id = self._state.conversation_id
            handoff_parts = [
                part.strip()
                for part in (self._state.handoff_context, ide_delta_ctx)
                if part and part.strip()
            ]
            combined_handoff = "\n\n".join(handoff_parts) if handoff_parts else None
            prompt = build_prompt(
                request.message,
                is_first_turn=existing_conversation_id is None,
                attachment_paths=attachment_paths,
                context=request.context,
                handoff_context=combined_handoff,
            )
            argv = self._build_argv(prompt, existing_conversation_id)

            user_msg = UberAgentMessage(
                id=uuid.uuid4().hex,
                role="user",
                content=request.message.strip(),
                timestamp=now_iso,
                attachments=resolved_attachments,
            )
            self._state.messages.append(user_msg)
            self._state.handoff_context = None
            if newest_ide_ctx_id:
                self._state.last_ide_context_sent_msg_id = newest_ide_ctx_id
            self._state.status = "running"
            self._state.activity_ticker = "Thinking…"
            self._state.started_at = now_iso
            self._state.partial_reply = ""
            self._state.active_steps = []
            self._state.error = None
            self._state.updated_at = now_iso
            self._persist_state_unlocked(self._state)

            self._stop_event = stop_event
            self._active_task = asyncio.create_task(
                self._execute_turn(argv=argv, stop_event=stop_event),
                name="uber-agent-turn",
            )
            return self._state.model_copy(deep=True)

    def _apply_ndjson_event_unlocked(
        self,
        event: dict[str, Any],
    ) -> tuple[str | None, str | None]:
        """Apply a parsed stream event while the caller holds the manager lock."""
        return apply_ndjson_event(self._state, event)

    async def _terminate_active_process(self) -> None:
        with self._lock:
            proc_to_kill = self._active_process
        if proc_to_kill is not None:
            await _terminate_process_group(proc_to_kill)

    def _finalize_turn_unlocked(
        self,
        *,
        final_result_text: str | None,
        stream_error: str | None,
        interrupted: bool,
        elapsed: float,
    ) -> None:
        finished_iso = _now_iso()
        reply_content = self._state.partial_reply
        if not reply_content.strip() and final_result_text:
            reply_content = final_result_text
        collected_steps = list(self._state.active_steps)

        should_append = (
            interrupted or not stream_error or bool(reply_content.strip() or collected_steps)
        )
        if should_append:
            self._state.messages.append(
                UberAgentMessage(
                    id=uuid.uuid4().hex,
                    role="assistant",
                    content=reply_content,
                    timestamp=finished_iso,
                    duration_seconds=elapsed,
                    steps=collected_steps,
                    interrupted=interrupted or bool(stream_error),
                )
            )
        if stream_error and not interrupted:
            self._state.status = "error"
            self._state.error = stream_error
        else:
            self._state.status = "idle"
            self._state.error = None

        self._state.activity_ticker = None
        self._state.started_at = None
        self._state.partial_reply = ""
        self._state.active_steps = []
        self._state.updated_at = finished_iso
        latest_cli_id, latest_cli_stat = read_latest_cli_transcript_msg_id(
            self._settings.transcripts_dir,
            self._state.conversation_id,
        )
        if latest_cli_id:
            self._state.last_cli_transcript_msg_id = latest_cli_id
            self._last_cli_transcript_stat = latest_cli_stat
        self._stop_event = None
        self._active_task = None
        self._persist_state_unlocked(self._state)

    async def _execute_turn(self, *, argv: list[str], stop_event: asyncio.Event) -> None:
        """Background coroutine consuming the agy NDJSON stream and finalizing state."""
        start_mono = time.monotonic()
        final_result_text: str | None = None
        stream_error: str | None = None
        interrupted = False
        runner_fn = self._runner or self._default_subprocess_runner

        async def _consume() -> None:
            nonlocal final_result_text, stream_error
            async for raw_line in runner_fn(argv, stop_event):
                if stop_event.is_set():
                    break
                line = (
                    raw_line.decode("utf-8", errors="replace")
                    if isinstance(raw_line, bytes)
                    else str(raw_line)
                )
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    logger.debug("Skipping malformed Uber Agent NDJSON line: %r", stripped[:120])
                    continue
                if not isinstance(parsed, dict):
                    continue
                with self._lock:
                    res_text, err_msg = self._apply_ndjson_event_unlocked(parsed)
                    if res_text:
                        final_result_text = res_text
                    if err_msg:
                        stream_error = err_msg
                    self._state.updated_at = _now_iso()

        try:
            await asyncio.wait_for(_consume(), timeout=self._turn_timeout_seconds)
            if stop_event.is_set():
                interrupted = True
        except TimeoutError:
            stop_event.set()
            await self._terminate_active_process()
            stream_error = "Uber Agent timed out after 300s."
        except asyncio.CancelledError:
            stop_event.set()
            interrupted = True
            await self._terminate_active_process()
        except Exception as exc:
            if stop_event.is_set():
                interrupted = True
            else:
                logger.warning("Uber Agent turn failed: %s", exc)
                stream_error = (
                    _sanitize_inline_text(str(exc), max_len=MAX_ERROR_CHARS)
                    or "Uber Agent turn failed."
                )

        elapsed = round(max(0.0, time.monotonic() - start_mono), 1)
        with self._lock:
            self._finalize_turn_unlocked(
                final_result_text=final_result_text,
                stream_error=stream_error,
                interrupted=interrupted,
                elapsed=elapsed,
            )

    async def stop_turn(self) -> UberAgentState:
        """Stop the currently running Uber Agent turn cleanly and persist interrupted state."""
        with self._lock:
            stop_event = self._stop_event
            active_task = self._active_task
            active_proc = self._active_process

        if stop_event is not None:
            stop_event.set()
        if active_proc is not None:
            await _terminate_process_group(active_proc)

        if active_task is not None and not active_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(active_task), timeout=3.0)
            except TimeoutError:
                active_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, OSError, RuntimeError):
                    await active_task
            except (asyncio.CancelledError, OSError, RuntimeError) as exc:
                logger.debug("Active Uber Agent task ended during stop: %s", exc)

        return self.get_state()

    def handoff_from_ide(
        self,
        *,
        conversation_id: str | None = None,
        brain_dir: Path | None = None,
    ) -> UberAgentState:
        """Snapshot recent IDE conversation turns into Uber Agent state for the next turn."""
        with self._lock:
            if self._state.status == "running" or (
                self._active_task is not None and not self._active_task.done()
            ):
                raise UberAgentError(
                    409,
                    "Cannot hand off from IDE while Uber Agent is running. Stop the turn first.",
                )
            prev_conv_id = self._state.last_ide_handoff_conv_id
            prev_msg_id = self._state.last_ide_handoff_msg_id

        try:
            payload = collect_ide_live_session(
                self._settings,
                conversation_id=conversation_id,
                brain_dir=brain_dir,
            )
        except IdeMirrorError as exc:
            raise UberAgentError(exc.status_code, exc.detail) from exc

        if not payload.available or not payload.conversation_id or not payload.messages:
            raise UberAgentError(404, "No readable Antigravity IDE conversation found.")

        delta_payload, _is_delta = filter_ide_delta_payload(
            payload,
            last_conv_id=prev_conv_id,
            last_msg_id=prev_msg_id,
        )
        handoff_context, summary_markdown = build_ide_handoff_snapshot(delta_payload)
        newest_ide_msg_id = payload.messages[-1].id
        now_iso = _now_iso()

        with self._lock:
            if self._state.status == "running" or (
                self._active_task is not None and not self._active_task.done()
            ):
                raise UberAgentError(
                    409,
                    "Cannot hand off from IDE while Uber Agent is running. Stop the turn first.",
                )
            self._state.messages.append(
                UberAgentMessage(
                    id=uuid.uuid4().hex,
                    role="assistant",
                    content=summary_markdown,
                    timestamp=now_iso,
                    is_handoff=True,
                )
            )
            self._state.handoff_context = handoff_context
            self._state.last_ide_handoff_conv_id = payload.conversation_id
            self._state.last_ide_handoff_msg_id = newest_ide_msg_id
            self._state.error = None
            self._state.updated_at = now_iso
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    def build_handoff_to_ide(self, *, full: bool = False) -> UberToIdeHandoffPayload:
        """Build a delta or full Uber Chat handoff snapshot for Antigravity IDE."""
        snapshot = self.get_state()
        return build_uber_to_ide_handoff(
            snapshot,
            uploads_dir=self.uploads_dir,
            full=full,
        )

    def ack_ide_sync(
        self,
        *,
        last_message_id: str,
        ide_conversation_id: str | None = None,
    ) -> UberAgentState:
        """Record the newest Uber Chat message ID synced into Antigravity IDE."""
        with self._lock:
            apply_ide_sync_ack(
                self._state,
                last_message_id=last_message_id,
                ide_conversation_id=ide_conversation_id,
            )
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    def notify_ide_sync(
        self,
        *,
        conversation_id: str,
        event: str = "stop",
    ) -> UberAgentState:
        """Immediately ingest turns from the notifying top-level Antigravity IDE conversation."""
        _ = event
        with self._lock:
            mutated, self._last_ide_transcript_stat = sync_ide_transcript_into_state(
                self._state,
                brain_dir=self._settings.ide_brain_dir,
                last_stat=None,
                preferred_conv_id=conversation_id,
            )
            if mutated:
                self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    def set_ide_auto_sync(self, enabled: bool) -> UberAgentState:
        """Enable or pause automatic IDE <-> HQ shared-chat syncing."""
        with self._lock:
            self._state.ide_auto_sync = bool(enabled)
            self._last_ide_transcript_stat = None
            sync_ide_transcript_into_state(
                self._state,
                brain_dir=self._settings.ide_brain_dir,
                last_stat=None,
            )
            self._state.updated_at = _now_iso()
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    def _is_running_unlocked(self) -> bool:
        return self._state.status == "running" or (
            self._active_task is not None and not self._active_task.done()
        )

    def _ensure_no_switch_unlocked(self) -> None:
        if self._switch_target is not None:
            raise UberAgentError(409, "Uber Agent is switching chats.")

    def reset(self) -> UberAgentState:
        """Archive non-empty active session and start a fresh chat (409 if a turn is running)."""
        with self._lock:
            self._ensure_no_switch_unlocked()
            if self._is_running_unlocked():
                raise UberAgentError(
                    409,
                    "Cannot start a new chat while Uber Agent is running. Stop the turn first.",
                )
            save_session_snapshot(self.sessions_dir, self._state)
            return self._start_fresh_session_unlocked()

    def _start_fresh_session_unlocked(self) -> UberAgentState:
        fresh = UberAgentState(active_session_id=generate_session_id(), updated_at=_now_iso())
        apply_session_ide_preferences(self._state, fresh)
        ide_stat = preserve_ide_watermark_on_reset(
            fresh,
            previous_state=self._state,
            brain_dir=self._settings.ide_brain_dir,
        )
        return self._activate_session_unlocked(fresh, ide_stat=ide_stat)

    def list_sessions(self) -> UberSessionsPayload:
        """Return saved Uber Chat sessions and recent Antigravity IDE conversations."""
        snapshot = self.get_state()
        sessions = list_saved_sessions(self.sessions_dir, snapshot)
        ide_sessions = list_recent_ide_sessions(
            self._settings.ide_brain_dir,
            linked_conv_id=snapshot.ide_linked_conversation_id if snapshot.ide_auto_sync else None,
        )
        return UberSessionsPayload(
            active_session_id=snapshot.active_session_id,
            ide_pinned_conversation_id=snapshot.ide_pinned_conversation_id,
            ide_auto_sync=snapshot.ide_auto_sync,
            sessions=sessions,
            ide_sessions=ide_sessions,
        )

    async def switch_session(
        self,
        session_id: str,
        *,
        stop_running: bool = False,
    ) -> UberAgentState:
        """Save current session and switch to ``session_id`` (409 if running)."""
        sid = validate_session_id(session_id)
        with self._lock:
            self._ensure_no_switch_unlocked()
            running = self._is_running_unlocked()
            if running and not stop_running:
                raise UberAgentError(
                    409,
                    "Cannot switch chats while Uber Agent is running. Stop the turn first.",
                )
            if self._state.active_session_id == sid:
                return self._state.model_copy(deep=True)
            target = load_session_state(self.sessions_dir, sid)
            if not running:
                return self._finish_switch_unlocked(target)
            self._switch_target = sid

        try:
            await self.stop_turn()
            with self._lock:
                if self._is_running_unlocked():
                    raise UberAgentError(409, "Uber Agent is still stopping the active turn.")
                return self._finish_switch_unlocked(target)
        finally:
            with self._lock:
                self._switch_target = None

    def _finish_switch_unlocked(self, target: UberAgentState) -> UberAgentState:
        save_session_snapshot(self.sessions_dir, self._state)
        apply_session_ide_preferences(self._state, target)
        return self._activate_session_unlocked(target)

    def _activate_session_unlocked(
        self, target: UberAgentState, *, ide_stat: tuple[str, int, int] | None = None
    ) -> UberAgentState:
        self._persist_state_unlocked(target, require_active_write=True)
        self._state = target
        self._last_cli_transcript_stat = None
        self._last_ide_transcript_stat = ide_stat
        return target.model_copy(deep=True)

    def delete_session(self, session_id: str) -> UberAgentState:
        """Delete a saved chat, replacing the active chat durably when needed."""
        sid = validate_session_id(session_id)
        with self._lock:
            try:
                if sid == self._state.active_session_id:
                    self._ensure_no_switch_unlocked()
                    if self._is_running_unlocked():
                        raise UberAgentError(
                            409, "Cannot delete the active session while Uber Agent is running."
                        )
                    return self._delete_active_session_unlocked(sid)
                if sid == self._switch_target:
                    raise UberAgentError(409, "Uber Agent is switching to this chat.")
                if not delete_session_file(self.sessions_dir, sid):
                    raise UberAgentError(404, "Saved chat session not found.")
            except OSError as exc:
                logger.exception("Failed to delete Uber Chat")
                raise UberAgentError(500, "Could not delete the Uber Chat.") from exc
            return self._state.model_copy(deep=True)

    def _delete_active_session_unlocked(self, sid: str) -> UberAgentState:
        with stage_active_session_delete(self.sessions_dir, sid) as archived:
            if not archived and not is_non_empty_session(self._state):
                raise UberAgentError(404, "Saved chat session not found.")
            target = find_session_fallback(self.sessions_dir)
            if target is None:
                return self._start_fresh_session_unlocked()
            apply_session_ide_preferences(self._state, target)
            return self._activate_session_unlocked(target)

    def select_ide_session(self, conversation_id: str | None) -> UberAgentState:
        """Pin a specific Antigravity IDE conversation or pass None to auto-follow latest."""
        validated_cid: str | None = None
        if conversation_id is not None:
            validated_cid = validate_conversation_id(conversation_id)
            _safe_transcript_path(self._settings.ide_brain_dir, validated_cid)

        with self._lock:
            self._state.ide_auto_sync = True
            self._state.ide_pinned_conversation_id = validated_cid
            if (
                validated_cid is not None
                and self._state.ide_linked_conversation_id != validated_cid
            ):
                self._state.last_ide_synced_msg_id = None
            self._last_ide_transcript_stat = None
            sync_ide_transcript_into_state(
                self._state,
                brain_dir=self._settings.ide_brain_dir,
                last_stat=None,
                preferred_conv_id=validated_cid,
            )
            self._state.updated_at = _now_iso()
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    async def force_reset(self) -> UberAgentState:
        """Stop any active turn cleanly and reset conversation state."""
        await self.stop_turn()
        return self.reset()

    async def shutdown(self) -> None:
        """Ensure any active subprocess is terminated cleanly during server shutdown."""
        await self.stop_turn()
