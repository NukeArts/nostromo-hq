"""Process tree inspection, standalone agent detection, and transcript tickers."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PYTEST_EXECUTABLES = frozenset({"pytest", "py.test"})
_TICKET_KEY_RE = re.compile(r"Tracked Ticket:\s*`?(TKT-\d+)`?", re.IGNORECASE)
_CHROMIUM_TYPE_RE = re.compile(r"--type=([a-z0-9_-]+)", re.IGNORECASE)
_DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity-cli" / "brain"
_TRANSCRIPT_MAX_AGE_SECONDS = 15 * 60
_TRANSCRIPT_HEAD_BYTES = 2560
_TRANSCRIPT_TAIL_BYTES = 16384
_MAX_TICKER_CHARS = 110
_SERVICE_KEYWORDS = (
    "nostromo-hq",
    "nostromo_hq",
    "nostromo-tickets",
    "nostromo_tickets",
    "yt-debloat",
    "yt_debloat",
    "uvicorn",
    "gunicorn",
    "host-pulse",
    "nostromo-autopilot",
)

# Standalone agents launched outside the 2-slot nostromo-crew pipeline.
_STANDALONE_AGENT_DEFS: tuple[tuple[str, str, str], ...] = (
    ("nostromo-security-audit", "security-auditor", "Security Auditor"),
    ("nostromo-refactor-audit", "refactor-auditor", "Refactor Auditor"),
    ("nostromo-design-checkup", "design-checkup", "Design Checkup"),
)


def _tokenize_command(command: str) -> list[str]:
    """Split a process command line safely with shlex fallback."""
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _match_standalone_agent(command: str) -> tuple[str, str, str] | None:
    """Return (cli_name, agent_type, agent_label) if command runs a standalone agent CLI."""
    tokens = _tokenize_command(command)
    if not tokens:
        return None
    for token in tokens[:4]:
        base = Path(token).name.lower()
        for cli_name, agent_type, agent_label in _STANDALONE_AGENT_DEFS:
            if base == cli_name:
                return cli_name, agent_type, agent_label
    return None


def _extract_standalone_project(command: str, cli_name: str, workspace_dir: Path | None) -> str:
    """Extract the target project name from a standalone agent CLI command line."""
    tokens = _tokenize_command(command)
    cli_idx = -1
    for idx, token in enumerate(tokens):
        if Path(token).name.lower() == cli_name:
            cli_idx = idx
            break
    args = tokens[cli_idx + 1 :] if cli_idx >= 0 else tokens[1:]

    ws_resolved: Path | None = None
    if workspace_dir is not None:
        try:
            ws_resolved = workspace_dir.expanduser().resolve()
        except OSError:
            ws_resolved = None

    skip_next = False
    positional: list[str] = []
    for idx, tok in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if tok in {"--project", "-p"} and idx + 1 < len(args):
            return Path(args[idx + 1]).name
        if tok.startswith("--project="):
            return Path(tok.split("=", 1)[1]).name
        if tok in {
            "--model",
            "--timeout",
            "--output",
            "--scope",
            "--max-tickets",
            "--min-severity",
        }:
            skip_next = True
            continue
        if tok.startswith("-"):
            continue
        positional.append(tok)

    for candidate in positional:
        if ws_resolved is not None:
            try:
                resolved = Path(candidate).expanduser().resolve()
                if resolved.is_relative_to(ws_resolved) and resolved != ws_resolved:
                    return resolved.relative_to(ws_resolved).parts[0]
            except OSError:
                pass
        name = Path(candidate.rstrip("/")).name
        if name and name not in {".", ".."}:
            return name
    return ""


def detect_standalone_agent_roots(
    procs: dict[int, dict[str, Any]],
    workspace_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Detect top-level standalone agent root processes from a process-tree snapshot."""
    matched: dict[int, tuple[str, str, str, str]] = {}
    for pid, info in procs.items():
        args = str(info.get("args") or "")
        hit = _match_standalone_agent(args)
        if hit is None:
            continue
        cli_name, agent_type, agent_label = hit
        project = _extract_standalone_project(args, cli_name, workspace_dir)
        matched[pid] = (cli_name, agent_type, agent_label, project)

    # Keep only outermost root PIDs (ignore child wrappers whose parent also matched).
    roots: list[dict[str, Any]] = []
    for pid in sorted(matched):
        parent_pid = int(procs[pid].get("ppid") or 0)
        if parent_pid in matched:
            continue
        cli_name, agent_type, agent_label, project = matched[pid]
        args = str(procs[pid].get("args") or "")
        roots.append(
            {
                "pid": pid,
                "cli_name": cli_name,
                "agent_type": agent_type,
                "agent_label": agent_label,
                "project": project,
                "args": args,
            }
        )
    return roots


def _read_host_memory_total_mib(meminfo_path: Path | None = None) -> float | None:
    """Read MemTotal in MiB from /proc/meminfo."""
    path = meminfo_path or Path("/proc/meminfo")
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2:
                    return round(int(parts[1]) / 1024.0, 1)
    except (OSError, ValueError):
        return None
    return None


