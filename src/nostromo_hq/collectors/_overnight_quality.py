"""Batch remaining LOW findings from the Quality Chain's completed audit reports."""

from __future__ import annotations

from collections.abc import Callable

from nostromo_hq.collectors._audit_base import AuditError, _annotate_findings_with_tickets
from nostromo_hq.collectors._loop_resume import DEFAULT_TARGET_SEVERITY, SEVERITY_MATCH_SETS
from nostromo_hq.collectors._quality_chain_state import QualityChainError
from nostromo_hq.collectors.overnight_pool import overnight_low_queue_enabled
from nostromo_hq.collectors.refactor_audit import RefactorAuditManager
from nostromo_hq.collectors.security_audit import SecurityAuditManager
from nostromo_hq.collectors.tickets import TicketsServiceError, create_ticket, list_project_tickets
from nostromo_hq.config import DashboardSettings


def should_queue_overnight_low(settings: DashboardSettings, target_severity: str) -> bool:
    """Resolve the saved policy or an explicit LOW request."""
    return target_severity == "low" or (
        target_severity == DEFAULT_TARGET_SEVERITY and overnight_low_queue_enabled(settings)
    )


def queue_overnight_low_findings(
    settings: DashboardSettings, project: str, *, can_queue: Callable[[], bool]
) -> tuple[bool, str | None]:
    """Report LOW coverage and any filing error independently of the completed audit stages."""
    try:
        return _queue_overnight_low_batches(settings, project, can_queue=can_queue), None
    except (AuditError, QualityChainError, TicketsServiceError) as exc:
        return False, f"LOW queueing failed: {exc.detail}"[:240]


def _queue_overnight_low_batches(
    settings: DashboardSettings, project: str, *, can_queue: Callable[[], bool]
) -> bool:
    """Return whether both LOW batches were considered while queueing was enabled."""
    auditors = (RefactorAuditManager(settings), SecurityAuditManager(settings))
    reports = [auditor.get_report(project)["findings"] for auditor in auditors]
    if any(
        finding["severity"] in SEVERITY_MATCH_SETS["medium"]
        for report in reports
        for finding in report
    ):
        raise QualityChainError(409, "An audit report contains MEDIUM or higher findings.")

    tickets = None
    for auditor, findings in zip(auditors, reports, strict=True):
        if not can_queue():
            return False
        low_findings = [finding for finding in findings if finding["severity"] == "low"]
        if not low_findings:
            continue
        spec = auditor.AUDIT_SPEC
        title = spec.title_builder("low", "Remaining audit findings")
        if tickets is None:
            tickets = [
                ticket
                for ticket in list_project_tickets(settings, project)
                if ticket.status != "done"
            ]
        if any(ticket.title.casefold() == title.casefold() for ticket in tickets):
            continue

        other_tag = "[security]" if spec.audit_noun == "refactor" else "[refactor]"
        matching_tickets = [
            ticket for ticket in tickets if not ticket.title.casefold().startswith(other_tag)
        ]
        _annotate_findings_with_tickets(project, low_findings, matching_tickets)
        untracked = [finding for finding in low_findings if not finding.get("existing_ticket_id")]
        if untracked:
            if not can_queue():
                return False
            create_ticket(
                settings,
                project=project,
                title=title,
                description="\n\n---\n\n".join(
                    spec.description_builder(project, finding) for finding in untracked
                ),
                ticket_type=spec.ticket_type,
                overnight=True,
            )
    return True
