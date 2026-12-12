"""Collector 10: Persistent Uber Agent chat manager, NDJSON streaming, and safe uploads."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as default_email_policy
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    UberAgentAttachment,
    UberAgentMessage,
    UberAgentMessageRequest,
    UberAgentState,
    UberAgentStep,
    UberAgentViewContext,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_STATE_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap on persisted JSON
MAX_NDJSON_LINE_BYTES = 4 * 1024 * 1024  # 4 MiB safety cap per stream line
MAX_STEPS_PER_TURN = 50
MAX_TICKER_CHARS = 120
MAX_ERROR_CHARS = 400
DEFAULT_PRINT_TIMEOUT = "300s"
DEFAULT_TURN_TIMEOUT_SECONDS = 315.0
SUBPROCESS_STOP_GRACE_SECONDS = 2.0

_UPLOAD_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_MEDIA_TYPE_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
}

TURN_1_PREAMBLE = (
    "You are the Uber Agent assisting inside nostromo-hq. Follow `~/.gemini/GEMINI.md`:\n"
    "- Reply in concise, scannable Markdown.\n"
    "- Use the `tkt` CLI for ticket creation and updates (`TKT-XXXX`).\n"
    "- Never edit repositories directly while active crews hold worktrees.\n"
    "- If committing directly to a repository, acquire `flock` on "
    "`~/.local/share/nostromo-worktrees/<repo>.merge.lock`."
)

UberAgentRunner = Callable[[list[str], asyncio.Event], AsyncIterator[str | bytes]]


class UberAgentError(Exception):
    """Domain error mapped cleanly to HTTP responses in FastAPI routes."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _now_iso() -> str:
    """Return current local timezone-aware ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sanitize_inline_text(value: Any, max_len: int = MAX_TICKER_CHARS) -> str:
    """Strip ANSI/control characters and collapse whitespace for safe single-line UI display."""
    if not isinstance(value, str):
        return ""
    cleaned = _ANSI_ESCAPE_RE.sub("", value)
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _sanitize_original_filename(name: str | None) -> str | None:
    """Extract a safe display basename from an uploaded filename header/field."""
    if not name:
        return None
    decoded = unquote(name)
    base = Path(decoded.replace("\\", "/")).name
    cleaned = _sanitize_inline_text(base, max_len=120)
    return cleaned or None


def detect_image_format(data: bytes) -> tuple[str, str] | None:
    """Validate PNG, JPEG, or WebP magic bytes and return (extension, media_type)."""
    if not data:
        return None
    if len(data) >= 8 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return (".png", "image/png")
    if len(data) >= 3 and data.startswith(b"\xff\xd8\xff"):
        return (".jpg", "image/jpeg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return (".webp", "image/webp")
    return None


def parse_upload_request_bytes(
    body: bytes,
    content_type: str | None,
    filename_header: str | None = None,
) -> tuple[bytes, str | None]:
    """Extract uploaded image bytes from either multipart/form-data or a raw binary body."""
    ct = (content_type or "").strip()
    if ct.lower().startswith("multipart/form-data"):
        header_block = f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode(
            "latin-1", errors="ignore"
        )
        try:
            msg = BytesParser(policy=default_email_policy).parsebytes(header_block + body)
        except Exception as exc:
            raise UberAgentError(400, "Malformed multipart upload payload.") from exc
        if not msg.is_multipart():
            raise UberAgentError(400, "Malformed multipart upload payload.")

        fallback_part: tuple[bytes, str | None] | None = None
        for part in msg.iter_parts():
            disposition = part.get_content_disposition()
            part_name = part.get_param("name", header="content-disposition")
            part_filename = part.get_filename()
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            if part_filename or part_name in {"file", "image", "screenshot"}:
                return (payload, _sanitize_original_filename(part_filename))
            if disposition == "form-data" and fallback_part is None:
                fallback_part = (payload, None)
        if fallback_part is not None:
            return fallback_part
        raise UberAgentError(400, "Missing uploaded image file.")

    return (body, _sanitize_original_filename(filename_header))


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically persist bytes to path using a same-directory temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def _resolve_agy_binary(settings: DashboardSettings) -> str:
    """Resolve the configured or host-installed agy binary path."""
    if settings.agy_bin:
        candidate = Path(settings.agy_bin).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        found = shutil.which(settings.agy_bin)
        if found:
            return found
        raise UberAgentError(503, f"Configured agy binary not found: {settings.agy_bin}")

    found = shutil.which("agy")
    if found:
        return found

    local_fallback = Path.home() / ".local" / "bin" / "agy"
    if local_fallback.is_file() and os.access(local_fallback, os.X_OK):
        return str(local_fallback)

    raise UberAgentError(503, "agy CLI binary was not found on PATH.")


async def _terminate_process_group(proc: asyncio.subprocess.Process) -> None:
    """Terminate a child subprocess and its entire process group cleanly."""
    if proc.returncode is not None:
        return
    pid = proc.pid
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
    else:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()

    try:
        await asyncio.wait_for(proc.wait(), timeout=SUBPROCESS_STOP_GRACE_SECONDS)
        return
    except TimeoutError:
        pass

    if pid:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        except PermissionError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()

    with contextlib.suppress(Exception):
        await asyncio.wait_for(proc.wait(), timeout=2.0)


class _SubprocessExitError(RuntimeError):
    """Internal error raised when agy exits with a non-zero status code."""

    def __init__(self, returncode: int, stderr_text: str) -> None:
        self.returncode = returncode
        self.stderr_text = stderr_text
        msg = f"agy exited with status {returncode}"
        if stderr_text:
            msg = f"{msg}: {stderr_text}"
        super().__init__(msg)


async def _read_stream_lines(
    stream: asyncio.StreamReader,
    stop_event: asyncio.Event,
) -> AsyncIterator[str]:
    """Read UTF-8 lines from an async stream without 64 KiB readline limits."""
    buf = bytearray()
    stop_task = asyncio.create_task(stop_event.wait())
    try:
        while True:
            if stop_event.is_set():
                return
            read_task = asyncio.create_task(stream.read(16384))
            done, _ = await asyncio.wait(
                {read_task, stop_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_task in done:
                read_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await read_task
                return
            chunk = read_task.result()
            if not chunk:
                if buf:
                    yield buf.decode("utf-8", errors="replace")
                    buf.clear()
                return
            buf.extend(chunk)
            while True:
                nl_idx = buf.find(b"\n")
                if nl_idx == -1:
                    if len(buf) > MAX_NDJSON_LINE_BYTES:
                        logger.warning(
                            "Dropping oversized Uber Agent NDJSON line (> %d bytes)",
                            MAX_NDJSON_LINE_BYTES,
                        )
                        buf.clear()
                    break
                raw_line = bytes(buf[:nl_idx])
                del buf[: nl_idx + 1]
                yield raw_line.decode("utf-8", errors="replace")
    finally:
        stop_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await stop_task


async def _drain_stream_bounded(
    stream: asyncio.StreamReader,
    max_bytes: int = 16384,
) -> bytes:
    """Continuously drain an async stream until EOF while retaining a bounded tail buffer."""
    buf = bytearray()
    while True:
        chunk = await stream.read(16384)
        if not chunk:
            break
        if max_bytes <= 0:
            continue
        if len(chunk) >= max_bytes:
            buf[:] = chunk[-max_bytes:]
        else:
            overflow = len(buf) + len(chunk) - max_bytes
            if overflow > 0:
                del buf[:overflow]
            buf.extend(chunk)
    return bytes(buf)


def _extract_error_text(raw_err: Any, fallback: str) -> str:
    """Extract a clean single-line error message from string, dict, or None payloads."""
    if isinstance(raw_err, dict):
        nested = raw_err.get("message") or raw_err.get("detail") or raw_err.get("error")
        if isinstance(nested, dict):
            nested = nested.get("message") or nested.get("detail")
        raw_err = nested if nested is not None else (json.dumps(raw_err) if raw_err else None)
    if raw_err is None:
        return fallback
    cleaned = _sanitize_inline_text(str(raw_err), max_len=MAX_ERROR_CHARS)
    return cleaned or fallback


def _extract_nested_text(value: Any) -> str:
    """Extract concatenated text from a string or list of text content blocks."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    if isinstance(value, dict):
        for key in ("response", "text", "text_delta", "content", "value"):
            nested = value.get(key)
            if isinstance(nested, str):
                return nested
    return ""