def _trim_single_sentence(text: str, max_chars: int = _MAX_TICKER_CHARS) -> str | None:
    """Trim thinking/reasoning text into a clean 1-line single-sentence ticker <= max_chars."""
    cleaned = " ".join(text.replace("\r", " ").replace("\n", " ").split()).strip()
    if not cleaned:
        return None
    # Prefer the first sentence when short and natural
    for sep in (". ", "! ", "? "):
        idx = cleaned.find(sep)
        if 18 <= idx <= max_chars:
            cleaned = cleaned[: idx + 1].strip()
            break
    if len(cleaned) > max_chars:
        return cleaned[: max_chars - 1].rstrip() + "…"
    return cleaned


def _parse_transcript_ticker(
    path: Path,
) -> tuple[str, str | None, str | None, str | None] | None:
    """Extract (ticket_key, ticker, action, updated_at) from a transcript.jsonl."""
    try:
        with path.open("rb") as fh:
            head_bytes = fh.read(_TRANSCRIPT_HEAD_BYTES)
            head_text = head_bytes.decode("utf-8", errors="replace")
            match = _TICKET_KEY_RE.search(head_text)
            if not match:
                return None
            ticket_key = match.group(1).upper()

            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - _TRANSCRIPT_TAIL_BYTES))
            tail_text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None

    ticker: str | None = None
    action: str | None = None
    updated_at: str | None = None

    for raw_line in reversed(tail_text.splitlines()):
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") != "PLANNER_RESPONSE":
            continue

        updated_at = str(obj.get("created_at") or "").strip() or None
        tool_calls = obj.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            last_tc = tool_calls[-1]
            if isinstance(last_tc, dict):
                args = last_tc.get("arguments") or last_tc.get("args") or {}
                if isinstance(args, dict):
                    summary = args.get("toolSummary") or args.get("Path") or args.get("CommandLine")
                    if isinstance(summary, str) and summary.strip():
                        action = _trim_single_sentence(
                            Path(summary).name
                            if "/" in summary and " " not in summary
                            else summary,
                            48,
                        )
                if not action:
                    name = str(last_tc.get("name") or last_tc.get("tool") or "").strip()
                    if name:
                        action = name

        thinking = obj.get("thinking")
        if isinstance(thinking, str) and thinking.strip():
            ticker = _trim_single_sentence(thinking)
        elif action:
            ticker = action
        else:
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                ticker = _trim_single_sentence(content)

        if ticker or action:
            return ticket_key, ticker, action, updated_at

    return None


def collect_transcript_tickers(
    *,
    brain_dir: Path | None = None,
    now_ts: float | None = None,
    max_age_seconds: int = _TRANSCRIPT_MAX_AGE_SECONDS,
) -> dict[str, tuple[str | None, str | None, str | None]]:
    """Scan recently modified transcript.jsonl files and map ticket_key -> (ticker, action, ts)."""
    root = (brain_dir or _DEFAULT_BRAIN_DIR).expanduser()
    if not root.is_dir():
        return {}

    ref_ts = now_ts if now_ts is not None else datetime.now(tz=UTC).timestamp()
    candidates: list[tuple[float, Path]] = []
    try:
        for child in root.iterdir():
            if not child.is_dir():
                continue
            transcript = child / ".system_generated" / "logs" / "transcript.jsonl"
            try:
                st = transcript.stat()
            except OSError:
                continue
            if ref_ts - st.st_mtime <= max_age_seconds:
                candidates.append((st.st_mtime, transcript))
    except OSError:
        return {}

    # Newest first so each ticket gets its most recent active agent transcript
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    result: dict[str, tuple[str | None, str | None, str | None]] = {}
    for _, path in candidates:
        parsed = _parse_transcript_ticker(path)
        if parsed is None:
            continue
        ticket_key, ticker, action, updated_at = parsed
        if ticket_key not in result:
            result[ticket_key] = (ticker, action, updated_at)
    return result


def _parse_process_tree_ps(stdout: str) -> dict[int, dict[str, Any]]:
    """Parse `ps -u <user> -o pid=,ppid=,pcpu=,pmem=,rss=,comm=,args=` rows by PID."""
    procs: dict[int, dict[str, Any]] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        pid_s, ppid_s, pcpu_s, pmem_s, rss_s, comm, args = parts
        try:
            pid = int(pid_s)
            ppid = int(ppid_s)
            cpu = float(pcpu_s)
            mem = float(pmem_s)
            rss_kb = int(rss_s)
        except ValueError:
            continue
        procs[pid] = {
            "pid": pid,
            "ppid": ppid,
            "cpu": cpu,
            "mem": mem,
            "rss_kb": max(0, rss_kb),
            "comm": comm,
            "args": args,
        }
    return procs


