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
    build_ide_handoff_snapshot,
    collect_ide_live_session,
)
from nostromo_hq.collectors.uber_agent_io import (
    _MEDIA_TYPE_BY_EXT,
    _UPLOAD_FILENAME_RE,
    DEFAULT_PRINT_TIMEOUT,
    DEFAULT_TURN_TIMEOUT_SECONDS,
    MAX_ERROR_CHARS,
    MAX_STATE_FILE_BYTES,
    MAX_STEPS_PER_TURN,
    MAX_TICKER_CHARS,
    MAX_UPLOAD_BYTES,
    TURN_1_PREAMBLE,
    UberAgentError,
    UberAgentRunner,
    _atomic_write_bytes,
    _drain_stream_bounded,
    _extract_error_text,
    _extract_nested_text,
    _extract_step_from_event,
    _format_view_context_line,
    _now_iso,
    _read_stream_lines,
    _resolve_agy_binary,
    _sanitize_inline_text,
    _sanitize_original_filename,
    _SubprocessExitError,
    _terminate_process_group,
    detect_image_format,
    parse_upload_request_bytes,
)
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
    build_pending_ide_delta_context,
    sync_ide_transcript_into_state,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    UberAgentAttachment,
    UberAgentMessage,
    UberAgentMessageRequest,
    UberAgentState,
    UberAgentViewContext,
    UberToIdeHandoffPayload,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_TICKER_CHARS",
    "MAX_UPLOAD_BYTES",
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
        self._stop_event: asyncio.Event | None = None
        self._active_process: asyncio.subprocess.Process | None = None
        self._last_cli_transcript_stat: tuple[int, int] | None = None
        self._last_ide_transcript_stat: tuple[str, int, int] | None = None
        self._state = self._load_state_from_disk()

    @property
    def chat_file(self) -> Path:
        return self._settings.uber_agent_chat_file

    @property
    def uploads_dir(self) -> Path:
        return self._settings.uber_agent_uploads_dir

    def _load_state_from_disk(self) -> UberAgentState:
        """Load persisted chat state safely, reconciling stale running states after restart."""
        path = self.chat_file
        if not path.is_file():
            return UberAgentState()
        try:
            size = path.stat().st_size
            if size > MAX_STATE_FILE_BYTES:
                logger.warning(
                    "Uber Agent chat state %s exceeds %d bytes; starting fresh.",
                    path,
                    MAX_STATE_FILE_BYTES,
                )
                return UberAgentState()
            raw = json.loads(path.read_text(encoding="utf-8"))
            loaded = UberAgentState.model_validate(raw)
        except Exception as exc:
            logger.warning("Failed to load Uber Agent state from %s: %s", path, exc)
            return UberAgentState()

        if loaded.status == "running":
            # Reconcile an interrupted in-flight turn from a previous server process.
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
            self._persist_state_unlocked(loaded)

        return loaded

    def _persist_state_unlocked(self, state_obj: UberAgentState) -> None:
        """Atomically write UberAgentState JSON to disk (caller holds self._lock)."""
        try:
            serialized = json.dumps(
                state_obj.model_dump(mode="json"),
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            _atomic_write_bytes(self.chat_file, serialized)
        except OSError as exc:
            logger.error("Failed to persist Uber Agent state to %s: %s", self.chat_file, exc)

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

    def _build_prompt(
        self,
        message: str,
        *,
        is_first_turn: bool,
        attachment_paths: list[Path],
        context: UberAgentViewContext | None,
        handoff_context: str | None = None,
    ) -> str:
        """Assemble the prompt sent to agy for Turn 1 or continuation turns."""
        sections: list[str] = []
        if is_first_turn:
            sections.append(TURN_1_PREAMBLE)

        if handoff_context and handoff_context.strip():
            sections.append(handoff_context.strip())

        user_body = message.strip()
        if user_body:
            sections.append(user_body)
        elif attachment_paths:
            sections.append("Please inspect the attached screenshot(s).")

        if attachment_paths:
            lines = ["Attached screenshots (inspect with read_file):"]
            for path in attachment_paths:
                lines.append(f"- {path}")
            sections.append("\n".join(lines))

        ctx_line = _format_view_context_line(context)
        if ctx_line:
            sections.append(ctx_line)

        return "\n\n".join(sections)

    def _build_argv(self, prompt: str, conversation_id: str | None) -> list[str]:
        """Construct the agy CLI command line arguments."""
        agy_bin = self._settings.agy_bin if self._runner is not None else None
        if agy_bin is None:
            agy_bin = "agy" if self._runner is not None else _resolve_agy_binary(self._settings)
        argv = [
            agy_bin,
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--print-timeout",
            DEFAULT_PRINT_TIMEOUT,
        ]
        if conversation_id:
            argv.extend(["--conversation", conversation_id])
        return argv

    async def _default_subprocess_runner(
        self,
        argv: list[str],
        stop_event: asyncio.Event,
    ) -> AsyncIterator[str]:
        """Execute agy asynchronously via create_subprocess_exec and stream NDJSON lines."""
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        with self._lock:
            self._active_process = proc

        stderr_task: asyncio.Task[bytes] | None = None
        if proc.stderr is not None:
            stderr_task = asyncio.create_task(_drain_stream_bounded(proc.stderr))

        try:
            if proc.stdout is not None:
                async for line in _read_stream_lines(proc.stdout, stop_event):
                    yield line

            if stop_event.is_set():
                await _terminate_process_group(proc)
                return

            returncode = await proc.wait()
            stderr_bytes = b""
            if stderr_task is not None:
                with contextlib.suppress(Exception):
                    stderr_bytes = await asyncio.wait_for(stderr_task, timeout=1.0)
            if returncode != 0 and not stop_event.is_set():
                stderr_clean = _sanitize_inline_text(
                    stderr_bytes.decode("utf-8", errors="replace"),
                    max_len=240,
                )
                raise _SubprocessExitError(returncode, stderr_clean)
        except asyncio.CancelledError:
            await _terminate_process_group(proc)
            raise
        finally:
            if stderr_task is not None and not stderr_task.done():
                stderr_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await stderr_task
            if proc.returncode is None:
                await _terminate_process_group(proc)
            with self._lock:
                if self._active_process is proc:
                    self._active_process = None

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
            if self._state.status == "running" or (
                self._active_task is not None and not self._active_task.done()
            ):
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
            prompt = self._build_prompt(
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

    def _capture_conversation_id_unlocked(
        self,
        event: dict[str, Any],
        nested_step: dict[str, Any],
        nested_result: dict[str, Any],
    ) -> None:
        raw_conv_id = (
            event.get("conversation_id")
            or event.get("conversationId")
            or event.get("session_id")
            or event.get("sessionId")
            or nested_step.get("conversation_id")
            or nested_step.get("conversationId")
            or nested_result.get("conversation_id")
            or nested_result.get("conversationId")
        )
        if isinstance(raw_conv_id, str) and raw_conv_id.strip():
            self._state.conversation_id = raw_conv_id.strip()

    def _append_reply_delta_unlocked(self, delta_text: str) -> None:
        if not delta_text:
            return
        self._state.partial_reply += delta_text
        if not self._state.activity_ticker or self._state.activity_ticker == "Thinking…":
            self._state.activity_ticker = "Writing response…"

    def _handle_tool_use_event_unlocked(
        self,
        event: dict[str, Any],
        nested_step: dict[str, Any],
    ) -> None:
        step_type = str(nested_step.get("step_type") or "").strip().lower()
        step_delta = ""
        if isinstance(nested_step.get("text_delta"), str):
            step_delta = nested_step["text_delta"]
        elif isinstance(nested_step.get("delta"), str):
            step_delta = nested_step["delta"]
        elif step_type == "agent_response" and isinstance(nested_step.get("text"), str):
            step_delta = nested_step["text"]

        if step_delta:
            self._append_reply_delta_unlocked(step_delta)
            return
        if step_type == "thinking":
            if not self._state.activity_ticker:
                self._state.activity_ticker = "Thinking…"
            return

        step = _extract_step_from_event(event)
        if step is None:
            return
        self._state.activity_ticker = step.label
        if len(self._state.active_steps) < MAX_STEPS_PER_TURN and (
            not self._state.active_steps or self._state.active_steps[-1].label != step.label
        ):
            self._state.active_steps.append(step)

    def _handle_text_delta_event_unlocked(self, event: dict[str, Any]) -> None:
        delta_text = ""
        if isinstance(event.get("text_delta"), str):
            delta_text = event["text_delta"]
        elif isinstance(event.get("delta"), str):
            delta_text = event["delta"]
        elif isinstance(event.get("delta"), dict):
            delta_text = _extract_nested_text(event["delta"])
        elif isinstance(event.get("text"), str):
            delta_text = event["text"]
        elif "content" in event:
            delta_text = _extract_nested_text(event.get("content"))
        elif isinstance(event.get("message"), dict):
            delta_text = _extract_nested_text(event["message"].get("content"))
        self._append_reply_delta_unlocked(delta_text)

    def _handle_result_event(
        self,
        event: dict[str, Any],
        nested_result: dict[str, Any],
    ) -> tuple[str | None, str | None]:
        res_status = str(event.get("status") or nested_result.get("status") or "").strip().lower()
        is_err = (
            event.get("is_error") is True
            or nested_result.get("is_error") is True
            or res_status == "error"
        )
        if is_err:
            raw_err = (
                event.get("error")
                or nested_result.get("error")
                or event.get("message")
                or nested_result.get("message")
                or event.get("detail")
                or event.get("result")
            )
            return (None, _extract_error_text(raw_err, "Uber Agent returned an error."))
        for key in ("result", "response", "text", "content"):
            extracted = _extract_nested_text(event.get(key))
            if extracted:
                return (extracted, None)
        return (None, None)

    def _apply_ndjson_event_unlocked(
        self,
        event: dict[str, Any],
    ) -> tuple[str | None, str | None]:
        """Apply a parsed stream-json event to live state (caller holds self._lock)."""
        event_type = str(event.get("type") or event.get("event") or "").strip().lower()
        nested_step = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
        nested_result = event.get("result") if isinstance(event.get("result"), dict) else {}
        self._capture_conversation_id_unlocked(event, nested_step, nested_result)

        if event_type in {"init", "session_init", "system"}:
            return (None, None)
        if event_type in {"step_update", "tool_use", "tool_call", "tool_start"}:
            self._handle_tool_use_event_unlocked(event, nested_step)
            return (None, None)
        if event_type in {
            "agent_response",
            "assistant",
            "message",
            "content_block_delta",
            "text_delta",
        }:
            self._handle_text_delta_event_unlocked(event)
            return (None, None)
        if event_type in {"result", "turn_complete", "done"}:
            return self._handle_result_event(event, nested_result)
        if event_type == "error":
            raw_err = event.get("error") or event.get("message") or event.get("detail")
            return (None, _extract_error_text(raw_err, "Uber Agent encountered an error."))
        return (None, None)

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
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await active_task
            except Exception:
                pass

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

    def reset(self) -> UberAgentState:
        """Reset conversation_id and persisted message history (409 if a turn is running)."""
        with self._lock:
            if self._state.status == "running" or (
                self._active_task is not None and not self._active_task.done()
            ):
                raise UberAgentError(
                    409,
                    "Cannot start a new chat while Uber Agent is running. Stop the turn first.",
                )
            keep_auto_sync = self._state.ide_auto_sync
            self._state = UberAgentState(
                ide_auto_sync=keep_auto_sync,
                updated_at=_now_iso(),
            )
            self._last_cli_transcript_stat = None
            self._last_ide_transcript_stat = None
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    async def shutdown(self) -> None:
        """Ensure any active subprocess is terminated cleanly during server shutdown."""
        await self.stop_turn()
