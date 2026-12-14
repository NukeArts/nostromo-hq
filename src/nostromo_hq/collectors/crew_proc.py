"""Linux /proc crew process discovery and PID liveness checks."""

from __future__ import annotations

import logging
import shlex
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from nostromo_hq.collectors.crew_parsing import (
    _format_mtime_iso,
    _normalize_source,
    _now_iso,
    _parse_optional_str,
    _parse_port,
    _parse_positive_int,
)
from nostromo_hq.models import CrewRunInfo, CrewSource, CrewStageStep

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _ParsedCrewProcArgs:
    project_name: str | None = None
    ticket_key: str | None = None
    crew_id: str | None = None
    source: CrewSource = "cli"
    ui_port: int | None = None
    max_cycles: int = 3
    skip_ui: bool = False
    is_research: bool = False


def _get_crew_os() -> ModuleType:
    import nostromo_hq.collectors.crew as _crew

    return _crew.os


def _parse_proc_stat_state(stat_text: str) -> str | None:
    """Extract the single-character process state from /proc/<pid>/stat."""
    rparen = stat_text.rfind(")")
    if rparen == -1:
        return None
    rest = stat_text[rparen + 1 :].strip().split()
    return rest[0] if rest else None


def _find_crew_argv_index(argv: list[str]) -> int:
    """Return index of nostromo-crew token before any -c/-e inline-code flag, or -1."""
    for idx, token in enumerate(argv):
        if token in {"-c", "-e"}:
            return -1
        if token and Path(token).name == "nostromo-crew":
            return idx
    return -1


def _argv_is_nostromo_crew(argv: list[str]) -> bool:
    """Return True if argv invokes the nostromo-crew executable/script (not inline code)."""
    return _find_crew_argv_index(argv) != -1


def _read_proc_cmdline(proc_pid_dir: Path) -> list[str] | None:
    """Read and split /proc/<pid>/cmdline into argv tokens, or None if unreadable."""
    cmdline_path = proc_pid_dir / "cmdline"
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return None
    if not raw:
        return []
    return [chunk.decode("utf-8", errors="replace") for chunk in raw.split(b"\x00") if chunk]


def _is_crew_pid_alive(pid: int | None, *, proc_root: Path) -> bool:
    """Verify PID is alive, not a zombie, and not recycled by an unrelated process."""
    if pid is None or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False

    try:
        _get_crew_os().kill(pid, 0)
    except PermissionError:
        pass
    except (ProcessLookupError, ValueError, OSError):
        return False

    proc_pid_dir = proc_root / str(pid)
    if proc_pid_dir.is_dir():
        stat_path = proc_pid_dir / "stat"
        try:
            stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            stat_text = ""
        if stat_text and _parse_proc_stat_state(stat_text) in {"Z", "X"}:
            return False

        argv = _read_proc_cmdline(proc_pid_dir)
        if argv and not _argv_is_nostromo_crew(argv):
            return False

    return True


def _infer_project_from_worktree(worktree: str | None) -> str | None:
    """Infer project basename from a .../nostromo-worktrees/<project>/<ticket> path."""
    if not worktree:
        return None
    parts = Path(worktree).parts
    if len(parts) >= 2 and parts[-2] not in {"", "/", "."}:
        return parts[-2]
    return None


def _extract_flag_value(args: list[str], idx: int, flag: str) -> tuple[str | None, int]:
    """Match ``--flag val`` or ``--flag=val`` at args[idx], returning (value, next_index)."""
    tok = args[idx]
    if tok == flag and idx + 1 < len(args):
        return args[idx + 1], idx + 2
    prefix = f"{flag}="
    if tok.startswith(prefix):
        return tok[len(prefix) :], idx + 1
    return None, idx


def _parse_int_port(raw: str) -> int | None:
    try:
        return _parse_port(int(raw))
    except ValueError:
        return None


def _parse_int_cycles(raw: str, current: int) -> int:
    try:
        parsed = _parse_positive_int(int(raw))
    except ValueError:
        return current
    return parsed if parsed is not None else current