def _extract_step_from_event(event: dict[str, Any]) -> UberAgentStep | None:
    """Extract a concise tool/step label from a stream-json step_update event."""
    containers: list[dict[str, Any]] = [event]
    for key in ("step_update", "step", "tool_call", "toolCall", "data", "payload"):
        nested = event.get(key)
        if isinstance(nested, dict):
            containers.append(nested)
            for subkey in ("tool_call", "toolCall", "metadata", "args"):
                sub = nested.get(subkey)
                if isinstance(sub, dict):
                    containers.append(sub)

    step_update_obj = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
    step_type = (
        str(step_update_obj.get("step_type") or event.get("step_type") or "").strip().lower()
    )
    if step_type in {"user_input", "agent_response"}:
        return None

    tool_summary = ""
    tool_name = ""
    step_status = ""

    for obj in containers:
        if not tool_summary:
            for key in ("toolSummary", "tool_summary", "summary", "title", "description", "label"):
                candidate = _sanitize_inline_text(obj.get(key))
                if candidate:
                    tool_summary = candidate
                    break
        if not tool_name:
            for key in ("toolName", "tool_name", "tool", "name"):
                candidate = _sanitize_inline_text(obj.get(key), max_len=64)
                if candidate and candidate.lower() not in {"step_update", "tool", "call"}:
                    tool_name = candidate
                    break
        if not step_status:
            candidate = _sanitize_inline_text(obj.get("status") or obj.get("state"), max_len=32)
            if candidate:
                step_status = candidate

    if (
        not tool_summary
        and not tool_name
        and step_type
        and step_type not in {"generic", "thinking"}
    ):
        tool_name = step_type.replace("_", " ").strip()

    label = tool_summary or tool_name
    if not label:
        return None
    return UberAgentStep(
        label=label,
        tool=tool_name or None,
        status=step_status or None,
        timestamp=_now_iso(),
    )


