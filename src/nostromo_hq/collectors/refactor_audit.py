"""On-demand Senior Code Readability & Refactoring Auditor runner, parser, and fix dispatcher."""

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

from nostromo_hq.collectors import workloads as workloads_collector
from nostromo_hq.collectors.security_audit import (
    _MAX_REPORT_BYTES,
    _PROJECT_NAME_RE,
    _annotate_findings_with_tickets,
    parse_audit_findings,
)
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    bump_ticket,
    collect_tickets_overview,
    create_ticket,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewStartRequest, StandaloneAgentRun

logger = logging.getLogger(__name__)


class RefactorAuditError(Exception):
    """Structured error raised for invalid project names, conflicts, or missing runner."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _RefactorAuditRunState:
    running: bool = False
    started_at: str | None = None
    finished_at: str | None = None
    file_tickets: bool = False
    last_exit_code: int | None = None
    last_error: str | None = None


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _resolve_refactor_audit_cli() -> str:
    found = shutil.which("nostromo-refactor-audit")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "nostromo-refactor-audit"
    if local.is_file():
        return str(local)
    raise RefactorAuditError(
        503,
        "nostromo-refactor-audit CLI was not found on PATH or in ~/.local/bin.",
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
        raise RefactorAuditError(400, f"Invalid project name: {project_name!r}")
    root = workspace_dir.resolve()
    candidate = (root / cleaned).resolve()
    if not candidate.is_relative_to(root) or candidate == root or not candidate.is_dir():
        raise RefactorAuditError(404, f"Project '{cleaned}' not found in workspace.")
    return candidate


def _report_path(project_dir: Path) -> Path:
    return project_dir / ".agent-board" / "REFACTOR_AUDIT.md"


def _build_refactor_ticket_title(severity: str, title: str) -> str:
    prefix = f"[Refactor][{severity.upper()}] "
    max_len = 120
    budget = max(20, max_len - len(prefix))
    cleaned = re.sub(r"\s+", " ", title.replace("`", "")).strip()
    if len(cleaned) > budget:
        cleaned = cleaned[: budget - 1].rstrip() + "…"
    return f"{prefix}{cleaned}"


def _build_refactor_ticket_description(project_name: str, finding: dict[str, Any]) -> str:
    sev = str(finding["severity"]).upper()
    parts = [
        f"**Refactor Audit Finding ({sev})** — `{finding['id']}`",
        f"Source report: `.agent-board/REFACTOR_AUDIT.md` in `{project_name}`.",
        "",
        f"### {finding['title']}",
        "",
    ]
    if finding.get("body_markdown"):
        parts.append(str(finding["body_markdown"]))
    else:
        if finding.get("location"):
            parts.append(f"- **Location:** {finding['location']}")
        if finding.get("category"):
            parts.append(f"- **Category:** {finding['category']}")
        if finding.get("root_cause"):
            parts.append(f"- **Root Cause:** {finding['root_cause']}")
        if finding.get("impact"):
            parts.append(f"- **Impact & Scenario:** {finding['impact']}")
    parts.extend(
        [
            "",
            "### Acceptance Criteria",
            "- Apply the behavior-preserving refactoring described above without regressions.",
            "- Keep all modified/new modules modular and human-readable (`<= 500-800` lines).",
            "- Add or update deterministic pytest regression tests covering refactored behavior.",
            "- Verify `uv run ruff check`, `uv run ruff format --check`, and `uv run pytest` pass.",
        ]
    )
    return "\n".join(parts)


class RefactorAuditManager:
    """Manage non-overlapping background refactor audits, report parsing, and fix dispatch."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        command_runner: Callable[[list[str], Path], tuple[int, str]] | None = None,
        proc_root: Path | None = None,
    ) -> None:
        self._settings = settings
        self._command_runner = command_runner
        self._proc_root = proc_root
        self._lock = threading.Lock()
        self._runs: dict[str, _RefactorAuditRunState] = {}

    def list_active_runs(
        self,
        *,
        proc_root: Path | None = None,
        include_proc_scan: bool = True,
    ) -> list[StandaloneAgentRun]:
        """Return running Refactor Auditor instances (UI-launched + optional /proc scan)."""
        active_by_key: dict[tuple[str, str], StandaloneAgentRun] = {}
        with self._lock:
            for project_key, run in self._runs.items():
                if not run.running:
                    continue
                summary = "Readability audit + tickets" if run.file_tickets else "Readability audit"
                active_by_key[("refactor-auditor", project_key.lower())] = StandaloneAgentRun(
                    run_id=f"refactor-auditor:{project_key}",
                    agent_type="refactor-auditor",
                    agent_label="Refactor Auditor",
                    project=project_key,
                    status="running",
                    pid=None,
                    started_at=run.started_at,
                    source="ui",
                    summary=summary,
                )

        effective_proc = proc_root if proc_root is not None else self._proc_root
        if include_proc_scan:
            try:
                resolved_proc = effective_proc or Path("/proc")
                if resolved_proc.is_dir():
                    target_uid = (
                        None
                        if resolved_proc != Path("/proc")
                        else workloads_collector._resolve_target_uid(self._settings.workload_user)
                    )
                    procs = workloads_collector._read_proc_tree(resolved_proc, target_uid, None)
                    for root in workloads_collector.detect_standalone_agent_roots(
                        procs, self._settings.workspace_dir
                    ):
                        agent_type = str(root["agent_type"])
                        if agent_type != "refactor-auditor":
                            continue
                        agent_label = str(root["agent_label"])
                        project_name = str(root["project"]) or "workspace"
                        key = (agent_type, project_name.lower())
                        pid = int(root["pid"])
                        if key in active_by_key:
                            if active_by_key[key].pid is None:
                                active_by_key[key].pid = pid
                        else:
                            active_by_key[key] = StandaloneAgentRun(
                                run_id=f"{agent_type}:{project_name}:{pid}",
                                agent_type=agent_type,
                                agent_label=agent_label,
                                project=project_name,
                                status="running",
                                pid=pid,
                                started_at=None,
                                source="cli",
                                summary="Running via CLI",
                            )
            except Exception as exc:
                logger.debug("Refactor standalone /proc scan skipped: %s", exc)

        return sorted(active_by_key.values(), key=lambda item: (item.agent_type, item.project))

    def get_status(self, project_name: str) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        board_dir = project_dir / ".agent-board"
        report_file = _report_path(project_dir)
        report_exists = False
        report_updated_at: str | None = None
        report_size_bytes = 0
        severity_counts: dict[str, int] | None = None
        if not board_dir.is_symlink() and report_file.is_file() and not report_file.is_symlink():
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
                    raw_text = resolved.read_bytes()[:_MAX_REPORT_BYTES].decode(
                        "utf-8", errors="replace"
                    )
                    _, severity_counts = parse_audit_findings(raw_text)
            except OSError:
                pass

        with self._lock:
            run = self._runs.get(project_dir.name, _RefactorAuditRunState())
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
                "report_path": ".agent-board/REFACTOR_AUDIT.md",
                "severity_counts": severity_counts,
            }

    def get_report(
        self,
        project_name: str,
        *,
        existing_tickets: list[Any] | None = None,
    ) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        if (project_dir / ".agent-board").is_symlink():
            raise RefactorAuditError(400, "Refusing to read symlinked .agent-board directory.")
        report_file = _report_path(project_dir)
        if not report_file.is_file() or report_file.is_symlink():
            raise RefactorAuditError(
                404,
                f"No refactor audit report exists yet for '{project_dir.name}'.",
            )
        resolved = report_file.resolve()
        if not resolved.is_relative_to(project_dir.resolve()):
            raise RefactorAuditError(404, "Refactor audit report path is invalid.")
        try:
            stat = resolved.stat()
            content = resolved.read_bytes()[:_MAX_REPORT_BYTES].decode("utf-8", errors="replace")
        except OSError as exc:
            raise RefactorAuditError(500, f"Unable to read refactor report: {exc}") from exc

        findings, severity_counts = parse_audit_findings(content)
        _annotate_findings_with_tickets(project_dir.name, findings, existing_tickets)

        return {
            "project": project_dir.name,
            "filename": "REFACTOR_AUDIT.md",
            "updated_at": (
                datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
            ),
            "content": content,
            "findings": findings,
            "severity_counts": severity_counts,
        }

    def create_fix_tickets(
        self,
        project_name: str,
        *,
        finding_ids: list[str] | None = None,
        all_high_plus: bool = False,
        scope: str | None = None,
        start_crew: bool = False,
        crew_manager: Any | None = None,
        tickets_loader: Callable[[], list[Any]] | None = None,
        ticket_creator: Callable[..., Any] | None = None,
        ticket_bumper: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """Create deduplicated task tickets for selected findings and optionally launch a crew."""
        existing_tickets: list[Any] = []
        if tickets_loader is not None:
            existing_tickets = tickets_loader()
        else:
            overview = collect_tickets_overview(self._settings)
            if overview.status == "ok":
                existing_tickets = list(overview.tickets)

        report = self.get_report(project_name, existing_tickets=existing_tickets)
        findings: list[dict[str, Any]] = report["findings"]
        if not findings:
            raise RefactorAuditError(
                400,
                f"No structured findings found in REFACTOR_AUDIT.md for '{report['project']}'.",
            )

        wanted_ids = {str(fid).strip() for fid in (finding_ids or []) if str(fid).strip()}
        norm_scope = str(scope or "").strip().lower()
        if not norm_scope and all_high_plus:
            norm_scope = "high_plus"

        selected: list[dict[str, Any]] = []
        if norm_scope == "all":
            selected = list(findings)
        elif norm_scope == "medium_plus":
            selected = [f for f in findings if f["severity"] in {"critical", "high", "medium"}]
        elif norm_scope == "high_plus":
            selected = [f for f in findings if f["severity"] in {"critical", "high"}]
        elif norm_scope == "critical":
            selected = [f for f in findings if f["severity"] == "critical"]
        elif norm_scope:
            raise RefactorAuditError(
                400,
                f"Unsupported scope {norm_scope!r}; use 'high_plus', 'medium_plus', or 'all'.",
            )
        elif wanted_ids:
            selected = [f for f in findings if f["id"] in wanted_ids]
        else:
            raise RefactorAuditError(
                400,
                "Select at least one finding_id or provide a bulk scope "
                "('high_plus', 'medium_plus', 'all').",
            )

        if not selected:
            raise RefactorAuditError(
                404,
                "No matching findings found in REFACTOR_AUDIT.md.",
            )

        creator = ticket_creator or (lambda **kwargs: create_ticket(self._settings, **kwargs))
        bumper = ticket_bumper or (lambda key: bump_ticket(self._settings, key))

        results: list[dict[str, Any]] = []
        created_count = 0
        reused_count = 0
        started_count = 0
        queued_count = 0

        for finding in selected:
            existing_key = finding.get("existing_ticket_id")
            existing_status = str(finding.get("existing_ticket_status") or "").lower()
            reused = False

            if existing_key and existing_status != "done":
                ticket_key = str(existing_key)
                reused = True
                reused_count += 1
            else:
                try:
                    created_ticket = creator(
                        project=report["project"],
                        title=_build_refactor_ticket_title(finding["severity"], finding["title"]),
                        description=_build_refactor_ticket_description(report["project"], finding),
                        ticket_type="task",
                    )
                except TicketsServiceError as exc:
                    raise RefactorAuditError(exc.status_code, exc.detail) from exc
                ticket_key = str(created_ticket.ticket_key)
                created_count += 1

            crew_started = False
            crew_slot: str | None = None
            queued_for_crew = False
            crew_note: str | None = None

            if start_crew:
                try:
                    bumper(ticket_key)
                except Exception as exc:
                    logger.debug("Best-effort bump for %s skipped: %s", ticket_key, exc)

                if crew_manager is not None:
                    try:
                        run_info = crew_manager.start_for_ticket(ticket_key, CrewStartRequest())
                        crew_started = True
                        crew_slot = getattr(run_info, "crew_id", None) or "Crew"
                        started_count += 1
                    except TicketsServiceError as exc:
                        if exc.status_code == 409:
                            queued_for_crew = True
                            queued_count += 1
                            crew_note = exc.detail
                        else:
                            crew_note = exc.detail

            results.append(
                {
                    "finding_id": finding["id"],
                    "severity": finding["severity"],
                    "title": finding["title"],
                    "ticket_key": ticket_key,
                    "reused": reused,
                    "crew_started": crew_started,
                    "crew_slot": crew_slot,
                    "queued_for_crew": queued_for_crew,
                    "crew_note": crew_note,
                }
            )

        return {
            "project": report["project"],
            "created_count": created_count,
            "reused_count": reused_count,
            "started_count": started_count,
            "queued_count": queued_count,
            "items": results,
        }

    def start_audit(self, project_name: str, *, file_tickets: bool = False) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        cli_bin = (
            _resolve_refactor_audit_cli()
            if self._command_runner is None
            else "nostromo-refactor-audit"
        )

        with self._lock:
            existing = self._runs.get(project_dir.name)
            if existing is not None and existing.running:
                raise RefactorAuditError(
                    409,
                    f"A refactor audit is already running for '{project_dir.name}'.",
                )
            run = _RefactorAuditRunState(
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
            name=f"refactor-audit-{project_dir.name}",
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
            logger.exception("Refactor audit worker crashed for %s", project_key)
            exit_code = 1
            err_msg = str(exc)[:240]

        with self._lock:
            run = self._runs.get(project_key)
            if run is not None:
                run.running = False
                run.finished_at = _utc_iso()
                run.last_exit_code = exit_code
                run.last_error = err_msg
