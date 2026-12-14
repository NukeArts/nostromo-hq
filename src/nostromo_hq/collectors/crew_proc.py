"""Linux /proc crew process discovery and PID liveness checks."""

from __future__ import annotations

import logging
import shlex
from dataclasses import dataclass
from pathlib import Path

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


def _get_crew_os():
    import nostromo_hq.collectors.crew as _crew

    return _crew.os


def _parse_proc_stat_state(stat_text: str) -> str | None:
    """Extract the single-character process state from /proc/<pid>/stat."""
    rparen = stat_text.rfind(")")
    if rparen == -1:
        return None
    rest = stat_text[rparen + 1 :].strip().split()
    if not rest:
        return None
    return rest[0]


def _argv_is_nostromo_crew(argv: list[str]) -> bool:
    """Return True if argv invokes the nostromo-crew executable/script (not inline code)."""
    for token in argv:
        if token in {"-c", "-e"}:
            break
        if not token:
            continue
        if Path(token).name == "nostromo-crew":
            return True
    return False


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
        if stat_text:
            proc_state = _parse_proc_stat_state(stat_text)
            if proc_state in {"Z", "X"}:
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


@dataclass
class _CrewArgs:
    """Options parsed from a nostromo-crew command line."""

    project_name: str | None = None
    ticket_key: str | None = None
    crew_id: str | None = None
    source: CrewSource = "cli"
    ui_port: int | None = None
    max_cycles: int = 3
    skip_ui: bool = False
    is_research: bool = False


def _int_or_none(raw: str) -> int | None:
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_crew_args(args: list[str]) -> _CrewArgs:
    """Parse nostromo-crew CLI arguments (tokens after the executable)."""
    out = _CrewArgs()
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--research":
            out.is_research = True
            i += 1
            continue
        if tok == "--skip-ui":
            out.skip_ui = True
            i += 1
            continue
        # Value options: "--opt value" or "--opt=value".
        opt, value, consumed = None, None, 1
        if tok in {"--ticket", "--crew-id", "--source", "--ui-port", "--max-cycles"}:
            if i + 1 < len(args):
                opt, value, consumed = tok, args[i + 1], 2
        elif tok.startswith(
            ("--ticket=", "--crew-id=", "--source=", "--ui-port=", "--max-cycles=")
        ):
            opt, value = tok.split("=", 1)
        if opt is not None and value is not None:
            if opt == "--ticket":
                out.ticket_key = _parse_optional_str(value)
            elif opt == "--crew-id":
                out.crew_id = _parse_optional_str(value)
            elif opt == "--source":
                out.source = _normalize_source(value)
            elif opt == "--ui-port":
                parsed = _int_or_none(value)
                out.ui_port = _parse_port(parsed) if parsed is not None else None
            else:
                parsed = _int_or_none(value)
                mc = _parse_positive_int(parsed) if parsed is not None else None
                if mc is not None:
                    out.max_cycles = mc
            i += consumed
            continue
        if not tok.startswith("-") and out.project_name is None:
            candidate_name = Path(tok).name.strip()
            if candidate_name and candidate_name not in {".", ".."}:
                out.project_name = candidate_name
        i += 1
    return out


def _find_crew_exe_index(argv: list[str]) -> int:
    """Index of the nostromo-crew executable in argv, or -1."""
    for idx, token in enumerate(argv):
        if token in {"-c", "-e"}:
            break
        if Path(token).name == "nostromo-crew":
            return idx
    return -1


def _build_proc_run_info(
    entry: Path, pid: int, argv: list[str], parsed: _CrewArgs, ticket_key: str
) -> CrewRunInfo:
    try:
        started_at = _format_mtime_iso(entry.stat().st_mtime)
    except OSError:
        started_at = _now_iso()

    project_name = parsed.project_name
    max_cycles = parsed.max_cycles
    ui_port = parsed.ui_port
    skip_ui = parsed.skip_ui
    is_research = parsed.is_research
    if is_research:
        project_name = "research"
        max_cycles = 1
        ui_port = None
        skip_ui = False

    stage_history = (
        [
            CrewStageStep(
                stage="RESEARCH",
                role="boss",
                step="boss",
                status="running",
                started_at=started_at,
            )
        ]
        if is_research
        else []
    )
    return CrewRunInfo(
        ticket_id=None,
        ticket_key=ticket_key,
        project=project_name or "unknown",
        status="running",
        pid=pid,
        started_at=started_at,
        skip_ui=skip_ui,
        command=shlex.join(argv),
        max_cycles=max_cycles,
        active_roles=["boss"] if is_research else [],
        current_stage="RESEARCH" if is_research else None,
        stage_started_at=started_at if is_research else None,
        stage_history=stage_history,
        crew_id=parsed.crew_id,
        source=parsed.source,
        ui_port=ui_port,
    )


def _scan_proc_for_crews(proc_root: Path) -> list[CrewRunInfo]:
    """Read-only /proc/<pid>/cmdline scan for live nostromo-crew processes missing state files."""
    if not proc_root.is_dir():
        return []

    by_ticket: dict[str, tuple[bool, int, CrewRunInfo]] = {}

    try:
        entries = list(proc_root.iterdir())
    except OSError as exc:
        logger.warning("Failed to list %s for crew fallback scan: %s", proc_root, exc)
        return []

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid <= 0:
            continue

        try:
            stat_path = entry / "stat"
            if stat_path.is_file():
                stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
                if _parse_proc_stat_state(stat_text) in {"Z", "X"}:
                    continue

            argv = _read_proc_cmdline(entry)
            if not argv or not _argv_is_nostromo_crew(argv):
                continue

            crew_idx = _find_crew_exe_index(argv)
            if crew_idx == -1:
                continue

            parsed = _parse_crew_args(argv[crew_idx + 1 :])
            ticket_key = parsed.ticket_key
            if not ticket_key or ticket_key.startswith("-"):
                continue

            info = _build_proc_run_info(entry, pid, argv, parsed, ticket_key)

            is_wrapper = Path(argv[0]).name == "uv"
            norm_key = ticket_key.upper()
            existing = by_ticket.get(norm_key)
            # Prefer actual python/crew process over uv wrapper; otherwise higher PID.
            if (
                existing is None
                or (existing[0] and not is_wrapper)
                or (existing[0] == is_wrapper and pid > existing[1])
            ):
                by_ticket[norm_key] = (is_wrapper, pid, info)
        except OSError:
            continue

    return [item[2] for item in by_ticket.values()]