def _format_view_context_line(context: UberAgentViewContext | None) -> str | None:
    """Format lightweight dashboard view context for prompt appending."""
    if context is None:
        return None
    parts: list[str] = []
    tab = _sanitize_inline_text(context.tab, max_len=48)
    ticket_key = _sanitize_inline_text(context.ticket_key, max_len=48)
    project = _sanitize_inline_text(context.project, max_len=80)
    if tab:
        parts.append(f"tab={tab}")
    if ticket_key:
        parts.append(f"ticket={ticket_key}")
    if project:
        parts.append(f"project={project}")
    if not parts:
        return None
    return f"[Current nostromo-hq view: {', '.join(parts)}]"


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
        """Return a deep copy of the current live & persisted state."""
        with self._lock:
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
    ) -> str:
        """Assemble the prompt sent to agy for Turn 1 or continuation turns."""
        sections: list[str] = []
        if is_first_turn:
            sections.append(TURN_1_PREAMBLE)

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

            existing_conversation_id = self._state.conversation_id
            prompt = self._build_prompt(
                request.message,
                is_first_turn=existing_conversation_id is None,
                attachment_paths=attachment_paths,
                context=request.context,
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
        """Apply a parsed stream-json event to live state (caller holds self._lock).

        Returns (result_final_text, event_error_message).
        """
        event_type = str(event.get("type") or event.get("event") or "").strip().lower()
        result_text: str | None = None
        event_error: str | None = None

        # Always capture conversation_id if present on init/result/step_update/system events.
        nested_step = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
        nested_result = event.get("result") if isinstance(event.get("result"), dict) else {}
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

        if event_type in {"init", "session_init", "system"}:
            return (None, None)

        if event_type in {"step_update", "tool_use", "tool_call", "tool_start"}:
            # Handle agy stream-json nested step_update agent_response deltas!
            step_type = str(nested_step.get("step_type") or "").strip().lower()
            step_delta = ""
            if isinstance(nested_step.get("text_delta"), str):
                step_delta = nested_step["text_delta"]
            elif isinstance(nested_step.get("delta"), str):
                step_delta = nested_step["delta"]
            elif step_type == "agent_response" and isinstance(nested_step.get("text"), str):
                step_delta = nested_step["text"]

            if step_delta:
                self._state.partial_reply += step_delta
                if not self._state.activity_ticker or self._state.activity_ticker == "Thinking…":
                    self._state.activity_ticker = "Writing response…"
                return (None, None)

            if step_type == "thinking":
                if not self._state.activity_ticker:
                    self._state.activity_ticker = "Thinking…"
                return (None, None)

            step = _extract_step_from_event(event)
            if step is not None:
                self._state.activity_ticker = step.label
                if len(self._state.active_steps) < MAX_STEPS_PER_TURN and (
                    not self._state.active_steps or self._state.active_steps[-1].label != step.label
                ):
                    self._state.active_steps.append(step)
            return (None, None)

        if event_type in {
            "agent_response",
            "assistant",
            "message",
            "content_block_delta",
            "text_delta",
        }:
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

            if delta_text:
                self._state.partial_reply += delta_text
                if not self._state.activity_ticker or self._state.activity_ticker == "Thinking…":
                    self._state.activity_ticker = "Writing response…"
            return (None, None)

        if event_type in {"result", "turn_complete", "done"}:
            res_status = (
                str(event.get("status") or nested_result.get("status") or "").strip().lower()
            )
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
                event_error = _extract_error_text(raw_err, "Uber Agent returned an error.")
            else:
                for key in ("result", "response", "text", "content"):
                    extracted = _extract_nested_text(event.get(key))
                    if extracted:
                        result_text = extracted
                        break
            return (result_text, event_error)

        if event_type == "error":
            raw_err = event.get("error") or event.get("message") or event.get("detail")
            event_error = _extract_error_text(raw_err, "Uber Agent encountered an error.")
            return (None, event_error)

        return (None, None)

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
            proc_to_kill: asyncio.subprocess.Process | None = None
            with self._lock:
                proc_to_kill = self._active_process
            if proc_to_kill is not None:
                await _terminate_process_group(proc_to_kill)
            stream_error = "Uber Agent timed out after 300s."
        except asyncio.CancelledError:
            stop_event.set()
            interrupted = True
            proc_to_kill = None
            with self._lock:
                proc_to_kill = self._active_process
            if proc_to_kill is not None:
                await _terminate_process_group(proc_to_kill)
        except Exception as exc:
            if stop_event.is_set():
                interrupted = True
            else:
                logger.warning("Uber Agent turn failed: %s", exc)
                stream_error = _sanitize_inline_text(str(exc), max_len=MAX_ERROR_CHARS) or (
                    "Uber Agent turn failed."
                )

        elapsed = round(max(0.0, time.monotonic() - start_mono), 1)
        finished_iso = _now_iso()

        with self._lock:
            reply_content = self._state.partial_reply
            if not reply_content.strip() and final_result_text:
                reply_content = final_result_text
            collected_steps = list(self._state.active_steps)

            if interrupted:
                self._state.messages.append(
                    UberAgentMessage(
                        id=uuid.uuid4().hex,
                        role="assistant",
                        content=reply_content,
                        timestamp=finished_iso,
                        duration_seconds=elapsed,
                        steps=collected_steps,
                        interrupted=True,
                    )
                )
                self._state.status = "idle"
                self._state.error = None
            elif stream_error:
                if reply_content.strip() or collected_steps:
                    self._state.messages.append(
                        UberAgentMessage(
                            id=uuid.uuid4().hex,
                            role="assistant",
                            content=reply_content,
                            timestamp=finished_iso,
                            duration_seconds=elapsed,
                            steps=collected_steps,
                            interrupted=True,
                        )
                    )
                self._state.status = "error"
                self._state.error = stream_error
            else:
                self._state.messages.append(
                    UberAgentMessage(
                        id=uuid.uuid4().hex,
                        role="assistant",
                        content=reply_content,
                        timestamp=finished_iso,
                        duration_seconds=elapsed,
                        steps=collected_steps,
                        interrupted=False,
                    )
                )
                self._state.status = "idle"
                self._state.error = None

            self._state.activity_ticker = None
            self._state.started_at = None
            self._state.partial_reply = ""
            self._state.active_steps = []
            self._state.updated_at = finished_iso
            self._stop_event = None
            self._active_task = None
            self._persist_state_unlocked(self._state)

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
            self._state = UberAgentState(updated_at=_now_iso())
            self._persist_state_unlocked(self._state)
            return self._state.model_copy(deep=True)

    async def shutdown(self) -> None:
        """Ensure any active subprocess is terminated cleanly during server shutdown."""
        await self.stop_turn()