def _parse_crew_proc_args(args: list[str]) -> _ParsedCrewProcArgs:
    """Extract nostromo-crew CLI flags and positional project name from argv."""
    parsed = _ParsedCrewProcArgs()
    idx = 0
    while idx < len(args):
        tok = args[idx]
        if tok == "--research":
            parsed.is_research = True
            idx += 1
            continue
        if tok == "--skip-ui":
            parsed.skip_ui = True
            idx += 1
            continue

        val, next_idx = _extract_flag_value(args, idx, "--ticket")
        if val is not None:
            parsed.ticket_key = _parse_optional_str(val)
            idx = next_idx
            continue
        val, next_idx = _extract_flag_value(args, idx, "--crew-id")
        if val is not None:
            parsed.crew_id = _parse_optional_str(val)
            idx = next_idx
            continue
        val, next_idx = _extract_flag_value(args, idx, "--source")
        if val is not None:
            parsed.source = _normalize_source(val)
            idx = next_idx
            continue
        val, next_idx = _extract_flag_value(args, idx, "--ui-port")
        if val is not None:
            parsed.ui_port = _parse_int_port(val)
            idx = next_idx
            continue
        val, next_idx = _extract_flag_value(args, idx, "--max-cycles")
        if val is not None:
            parsed.max_cycles = _parse_int_cycles(val, parsed.max_cycles)
            idx = next_idx
            continue

        if not tok.startswith("-") and parsed.project_name is None:
            candidate = Path(tok).name.strip()
            if candidate and candidate not in {".", ".."}:
                parsed.project_name = candidate
        idx += 1
    return parsed


def _inspect_proc_entry(entry: Path) -> tuple[bool, int, CrewRunInfo] | None:
    """Inspect one /proc/<pid> directory and return (is_wrapper, pid, CrewRunInfo) if a crew."""
    if not entry.name.isdigit():
        return None
    pid = int(entry.name)
    if pid <= 0:
        return None

    stat_path = entry / "stat"
    if stat_path.is_file():
        stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
        if _parse_proc_stat_state(stat_text) in {"Z", "X"}:
            return None

    argv = _read_proc_cmdline(entry)
    if not argv:
        return None
    crew_idx = _find_crew_argv_index(argv)
    if crew_idx == -1:
        return None

    parsed = _parse_crew_proc_args(argv[crew_idx + 1 :])
    if not parsed.ticket_key or parsed.ticket_key.startswith("-"):
        return None

    try:
        started_at = _format_mtime_iso(entry.stat().st_mtime)
    except OSError:
        started_at = _now_iso()

    if parsed.is_research:
        project_name = "research"
        max_cycles = 1
        ui_port = None
        skip_ui = False
        current_stage: str | None = "RESEARCH"
        active_roles = ["boss"]
        stage_started_at: str | None = started_at
        stage_history = [
            CrewStageStep(
                stage="RESEARCH",
                role="boss",
                step="boss",
                status="running",
                started_at=started_at,
            )
        ]
    else:
        project_name = parsed.project_name or "unknown"
        max_cycles = parsed.max_cycles
        ui_port = parsed.ui_port
        skip_ui = parsed.skip_ui
        current_stage = None
        active_roles = []
        stage_started_at = None
        stage_history = []

    is_wrapper = Path(argv[0]).name == "uv"
    info = CrewRunInfo(
        ticket_id=None,
        ticket_key=parsed.ticket_key,
        project=project_name,
        status="running",
        pid=pid,
        started_at=started_at,
        skip_ui=skip_ui,
        command=shlex.join(argv),
        max_cycles=max_cycles,
        active_roles=active_roles,
        current_stage=current_stage,
        stage_started_at=stage_started_at,
        stage_history=stage_history,
        crew_id=parsed.crew_id,
        source=parsed.source,
        ui_port=ui_port,
    )
    return is_wrapper, pid, info


def _scan_proc_for_crews(proc_root: Path) -> list[CrewRunInfo]:
    """Read-only /proc/<pid>/cmdline scan for live nostromo-crew processes missing state files."""
    if not proc_root.is_dir():
        return []

    try:
        entries = list(proc_root.iterdir())
    except OSError as exc:
        logger.warning("Failed to list %s for crew fallback scan: %s", proc_root, exc)
        return []

    by_ticket: dict[str, tuple[bool, int, CrewRunInfo]] = {}
    for entry in entries:
        try:
            inspected = _inspect_proc_entry(entry)
        except OSError:
            continue
        if inspected is None:
            continue
        is_wrapper, pid, info = inspected
        norm_key = info.ticket_key.upper()
        existing = by_ticket.get(norm_key)
        # Prefer actual python/crew process over uv wrapper; otherwise higher PID.
        if (
            existing is None
            or (existing[0] and not is_wrapper)
            or (existing[0] == is_wrapper and pid > existing[1])
        ):
            by_ticket[norm_key] = (is_wrapper, pid, info)

    return [item[2] for item in by_ticket.values()]
