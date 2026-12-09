"""Collector 7: Managed nostromo-crew dispatcher and live log tail monitor."""

from __future__ import annotations

import logging
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.tickets import TicketsServiceError, fetch_ticket_detail
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    CrewRunStatus,
    CrewStartRequest,
)

logger = logging.getLogger(__name__)

MAX_TRACKED_RUNS = 25
MAX_LOG_TAIL_LINES = 40
MAX_LOG_TAIL_CHARS = 4000


def _now_iso() -> str:
    """Return local timezone-aware ISO-8601 timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def resolve_crew_bin(settings: DashboardSettings) -> str | None:
    """Resolve the nostromo-crew executable path."""
    if settings.crew_bin:
        explicit = Path(settings.crew_bin).expanduser()
        if explicit.is_file():
            return str(explicit)
        return shutil.which(settings.crew_bin)

    found = shutil.which("nostromo-crew")
    if found:
        return found

    local_bin = Path.home() / ".local" / "bin" / "nostromo-crew"
    if local_bin.is_file():
        return str(local_bin)
    return None


def _read_log_tail(log_path: Path) -> str:
    """Read the last lines of a crew run log file safely."""
    if not log_path.is_file():
        return ""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.warning("Failed to read crew log %s: %s", log_path, exc)
        return ""

    lines = text.splitlines()
    if len(lines) > MAX_LOG_TAIL_LINES:
        lines = lines[-MAX_LOG_TAIL_LINES:]
    tail = "\n".join(lines)
    if len(tail) > MAX_LOG_TAIL_CHARS:
        tail = tail[-MAX_LOG_TAIL_CHARS:]
    return tail


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    """Resolve and validate that project_name lives strictly inside workspace_dir."""
    cleaned = project_name.strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise TicketsServiceError(400, f"Invalid project name for crew launch: {project_name!r}")

    root = workspace_dir.expanduser().resolve()
    candidate = (root / cleaned).resolve()
    if candidate == root or not candidate.is_relative_to(root) or not candidate.is_dir():
        raise TicketsServiceError(
            400,
            f"Workspace directory for project {cleaned!r} was not found in {root}",
        )
    return candidate


@dataclass
class _TrackedCrewRun:
    ticket_id: int
    ticket_key: str
    project: str
    started_at: str
    skip_ui: bool
    log_path: Path
    command: str
    process: Any
    status: CrewRunStatus = "running"
    finished_at: str | None = None
    exit_code: int | None = None

    def refresh(self) -> None:
        """Poll process completion and update status/exit_code in place."""
        if self.status != "running":
            return
        code = self.process.poll()
        if code is not None:
            self.exit_code = int(code)
            self.finished_at = _now_iso()
            self.status = "succeeded" if self.exit_code == 0 else "failed"

    def to_info(self) -> CrewRunInfo:
        """Serialize tracked run with fresh status and log tail."""
        self.refresh()
        return CrewRunInfo(
            ticket_id=self.ticket_id,
            ticket_key=self.ticket_key,
            project=self.project,
            status=self.status,
            pid=getattr(self.process, "pid", None),
            started_at=self.started_at,
            finished_at=self.finished_at,
            exit_code=self.exit_code,
            skip_ui=self.skip_ui,
            log_file=str(self.log_path),
            log_tail=_read_log_tail(self.log_path),
            command=self.command,
        )


class CrewManager:
    """Thread-safe launcher and status monitor for local nostromo-crew runs."""

    def __init__(self, settings: DashboardSettings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._runs: list[_TrackedCrewRun] = []

    def list_runs(self) -> CrewRunsPayload:
        """Return current crew runs newest-first plus active project names."""
        with self._lock:
            infos = [run.to_info() for run in self._runs]

        active_projects = sorted({info.project for info in infos if info.status == "running"})
        return CrewRunsPayload(
            status="ok",
            error=None,
            active_projects=active_projects,
            runs=infos,
        )

    def start_for_ticket(
        self,
        ticket_id: str,
        payload: CrewStartRequest,
    ) -> CrewRunInfo:
        """Validate ticket/workspace and launch nostromo-crew in the background."""
        ticket = fetch_ticket_detail(self._settings, ticket_id)
        if ticket.status == "done":
            raise TicketsServiceError(
                409,
                f"Ticket {ticket.ticket_key} is already done; reopen it before starting the crew.",
            )
        if not ticket.ticket_key or ticket.ticket_key.startswith("-"):
            raise TicketsServiceError(400, f"Invalid ticket key: {ticket.ticket_key!r}")

        project_dir = _resolve_project_dir(self._settings.workspace_dir, ticket.project)
        crew_bin = resolve_crew_bin(self._settings)
        if not crew_bin:
            raise TicketsServiceError(
                503,
                "nostromo-crew executable not found on PATH or in ~/.local/bin/nostromo-crew",
            )

        with self._lock:
            for existing in self._runs:
                existing.refresh()
                if existing.status == "running" and existing.project == ticket.project:
                    raise TicketsServiceError(
                        409,
                        f"Crew is already running for project '{ticket.project}' "
                        f"on {existing.ticket_key} (PID {getattr(existing.process, 'pid', '?')}).",
                    )

            log_dir = self._settings.crew_log_dir.expanduser()
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to prepare crew log directory {log_dir}: {exc}",
                ) from exc

            stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
            log_path = log_dir / f"{ticket.ticket_key}-{stamp}.log"

            cmd = [
                crew_bin,
                str(project_dir),
                "--ticket",
                ticket.ticket_key,
                "--max-cycles",
                str(payload.max_cycles),
            ]
            if payload.skip_ui:
                cmd.append("--skip-ui")

            try:
                log_handle = log_path.open("w", encoding="utf-8")
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to open crew log file {log_path}: {exc}",
                ) from exc

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(project_dir),
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise TicketsServiceError(
                    500,
                    f"Failed to launch nostromo-crew: {exc}",
                ) from exc
            finally:
                log_handle.close()

            tracked = _TrackedCrewRun(
                ticket_id=ticket.id,
                ticket_key=ticket.ticket_key,
                project=ticket.project,
                started_at=_now_iso(),
                skip_ui=payload.skip_ui,
                log_path=log_path,
                command=shlex.join(cmd),
                process=proc,
            )
            self._runs.insert(0, tracked)
            if len(self._runs) > MAX_TRACKED_RUNS:
                del self._runs[MAX_TRACKED_RUNS:]

            logger.info(
                "Launched nostromo-crew for %s in %s (PID %s, log=%s)",
                ticket.ticket_key,
                project_dir,
                getattr(proc, "pid", None),
                log_path,
            )
            return tracked.to_info()
