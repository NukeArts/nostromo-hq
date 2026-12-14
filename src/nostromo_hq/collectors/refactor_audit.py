"""On-demand Senior Code Readability & Refactoring Auditor runner, parser, and fix dispatcher."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from nostromo_hq.collectors._audit_base import (
    _MAX_REPORT_BYTES as _MAX_REPORT_BYTES,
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

_RefactorAuditRunState = _AuditRunState

_REFACTOR_ACCEPTANCE_CRITERIA: tuple[str, ...] = (
    "- Apply the behavior-preserving refactoring described above without regressions.",
    "- Keep all modified/new modules modular and human-readable (`<= 500-800` lines).",
    "- Add or update deterministic pytest regression tests covering refactored behavior.",
    "- Verify `uv run ruff check`, `uv run ruff format --check`, and `uv run pytest` pass.",
)


class RefactorAuditError(AuditError):
    """Structured error raised for invalid project names, conflicts, or missing runner."""


def _resolve_refactor_audit_cli() -> str:
    return resolve_audit_cli("nostromo-refactor-audit", RefactorAuditError)


def _resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    return resolve_project_dir(workspace_dir, project_name, RefactorAuditError)


def _report_path(project_dir: Path) -> Path:
    return project_dir / ".agent-board" / "REFACTOR_AUDIT.md"


def _build_refactor_ticket_title(severity: str, title: str) -> str:
    return format_audit_ticket_title("Refactor", severity, title)


def _build_refactor_ticket_description(project_name: str, finding: dict[str, Any]) -> str:
    return format_audit_ticket_description(
        "Refactor Audit Finding",
        "REFACTOR_AUDIT.md",
        project_name,
        finding,
        _REFACTOR_ACCEPTANCE_CRITERIA,
    )


class RefactorAuditManager(_BaseAuditManager):
    """Manage non-overlapping background refactor audits, report parsing, and fix dispatch."""

    AUDIT_SPEC = AuditSpec(
        error_cls=RefactorAuditError,
        cli_name="nostromo-refactor-audit",
        cli_resolver=_resolve_refactor_audit_cli,
        report_filename="REFACTOR_AUDIT.md",
        audit_noun="refactor",
        agent_type="refactor-auditor",
        agent_label="Refactor Auditor",
        summary_report_only="Readability audit",
        summary_with_tickets="Readability audit + tickets",
        proc_scan_filter_agent_type="refactor-auditor",
        thread_prefix="refactor-audit",
        ticket_type="task",
        bump_high_plus=False,
        title_builder=_build_refactor_ticket_title,
        description_builder=_build_refactor_ticket_description,
    )


__all__ = [
    "RefactorAuditError",
    "RefactorAuditManager",
    "_MAX_REPORT_BYTES",
    "_RefactorAuditRunState",
    "_annotate_findings_with_tickets",
    "_build_refactor_ticket_description",
    "_build_refactor_ticket_title",
    "_report_path",
    "_resolve_project_dir",
    "_resolve_refactor_audit_cli",
    "_utc_iso",
    "parse_audit_findings",
]
