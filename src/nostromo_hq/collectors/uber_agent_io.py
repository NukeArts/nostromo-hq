"""I/O, upload parsing, subprocess stream reading, and event parsing for Uber Agent."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import stat
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as default_email_policy
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    UberAgentStep,
    UberAgentViewContext,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_UPLOADS_FILES = 200
MAX_UPLOADS_TOTAL_BYTES = 100 * 1024 * 1024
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
    "`~/.local/share/nostromo-worktrees/<repo>.merge.lock`.\n"
    "- Your chat is a single shared Uber Agent thread synced live across Phone, "
    "Desktop browser (`nostromo-hq`), and `uber-resume` in the terminal. "
    "It is separate from Antigravity IDE's chat panel; never claim to be live-synced "
    "with Antigravity IDE (the user can pull this thread into IDE with `/sync-uber`)."
)

UberAgentRunner = Callable[[list[str], asyncio.Event], AsyncIterator[str | bytes]]


class UberAgentError(CollectorError):
    """Domain error mapped cleanly to HTTP responses in FastAPI routes."""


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


def _prune_uploads_dir(
    uploads_dir: Path,
    incoming_bytes: int,
    *,
    max_files: int = MAX_UPLOADS_FILES,
    max_total_bytes: int = MAX_UPLOADS_TOTAL_BYTES,
) -> None:
    """Make room for an upload using the oldest inspectable regular files first."""
    if uploads_dir.is_symlink():
        raise UberAgentError(500, "Upload storage directory is a symbolic link.")
    try:
        children = list(uploads_dir.iterdir())
    except FileNotFoundError:
        return

    entries: list[tuple[int, Path, int]] = []
    for child in children:
        try:
            info = child.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            entries.append((info.st_mtime_ns, child, info.st_size))

    file_count = len(entries) + 1
    total_bytes = sum(size for _, _, size in entries) + incoming_bytes
    for _, child, size in sorted(entries):
        if file_count <= max_files and total_bytes <= max_total_bytes:
            break
        try:
            child.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Failed to evict Uber Agent upload %s: %s", child, exc)
            continue
        file_count -= 1
        total_bytes -= size

    if file_count > max_files or total_bytes > max_total_bytes:
        raise UberAgentError(507, "Unable to free enough upload storage.")


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    """Atomically persist bytes to path with strict permissions, rejecting symlinks."""
    if path.parent.is_symlink() or path.is_symlink():
        raise UberAgentError(400, "Symlinks are not permitted in Uber Agent storage.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except Exception:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise
        with handle:
            handle.write(data)
        os.chmod(tmp_path, mode)
        if path.is_symlink():
            raise UberAgentError(400, "Symlinks are not permitted in Uber Agent storage.")
        os.replace(tmp_path, path)
    finally:
        with contextlib.suppress(FileNotFoundError, OSError):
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


async def run_agy_subprocess_stream(
    argv: list[str],
    stop_event: asyncio.Event,
    *,
    on_process: Callable[[asyncio.subprocess.Process | None], None],
) -> AsyncIterator[str]:
    """Execute agy asynchronously via create_subprocess_exec and stream NDJSON lines."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    on_process(proc)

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
        on_process(None)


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
