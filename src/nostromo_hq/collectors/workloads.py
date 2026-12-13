"""Collector 4: Active agent workloads (pytest, chromium, rootless podman)."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import subprocess
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentResourceUsage,
    CollectorStatus,
    ContainerWorkload,
    CrewRunInfo,
    ProcessWorkload,
    WorkloadsPayload,
)

logger = logging.getLogger(__name__)

_EXCLUDED_EXECUTABLES = frozenset(
    {"ps", "grep", "egrep", "fgrep", "rg", "pgrep", "sh", "bash", "dash", "zsh"}
)
_SELF_EXECUTABLES = frozenset({"nostromo-hq", "nostromo_hq"})
_CHROMIUM_EXECUTABLES = frozenset(
    {
        "chromium",
        "chromium-browser",
        "chrome",
        "google-chrome",
        "chrome-headless-shell",
        "headless_shell",
    }
)
_CHROMIUM_HELPER_TYPES = frozenset(
    {
        "zygote",
        "gpu-process",
        "renderer",
        "utility",
        "broker",
        "crashpad-handler",
        "ppapi",
        "audio",
        "network",
        "storage",
    }
)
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
    ("nostromo-design-checkup", "design-checkup", "Design Checkup"),
)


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
        if tok in {"--model", "--timeout", "--output"}:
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


def _tokenize_command(command: str) -> list[str]:
    """Tokenize a process command line safely."""
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _is_nostromo_hq_process(tokens: list[str]) -> bool:
    """Return True when the command line runs nostromo-hq itself."""
    if not tokens:
        return False

    first_base = Path(tokens[0]).name.lower()
    if first_base in _SELF_EXECUTABLES:
        return True

    for idx, token in enumerate(tokens):
        if idx == 0:
            continue
        lowered = token.lower()
        base = Path(token).name.lower()
        prev = Path(tokens[idx - 1]).name.lower()

        if base in _SELF_EXECUTABLES and (
            prev == "-m"
            or prev.startswith("python")
            or prev in {"uv", "run", "env", "timeout"}
            or (first_base.startswith("python") and all(t.startswith("-") for t in tokens[1:idx]))
        ):
            return True

        if lowered.startswith(("nostromo_hq.", "nostromo_hq:")) and any(
            Path(earlier).name.lower() in {"uvicorn", "gunicorn"} for earlier in tokens[:idx]
        ):
            return True

    return False


def _classify_process(pid: int, command: str) -> Literal["pytest", "chromium"] | None:
    """Classify a process command line as pytest, chromium, or None."""
    if pid == os.getpid():
        return None

    stripped = command.strip()
    if not stripped:
        return None

    tokens = _tokenize_command(stripped)
    if not tokens:
        return None

    if _is_nostromo_hq_process(tokens):
        return None

    first_base = Path(tokens[0]).name.lower()
    if first_base in _EXCLUDED_EXECUTABLES:
        return None

    # Check for pytest execution (direct executable, python -m pytest, or uv run pytest).
    if first_base in _PYTEST_EXECUTABLES:
        return "pytest"
    for idx, token in enumerate(tokens):
        base = Path(token).name.lower()
        if base in _PYTEST_EXECUTABLES and idx > 0:
            prev = Path(tokens[idx - 1]).name.lower()
            if prev == "-m" or prev.startswith("python") or prev in {"uv", "run", "env", "timeout"}:
                return "pytest"

    # Check for Chromium / headless Chrome binaries.
    if first_base in _CHROMIUM_EXECUTABLES or "chromium" in first_base:
        return "chromium"
    if first_base in {"env", "xvfb-run", "timeout"} and len(tokens) > 1:
        for token in tokens[1:4]:
            if token.startswith("-"):
                continue
            base = Path(token).name.lower()
            if base in _CHROMIUM_EXECUTABLES or "chromium" in base:
                return "chromium"

    return None


def _is_chromium_helper_command(command: str) -> bool:
    """Return True when command is an internal Chromium helper process (--type=...)."""
    match = _CHROMIUM_TYPE_RE.search(command)
    if not match:
        return False
    return match.group(1).lower() in _CHROMIUM_HELPER_TYPES


def summarize_workload_command(category: Literal["pytest", "chromium"], command: str) -> str:
    """Format a noisy CLI command into a crisp 1-line human-readable label."""
    stripped = command.strip()
    if not stripped:
        return category

    if category == "chromium":
        lowered = stripped.lower()
        is_playwright = "ms-playwright" in lowered or "playwright" in lowered
        is_headless = (
            "--headless" in lowered
            or "chrome-headless-shell" in lowered
            or "headless_shell" in lowered
        )
        if is_playwright and is_headless:
            return "Playwright Headless Chromium"
        if is_playwright:
            return "Playwright Chromium"
        if is_headless:
            return "Chromium Headless"
        return "Chromium"

    # pytest summary: strip virtualenv / absolute interpreter paths, keep target + flags
    tokens = _tokenize_command(stripped)
    pytest_idx = -1
    for idx, tok in enumerate(tokens):
        if Path(tok).name.lower() in _PYTEST_EXECUTABLES:
            pytest_idx = idx
            break
    if pytest_idx == -1:
        return "pytest"
    tail_tokens = tokens[pytest_idx + 1 :]
    cleaned_args: list[str] = []
    for tok in tail_tokens:
        if len(cleaned_args) >= 4:
            break
        if "/" in tok and not tok.startswith("-"):
            parts = Path(tok).parts
            if "tests" in parts:
                tests_pos = parts.index("tests")
                cleaned_args.append("/".join(parts[tests_pos:]))
            else:
                cleaned_args.append(Path(tok).name)
        else:
            cleaned_args.append(tok)
    summary = "pytest" if not cleaned_args else f"pytest {' '.join(cleaned_args)}"
    if len(summary) > 84:
        return summary[:83].rstrip() + "…"
    return summary


def _collapse_chromium_helpers(workloads: list[ProcessWorkload]) -> list[ProcessWorkload]:
    """Collapse Chromium helper processes (--type=zygote/gpu/renderer/...) into parent browser."""
    non_chromium: list[ProcessWorkload] = []
    main_browsers: list[ProcessWorkload] = []
    helpers: list[ProcessWorkload] = []

    for item in workloads:
        if item.category != "chromium":
            non_chromium.append(item)
        elif _is_chromium_helper_command(item.command):
            helpers.append(item)
        else:
            main_browsers.append(item)

    if not helpers:
        return workloads

    if main_browsers:
        # Attach helpers to matching Playwright vs system browser main entry (or first main browser)
        for helper in helpers:
            helper_pw = "playwright" in helper.command.lower()
            target = next(
                (b for b in main_browsers if ("playwright" in b.command.lower()) == helper_pw),
                main_browsers[0],
            )
            target.process_count += 1
            target.cpu_percent = round(target.cpu_percent + helper.cpu_percent, 1)
            target.mem_percent = round(target.mem_percent + helper.mem_percent, 1)
            target.elapsed_seconds = max(target.elapsed_seconds, helper.elapsed_seconds)
        for browser in main_browsers:
            base_label = summarize_workload_command("chromium", browser.command)
            if browser.process_count > 1:
                browser.display_label = f"{base_label} ({browser.process_count} procs)"
            else:
                browser.display_label = base_label
        combined = non_chromium + main_browsers
    else:
        # Only helper processes observed; collapse them into a single representative entry
        first = helpers[0]
        base_label = summarize_workload_command("chromium", first.command)
        count = len(helpers)
        grouped = ProcessWorkload(
            pid=first.pid,
            category="chromium",
            command=first.command,
            elapsed_seconds=max(h.elapsed_seconds for h in helpers),
            cpu_percent=round(sum(h.cpu_percent for h in helpers), 1),
            mem_percent=round(sum(h.mem_percent for h in helpers), 1),
            display_label=f"{base_label} ({count} procs)" if count > 1 else base_label,
            process_count=count,
        )
        combined = non_chromium + [grouped]

    combined.sort(key=lambda item: (item.category, item.pid))
    return combined


def _collect_processes(
    user: str,
    timeout: float,
) -> tuple[list[ProcessWorkload], CollectorStatus, str | None]:
    """Inspect active pytest and chromium processes owned by user via ps."""
    try:
        completed = subprocess.run(
            ["ps", "-u", user, "-o", "pid=,etimes=,pcpu=,pmem=,args="],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"ps timed out after {timeout:.1f}s"
        logger.warning("%s", message)
        return [], "unavailable", message
    except OSError as exc:
        message = f"Failed to execute ps: {exc}"
        logger.warning("%s", message)
        return [], "unavailable", message

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        if completed.returncode == 1 and not stderr:
            # procps exits with status 1 and empty stderr when user has zero processes.
            return [], "ok", None
        message = f"ps exited with code {completed.returncode}: {stderr or 'unknown error'}"
        logger.warning("%s", message)
        return [], "unavailable", message

    workloads: list[ProcessWorkload] = []
    for raw_line in completed.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        pid_str, etimes_str, pcpu_str, pmem_str, command = parts
        try:
            pid = int(pid_str)
            elapsed_seconds = max(0, int(etimes_str))
            cpu_percent = float(pcpu_str)
            mem_percent = float(pmem_str)
        except ValueError:
            continue

        category = _classify_process(pid, command)
        if category is None:
            continue

        workloads.append(
            ProcessWorkload(
                pid=pid,
                category=category,
                command=command,
                elapsed_seconds=elapsed_seconds,
                cpu_percent=cpu_percent,
                mem_percent=mem_percent,
                display_label=summarize_workload_command(category, command),
                process_count=1,
            )
        )

    workloads = _collapse_chromium_helpers(workloads)
    workloads.sort(key=lambda item: (item.category, item.pid))
    return workloads, "ok", None


def _format_podman_created(item: dict[str, Any]) -> str:
    """Normalize Podman CreatedAt / Created fields to a display string."""
    created_at = item.get("CreatedAt") or item.get("created_at")
    if created_at:
        return str(created_at)

    created = item.get("Created") or item.get("created")
    if isinstance(created, (int, float)):
        return datetime.fromtimestamp(created, tz=UTC).isoformat()
    if created:
        return str(created)
    return ""


def _parse_podman_names(raw_names: Any) -> list[str]:
    """Normalize Podman Names field to a list of strings."""
    if isinstance(raw_names, list):
        return [str(name) for name in raw_names if name]
    if isinstance(raw_names, str) and raw_names.strip():
        return [raw_names.strip()]
    return []


def _collect_podman_containers(
    timeout: float,
) -> tuple[list[ContainerWorkload], CollectorStatus, str | None]:
    """Inspect active rootless Podman containers using podman ps --format json."""
    try:
        completed = subprocess.run(
            ["podman", "ps", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"podman ps timed out after {timeout:.1f}s"
        logger.warning("%s", message)
        return [], "unavailable", message
    except OSError as exc:
        message = f"Failed to execute podman: {exc}"
        logger.warning("%s", message)
        return [], "unavailable", message

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        message = f"podman ps exited with code {completed.returncode}: {stderr or 'unknown error'}"
        logger.warning("%s", message)
        return [], "unavailable", message

    stdout = completed.stdout.strip()
    if not stdout or stdout == "null":
        return [], "ok", None

    try:
        raw_items = json.loads(stdout)
    except json.JSONDecodeError as exc:
        message = f"Invalid JSON output from podman ps: {exc}"
        logger.warning("%s", message)
        return [], "degraded", message

    if raw_items is None:
        return [], "ok", None
    if not isinstance(raw_items, list):
        message = "Unexpected JSON structure from podman ps (expected list)"
        logger.warning("%s", message)
        return [], "degraded", message

    containers: list[ContainerWorkload] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("Id") or item.get("ID") or item.get("id") or "")
        containers.append(
            ContainerWorkload(
                id=raw_id,
                names=_parse_podman_names(item.get("Names") or item.get("names")),
                image=str(item.get("Image") or item.get("image") or ""),
                status=str(item.get("Status") or item.get("status") or ""),
                state=str(item.get("State") or item.get("state") or ""),
                created=_format_podman_created(item),
            )
        )

    return containers, "ok", None


def collect_workloads(settings: DashboardSettings) -> WorkloadsPayload:
    """Collect active pytest/chromium processes and rootless podman containers."""
    processes, proc_status, proc_error = _collect_processes(
        settings.workload_user,
        settings.subprocess_timeout,
    )
    containers, podman_status, podman_error = _collect_podman_containers(
        settings.subprocess_timeout,
    )

    pytest_count = sum(1 for proc in processes if proc.category == "pytest")
    chromium_count = sum(1 for proc in processes if proc.category == "chromium")
    podman_count = len(containers)

    errors = [err for err in (proc_error, podman_error) if err]
    if proc_status == "ok" and podman_status == "ok":
        overall_status: CollectorStatus = "ok"
    elif proc_status != "ok" and podman_status != "ok":
        overall_status = "unavailable"
    else:
        overall_status = "degraded"

    return WorkloadsPayload(
        status=overall_status,
        error="; ".join(errors) if errors else None,
        user=settings.workload_user,
        pytest_count=pytest_count,
        chromium_count=chromium_count,
        podman_count=podman_count,
        processes_status=proc_status,
        processes_error=proc_error,
        podman_status=podman_status,
        podman_error=podman_error,
        processes=processes,
        containers=containers,
    )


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


def collect_agent_resources(
    settings: DashboardSettings,
    crew_runs: list[CrewRunInfo],
    *,
    brain_dir: Path | None = None,
    meminfo_path: Path | None = None,
    proc_root: Path | None = None,
    ps_stdout_override: str | None = None,
    now_ts: float | None = None,
) -> tuple[list[AgentResourceUsage], float | None]:
    """Roll up per-crew process-tree CPU/RAM, reasoning tickers, and Local Services & Hub."""
    host_total_mib = _read_host_memory_total_mib(meminfo_path)
    host_total_kb = int(host_total_mib * 1024) if host_total_mib else None

    if ps_stdout_override is not None:
        procs = _parse_process_tree_ps(ps_stdout_override)
    else:
        from nostromo_hq.collectors import crew as crew_collector

        resolved_proc_root = proc_root or crew_collector.DEFAULT_PROC_ROOT
        target_uid = (
            None
            if resolved_proc_root != Path("/proc")
            else _resolve_target_uid(settings.workload_user)
        )
        procs = _read_proc_tree(resolved_proc_root, target_uid, host_total_kb)

    if not procs:
        return [], host_total_mib

    children_map: dict[int, list[int]] = defaultdict(list)
    for pid, info in procs.items():
        children_map[info["ppid"]].append(pid)

    running_crews = [run for run in crew_runs if run.status == "running"]
    tickers = (
        collect_transcript_tickers(brain_dir=brain_dir, now_ts=now_ts) if running_crews else {}
    )

    claimed_pids: set[int] = set()
    resources: list[AgentResourceUsage] = []

    for run in running_crews:
        subtree_pids: set[int] = set()
        if run.pid is not None and run.pid in procs:
            subtree_pids = _collect_subtree_pids(run.pid, children_map)
        # Never double-count PIDs already attributed to another crew
        unique_pids = subtree_pids - claimed_pids
        claimed_pids.update(unique_pids)

        cpu_sum = 0.0
        rss_kb_sum = 0
        mem_sum = 0.0
        tags_found: set[str] = set()
        for pid in unique_pids:
            info = procs[pid]
            cpu_sum += info["cpu"]
            rss_kb_sum += info["rss_kb"]
            mem_sum += info["mem"]
            cat = _classify_process(pid, info["args"])
            if cat is not None:
                tags_found.add(cat)
            elif "podman" in info["comm"].lower():
                tags_found.add("podman")

        role_label = run.active_roles[0] if run.active_roles else None
        slot = run.crew_id or "Crew"
        stage_part = run.current_stage or (role_label or "Running")
        label = f"{slot} · {run.ticket_key} · {stage_part}"

        ticker, action, updated_at = tickers.get(run.ticket_key.upper(), (None, None, None))
        resources.append(
            AgentResourceUsage(
                group_key=f"crew:{run.ticket_key.upper()}",
                label=label,
                role=role_label,
                crew_id=run.crew_id,
                ticket_key=run.ticket_key,
                project=run.project,
                stage=run.current_stage,
                pid=run.pid,
                cpu_percent=round(cpu_sum, 1),
                rss_mib=round(rss_kb_sum / 1024.0, 1),
                mem_percent=round(mem_sum, 1),
                process_count=len(unique_pids),
                child_tags=sorted(tags_found),
                reasoning_ticker=ticker,
                current_action=action,
                reasoning_updated_at=updated_at,
            )
        )

    # Detect standalone agents (e.g. Security Auditor, Design Checkup) before Local Services & Hub
    for root in detect_standalone_agent_roots(procs, settings.workspace_dir):
        root_pid = int(root["pid"])
        if root_pid in claimed_pids:
            continue
        subtree_pids = _collect_subtree_pids(root_pid, children_map)
        unique_pids = subtree_pids - claimed_pids
        if not unique_pids:
            continue
        claimed_pids.update(unique_pids)

        cpu_sum = 0.0
        rss_kb_sum = 0
        mem_sum = 0.0
        tags_found: set[str] = set()
        for pid in unique_pids:
            info = procs[pid]
            cpu_sum += info["cpu"]
            rss_kb_sum += info["rss_kb"]
            mem_sum += info["mem"]
            cat = _classify_process(pid, info["args"])
            if cat is not None:
                tags_found.add(cat)
            elif "podman" in info["comm"].lower():
                tags_found.add("podman")
            else:
                comm_low = info["comm"].lower()
                args_low = info["args"].lower()
                if comm_low == "agy" or "/agy " in args_low or "antigravity" in args_low:
                    tags_found.add("agy")

        agent_type = str(root["agent_type"])
        agent_label = str(root["agent_label"])
        project_name = str(root["project"]) or None
        label = f"{agent_label} · {project_name}" if project_name else agent_label
        resources.append(
            AgentResourceUsage(
                group_key=f"standalone:{agent_type}:{project_name or root_pid}",
                label=label,
                role=f"standalone:{agent_type}",
                crew_id="Standalone",
                ticket_key=None,
                project=project_name,
                stage=agent_label,
                pid=root_pid,
                cpu_percent=round(cpu_sum, 1),
                rss_mib=round(rss_kb_sum / 1024.0, 1),
                mem_percent=round(mem_sum, 1),
                process_count=len(unique_pids),
                child_tags=sorted(tags_found),
            )
        )

    # Aggregate local host services (nostromo-hq, nostromo-tickets, yt-debloat, etc.)
    service_pids: set[int] = set()
    for pid, info in procs.items():
        if pid in claimed_pids:
            continue
        args_lower = info["args"].lower()
        if any(kw in args_lower for kw in _SERVICE_KEYWORDS):
            service_pids.add(pid)

    if service_pids:
        svc_cpu = sum(procs[p]["cpu"] for p in service_pids)
        svc_rss_kb = sum(procs[p]["rss_kb"] for p in service_pids)
        svc_mem = sum(procs[p]["mem"] for p in service_pids)
        resources.append(
            AgentResourceUsage(
                group_key="services:hub",
                label="Local Services & Hub",
                role="services",
                cpu_percent=round(svc_cpu, 1),
                rss_mib=round(svc_rss_kb / 1024.0, 1),
                mem_percent=round(svc_mem, 1),
                process_count=len(service_pids),
                child_tags=[],
            )
        )

    return resources, host_total_mib
