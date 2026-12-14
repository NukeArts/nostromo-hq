"""On-demand Senior Application Security Auditor runner, report parser, and fix dispatcher."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from nostromo_hq.collectors._audit_base import (
    _MAX_REPORT_BYTES as _MAX_REPORT_BYTES,
)
from nostromo_hq.collectors._audit_base import (
    _PROJECT_NAME_RE as _PROJECT_NAME_RE,
)
from nostromo_hq.collectors._audit_base import (
    AuditError,
    AuditSpec,
    _AuditRunState,
    _BaseAuditManager,
    format_audit_ticket_description,
    format_audit_ticket_title,
    resolve_audit_cli,
    resolve_project_dir,
)
from nostromo_hq.collectors._audit_base import (
    _annotate_findings_with_tickets as _annotate_findings_with_tickets,
)
from nostromo_hq.collectors._audit_base import (
    _utc_iso as _utc_iso,
)
from nostromo_hq.collectors._audit_base import (
    parse_audit_findings as parse_audit_findings,
)

_SECURITY_ACCEPTANCE_CRITERIA: tuple[str, ...] = (
    "- Apply the secure remediation described above without breaking existing behavior.",
    "- Add deterministic pytest regression test(s) covering this security finding.",
    "- Verify `uv run ruff check`, `uv run ruff format --check`, and `uv run pytest` pass.",
)


class SecurityAuditError(AuditError):
    """Structured error raised for invalid project names, conflicts, or missing runner."""


def _resolve_audit_cli() -> str:
    return resolve_audit_cli("nostromo-security-audit", SecurityAuditError)


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    return resolve_project_dir(workspace_dir, project_name, SecurityAuditError)


def _report_path(project_dir: Path) -> Path:
    return project_dir / ".agent-board" / "SECURITY_AUDIT.md"


def _build_ticket_title(severity: str, title: str) -> str:
    return format_audit_ticket_title("Security", severity, title)


def _build_ticket_description(project_name: str, finding: dict[str, Any]) -> str:
    return format_audit_ticket_description(
        "Security Audit Finding",
        "SECURITY_AUDIT.md",
        project_name,
        finding,
        _SECURITY_ACCEPTANCE_CRITERIA,
    )


class SecurityAuditManager(_BaseAuditManager):
    """Manage non-overlapping background security audit runs, report parsing, and fix dispatch."""

    AUDIT_SPEC = AuditSpec(
        error_cls=SecurityAuditError,
        cli_name="nostromo-security-audit",
        cli_resolver=_resolve_audit_cli,
        report_filename="SECURITY_AUDIT.md",
        audit_noun="security",
        agent_type="security-auditor",
        agent_label="Security Auditor",
        summary_report_only="White-box audit",
        summary_with_tickets="White-box audit + tickets",
        proc_scan_filter_agent_type=None,
        thread_prefix="sec-audit",
        ticket_type="bugfix",
        bump_high_plus=True,
        title_builder=_build_ticket_title,
        description_builder=_build_ticket_description,
    )


__all__ = [
    "SecurityAuditError",
    "SecurityAuditManager",
    "_AuditRunState",
    "_MAX_REPORT_BYTES",
    "_PROJECT_NAME_RE",
    "_annotate_findings_with_tickets",
    "_build_ticket_description",
    "_build_ticket_title",
    "_report_path",
    "_resolve_audit_cli",
    "_resolve_project_dir",
    "_utc_iso",
    "parse_audit_findings",
]
