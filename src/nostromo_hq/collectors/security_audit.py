"""On-demand Senior Application Security Auditor runner and report reader for nostromo-hq."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings

logger = logging.getLogger(__name__)

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_REPORT_BYTES = 131072


class SecurityAuditError(Exception):
    """Structured error raised for invalid project names, conflicts, or missing runner."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _AuditRunState:
    running: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    file_tickets: bool = False
    last_exit_code: int | None = None
    last_error: str | None = None


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _resolve_audit_cli() -> str:
    found = shutil.which("nostromo-security-audit")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "nostromo-security-audit"
    if local.is_file():
        return str(local)
    raise SecurityAuditError(
        503,
        "nostromo-security-audit CLI was not found on PATH or in ~/.local/bin.",
    )


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    cleaned = project_name.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or not _PROJECT_NAME_RE.match(cleaned)
    ):
        raise SecurityAuditError(400, f"Invalid project name: {project_name!r}")
    root = workspace_dir.resolve()
    candidate = (root / cleaned).resolve()
    if not candidate.is_relative_to(root) or candidate == root or not candidate.is_dir():
        raise SecurityAuditError(404, f"Project '{cleaned}' not found in workspace.")
    return candidate


def _report_path(project_dir: Path) -> Path:
    return project_dir / ".agent-board" / "SECURITY_AUDIT.md"


class SecurityAuditManager:
    """Manage non-overlapping background security audit runs per workspace project."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        command_runner: Callable[[list[str], Path], tuple[int, str]] | None = None,
    ) -> None:
        self._settings = settings
        self._command_runner = command_runner
        self._lock = threading.Lock()
        self._runs: dict[str, _AuditRunState] = {}

    def get_status(self, project_name: str) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        report_file = _report_path(project_dir)
        report_exists = False
        report_updated_at: str | None = None
        report_size_bytes = 0
        if report_file.is_file() and not report_file.is_symlink():
            try:
                resolved = report_file.resolve()
                if resolved.is_relative_to(project_dir.resolve()):
                    stat = resolved.stat()
                    report_exists = True
                    report_size_bytes = stat.st_size
                    report_updated_at = (
                        datetime.fromtimestamp(stat.st_mtime, tz=UTC)
                        .isoformat()
                        .replace("+00:00", "Z")
                    )
            except OSError:
                pass

        with self._lock:
            run = self._runs.get(project_dir.name, _AuditRunState())
            return {
                "project": project_dir.name,
                "running": run.running,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "file_tickets": run.file_tickets,
                "last_exit_code": run.last_exit_code,
                "last_error": run.last_error,
                "report_exists": report_exists,
                "report_updated_at": report_updated_at,
                "report_size_bytes": report_size_bytes,
                "report_path": ".agent-board/SECURITY_AUDIT.md",
            }

    def get_report(self, project_name: str) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        report_file = _report_path(project_dir)
        if not report_file.is_file() or report_file.is_symlink():
            raise SecurityAuditError(
                404,
                f"No security audit report exists yet for '{project_dir.name}'.",
            )
        resolved = report_file.resolve()
        if not resolved.is_relative_to(project_dir.resolve()):
            raise SecurityAuditError(404, "Security audit report path is invalid.")
        try:
            stat = resolved.stat()
            content = resolved.read_bytes()[:_MAX_REPORT_BYTES].decode("utf-8", errors="replace")
        except OSError as exc:
            raise SecurityAuditError(500, f"Unable to read security report: {exc}") from exc

        return {
            "project": project_dir.name,
            "filename": "SECURITY_AUDIT.md",
            "updated_at": (
                datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
            ),
            "content": content,
        }

    def start_audit(self, project_name: str, *, file_tickets: bool = False) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        cli_bin = (
            _resolve_audit_cli() if self._command_runner is None else "nostromo-security-audit"
        )

        with self._lock:
            existing = self._runs.get(project_dir.name)
            if existing is not None and existing.running:
                raise SecurityAuditError(
                    409,
                    f"A security audit is already running for '{project_dir.name}'.",
                )
            run = _AuditRunState(
                running=True,
                started_at=_utc_iso(),
                finished_at=None,
                file_tickets=bool(file_tickets),
                last_exit_code=None,
                last_error=None,
            )
            self._runs[project_dir.name] = run

        cmd = [cli_bin, str(project_dir)]
        if file_tickets:
            cmd.append("--file-tickets")

        thread = threading.Thread(
            target=self._run_worker,
            args=(project_dir.name, project_dir, cmd),
            daemon=True,
            name=f"sec-audit-{project_dir.name}",
        )
        thread.start()
        return self.get_status(project_dir.name)

    def _run_worker(self, project_key: str, project_dir: Path, cmd: list[str]) -> None:
        exit_code = 1
        err_msg: str | None = None
        try:
            if self._command_runner is not None:
                exit_code, err_text = self._command_runner(cmd, project_dir)
                err_msg = err_text.strip() or None if exit_code != 0 else None
            else:
                proc = subprocess.run(
                    cmd,
                    cwd=str(project_dir),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                exit_code = proc.returncode
                if exit_code != 0:
                    tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                    err_msg = tail[-1][:240] if tail else f"Audit exited with code {exit_code}."
        except Exception as exc:
            logger.exception("Security audit worker crashed for %s", project_key)
            exit_code = 1
            err_msg = str(exc)[:240]

        with self._lock:
            run = self._runs.get(project_key)
            if run is not None:
                run.running = False
                run.finished_at = _utc_iso()
                run.last_exit_code = exit_code
                run.last_error = err_msg
