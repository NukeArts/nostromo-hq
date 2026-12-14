"""On-demand Senior Application Security Auditor runner, report parser, and fix dispatcher."""

from __future__ import annotations

import hashlib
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
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    bump_ticket,
    collect_tickets_overview,
    create_ticket,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewStartRequest, StandaloneAgentRun

logger = logging.getLogger(__name__)

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_REPORT_BYTES = 131072

_FINDING_HEADING_RE = re.compile(
    r"^####\s+\[(?P<severity>CRITICAL|HIGH|MEDIUM|LOW|INFORMATIONAL|INFO)\]\s+(?P<title>.+?)\s*$",
    re.IGNORECASE,
)
_ANY_SECTION_HEADING_RE = re.compile(r"^#{2,4}\s+")
_META_BULLET_RE = re.compile(r"^-\s+\*\*(?P<key>[^*:]+?):?\*\*:?\s*(?P<val>.*)$")

_SEVERITY_ORDER: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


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


def _normalize_severity(raw: str) -> str:
    low = raw.strip().lower()
    if low == "informational":
        return "info"
    if low in _SEVERITY_ORDER:
        return low
    return "info"


def _normalize_match_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "").strip().lower())


def parse_audit_findings(markdown_text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Parse structured `#### [SEVERITY] Title` findings from SECURITY_AUDIT.md."""
    counts: dict[str, int] = {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
        "info": 0,
        "total": 0,
    }
    if not markdown_text.strip():
        return [], counts

    lines = markdown_text.splitlines()
    findings: list[dict[str, Any]] = []
    idx = 0
    total_lines = len(lines)

    while idx < total_lines:
        match = _FINDING_HEADING_RE.match(lines[idx])
        if not match:
            idx += 1
            continue

        severity = _normalize_severity(match.group("severity"))
        title = match.group("title").strip()
        start_line = idx + 1
        idx += 1

        body_lines: list[str] = []
        in_fence = False
        while idx < total_lines:
            line = lines[idx]
            stripped = line.strip()
            if stripped.startswith("```"):
                in_fence = not in_fence
            elif not in_fence and _ANY_SECTION_HEADING_RE.match(line):
                break
            body_lines.append(line)
            idx += 1

        while body_lines and (not body_lines[-1].strip() or body_lines[-1].strip() == "---"):
            body_lines.pop()

        location = ""
        category = ""
        root_cause = ""
        impact = ""
        for raw_line in body_lines:
            meta = _META_BULLET_RE.match(raw_line.strip())
            if not meta:
                continue
            key = meta.group("key").strip().lower()
            val = meta.group("val").strip()
            if key == "location" and not location:
                location = val
            elif key == "category" and not category:
                category = val
            elif key == "root cause" and not root_cause:
                root_cause = val
            elif key.startswith("impact") and not impact:
                impact = val

        order_idx = len(findings) + 1
        digest = hashlib.sha1(f"{severity}:{_normalize_match_text(title)}".encode()).hexdigest()[:8]
        finding_id = f"{severity[:1].upper()}{order_idx:02d}-{digest}"

        counts[severity] = counts.get(severity, 0) + 1
        counts["total"] += 1

        findings.append(
            {
                "id": finding_id,
                "index": order_idx,
                "severity": severity,
                "title": title,
                "location": location,
                "category": category,
                "root_cause": root_cause,
                "impact": impact,
                "line": start_line,
                "body_markdown": "\n".join(body_lines).strip(),
                "existing_ticket_id": None,
                "existing_ticket_status": None,
            }
        )

    return findings, counts


def _annotate_findings_with_tickets(
    project_name: str,
    findings: list[dict[str, Any]],
    existing_tickets: list[Any] | None,
) -> None:
    """Attach existing_ticket_id and existing_ticket_status to matching findings."""
    if not existing_tickets or not findings:
        return

    project_low = project_name.strip().lower()
    proj_tickets = []
    for tkt in existing_tickets:
        t_proj = str(getattr(tkt, "project", "") or "").strip().lower()
        if t_proj != project_low:
            continue
        proj_tickets.append(
            {
                "key": str(getattr(tkt, "ticket_key", "") or ""),
                "status": str(getattr(tkt, "status", "") or "").strip().lower(),
                "title_norm": _normalize_match_text(str(getattr(tkt, "title", "") or "")),
                "desc_raw": str(getattr(tkt, "description", "") or ""),
            }
        )

    if not proj_tickets:
        return

    # Prefer active/non-done tickets over done tickets when multiple match.
    proj_tickets.sort(key=lambda item: (item["status"] == "done", item["key"]))

    for finding in findings:
        fid = str(finding["id"])
        title_norm = _normalize_match_text(str(finding["title"]))
        title_prefix = title_norm[:44] if len(title_norm) >= 18 else title_norm
        for tkt in proj_tickets:
            if (fid and fid in tkt["desc_raw"]) or (
                title_prefix and title_prefix in tkt["title_norm"]
            ):
                finding["existing_ticket_id"] = tkt["key"]
                finding["existing_ticket_status"] = tkt["status"]
                break


def _build_ticket_title(severity: str, title: str) -> str:
    prefix = f"[Security][{severity.upper()}] "
    max_len = 120
    budget = max(20, max_len - len(prefix))
    cleaned = re.sub(r"\s+", " ", title.replace("`", "")).strip()
    if len(cleaned) > budget:
        cleaned = cleaned[: budget - 1].rstrip() + "…"
    return f"{prefix}{cleaned}"


def _build_ticket_description(project_name: str, finding: dict[str, Any]) -> str:
    sev = str(finding["severity"]).upper()
    parts = [
        f"**Security Audit Finding ({sev})** — `{finding['id']}`",
        f"Source report: `.agent-board/SECURITY_AUDIT.md` in `{project_name}`.",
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
            "- Apply the secure remediation described above without breaking existing behavior.",
            "- Add deterministic pytest regression test(s) covering this security finding.",
            "- Verify `uv run ruff check`, `uv run ruff format --check`, and `uv run pytest` pass.",
        ]
    )
    return "\n".join(parts)


class SecurityAuditManager:
    """Manage non-overlapping background security audit runs, report parsing, and fix dispatch."""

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
        self._runs: dict[str, _AuditRunState] = {}

    def list_active_runs(
        self,
        *,
        proc_root: Path | None = None,
        include_proc_scan: bool = True,
    ) -> list[StandaloneAgentRun]:
        """Return currently running standalone agents (UI-launched + CLI /proc scan)."""
        active_by_key: dict[tuple[str, str], StandaloneAgentRun] = {}
        with self._lock:
            for project_key, run in self._runs.items():
                if not run.running:
                    continue
                summary = "White-box audit + tickets" if run.file_tickets else "White-box audit"
                active_by_key[("security-auditor", project_key.lower())] = StandaloneAgentRun(
                    run_id=f"security-auditor:{project_key}",
                    agent_type="security-auditor",
                    agent_label="Security Auditor",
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
                logger.debug("Standalone /proc scan skipped: %s", exc)

        return sorted(active_by_key.values(), key=lambda item: (item.agent_type, item.project))

    def get_status(self, project_name: str) -> dict[str, Any]:
        project_dir = _resolve_project_dir(self._settings.workspace_dir, project_name)
        report_file = _report_path(project_dir)
        report_exists = False
        report_updated_at: str | None = None
        report_size_bytes = 0
        severity_counts: dict[str, int] | None = None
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
                    raw_text = resolved.read_bytes()[:_MAX_REPORT_BYTES].decode(
                        "utf-8", errors="replace"
                    )
                    _, severity_counts = parse_audit_findings(raw_text)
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
                "severity_counts": severity_counts,
            }

    def get_report(
        self,
        project_name: str,
        *,
        existing_tickets: list[Any] | None = None,
    ) -> dict[str, Any]:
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

        findings, severity_counts = parse_audit_findings(content)
        _annotate_findings_with_tickets(project_dir.name, findings, existing_tickets)

        return {
            "project": project_dir.name,
            "filename": "SECURITY_AUDIT.md",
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
        """Create deduplicated bugfix tickets for selected findings and optionally launch a crew."""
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
            raise SecurityAuditError(
                400,
                f"No structured findings found in SECURITY_AUDIT.md for '{report['project']}'.",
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
            raise SecurityAuditError(
                400,
                f"Unsupported scope {norm_scope!r}; use 'high_plus', 'medium_plus', or 'all'.",
            )
        elif wanted_ids:
            selected = [f for f in findings if f["id"] in wanted_ids]
        else:
            raise SecurityAuditError(
                400,
                "Select at least one finding_id or provide a bulk scope "
                "('high_plus', 'medium_plus', 'all').",
            )

        if not selected:
            raise SecurityAuditError(
                404,
                "No matching findings found in SECURITY_AUDIT.md.",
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
                        title=_build_ticket_title(finding["severity"], finding["title"]),
                        description=_build_ticket_description(report["project"], finding),
                        ticket_type="bugfix",
                    )
                except TicketsServiceError as exc:
                    raise SecurityAuditError(exc.status_code, exc.detail) from exc
                ticket_key = str(created_ticket.ticket_key)
                created_count += 1

            crew_started = False
            crew_slot: str | None = None
            queued_for_crew = False
            crew_note: str | None = None

            if start_crew:
                # Only auto-bump Critical/High security findings; Medium/Low stay normal priority.
                if str(finding.get("severity") or "").strip().lower() in {"critical", "high"}:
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