def _collect_subtree_pids(root_pid: int, children_map: dict[int, list[int]]) -> set[int]:
    """Collect root_pid and all descendant PIDs without cycles or duplicates."""
    visited: set[int] = set()
    stack = [root_pid]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        for child_pid in children_map.get(current, ()):
            if child_pid not in visited:
                stack.append(child_pid)
    return visited


_PROC_CPU_LOCK = threading.Lock()
_PREV_PROC_CPU: dict[tuple[int, int], tuple[float, float, float]] = {}


def _read_proc_uptime_sec(proc_root: Path) -> float | None:
    """Read system uptime in seconds from <proc_root>/uptime when available."""
    try:
        raw = (proc_root / "uptime").read_text(encoding="utf-8", errors="replace").split()
        if raw:
            val = float(raw[0])
            if val > 0:
                return val
    except (OSError, ValueError):
        return None
    return None


def _read_proc_tree(
    proc_root: Path,
    target_uid: int | None,
    host_total_kb: int | None,
    *,
    now_mono: float | None = None,
    use_delta_cache: bool | None = None,
) -> dict[int, dict[str, Any]]:
    """Read user process tree directly from /proc without spawning a subprocess."""
    procs: dict[int, dict[str, Any]] = {}
    if not proc_root.is_dir():
        return procs

    page_size_kb = max(1, os.sysconf("SC_PAGE_SIZE") // 1024) if hasattr(os, "sysconf") else 4
    clk_tck = float(max(1, os.sysconf("SC_CLK_TCK"))) if hasattr(os, "sysconf") else 100.0
    uptime_sec = _read_proc_uptime_sec(proc_root)
    sample_mono = float(now_mono) if now_mono is not None else time.monotonic()
    track_deltas = (
        bool(use_delta_cache) if use_delta_cache is not None else (proc_root == Path("/proc"))
    )

    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return procs

    seen_keys: set[tuple[int, int]] = set()
    raw_samples: list[tuple[int, int, float, int, int, str, str]] = []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            if target_uid is not None and entry.stat().st_uid != target_uid:
                continue
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            lparen = stat_text.find("(")
            if lparen == -1 or rparen == -1 or rparen <= lparen:
                continue
            comm = stat_text[lparen + 1 : rparen]
            fields = stat_text[rparen + 2 :].split()
            if len(fields) < 22:
                continue
            ppid = int(fields[1])
            utime_ticks = max(0, int(fields[11]))
            stime_ticks = max(0, int(fields[12]))
            starttime_ticks = max(0, int(fields[19]))
            rss_pages = max(0, int(fields[21]))
            rss_kb = rss_pages * page_size_kb
            cpu_sec = (utime_ticks + stime_ticks) / clk_tck

            raw_cmd = (entry / "cmdline").read_bytes()
            args = (
                " ".join(
                    chunk.decode("utf-8", errors="replace")
                    for chunk in raw_cmd.split(b"\x00")
                    if chunk
                )
                or comm
            )
            raw_samples.append((pid, ppid, cpu_sec, starttime_ticks, rss_kb, comm, args))
        except (OSError, ValueError):
            continue

    with _PROC_CPU_LOCK:
        for pid, ppid, cpu_sec, starttime_ticks, rss_kb, comm, args in raw_samples:
            key = (pid, starttime_ticks)
            seen_keys.add(key)
            cpu_pct = 0.0

            if track_deltas and key in _PREV_PROC_CPU:
                prev_mono, prev_cpu_sec, prev_pct = _PREV_PROC_CPU[key]
                dt = sample_mono - prev_mono
                if dt >= 0.25:
                    delta_cpu = max(0.0, cpu_sec - prev_cpu_sec)
                    cpu_pct = min(600.0, (delta_cpu / dt) * 100.0)
                    _PREV_PROC_CPU[key] = (sample_mono, cpu_sec, cpu_pct)
                else:
                    cpu_pct = prev_pct
            else:
                if uptime_sec is not None and starttime_ticks > 0:
                    age_sec = max(0.5, uptime_sec - (starttime_ticks / clk_tck))
                    cpu_pct = min(600.0, (cpu_sec / age_sec) * 100.0)
                if track_deltas:
                    _PREV_PROC_CPU[key] = (sample_mono, cpu_sec, cpu_pct)

            mem_pct = (
                round((rss_kb / host_total_kb) * 100.0, 2)
                if host_total_kb and host_total_kb > 0
                else 0.0
            )
            procs[pid] = {
                "pid": pid,
                "ppid": ppid,
                "cpu": round(cpu_pct, 1),
                "mem": mem_pct,
                "rss_kb": rss_kb,
                "comm": comm,
                "args": args,
            }

        if track_deltas and len(_PREV_PROC_CPU) > len(seen_keys) + 64:
            for stale_key in list(_PREV_PROC_CPU):
                if stale_key not in seen_keys:
                    del _PREV_PROC_CPU[stale_key]

    return procs


def _resolve_target_uid(username: str) -> int | None:
    """Resolve POSIX UID for username (returns None when unavailable)."""
    try:
        import pwd

        return pwd.getpwnam(username).pw_uid
    except (KeyError, ImportError):
        return None
