"""Bounded autonomous Refactor Until Clean (Audit <-> Fix) loop state machine."""

from __future__ import annotations

from typing import Any

from nostromo_hq.collectors._audit_loop_base import (
    AuditLoopConfig,
    AuditRunnerFn,
    FixDispatcherFn,
    TicketPollerFn,
    _BaseAuditLoopManager,
    validate_loop_controls,
)
from nostromo_hq.collectors._loop_resume import (
    DEFAULT_MAX_ROUNDS as DEFAULT_MAX_ROUNDS,
)
from nostromo_hq.collectors._loop_resume import (
    DEFAULT_POLL_INTERVAL_SEC as DEFAULT_POLL_INTERVAL_SEC,
)
from nostromo_hq.collectors._loop_resume import (
    DEFAULT_TARGET_SEVERITY as DEFAULT_TARGET_SEVERITY,
)
from nostromo_hq.collectors._loop_resume import (
    MAX_MAX_ROUNDS as MAX_MAX_ROUNDS,
)
from nostromo_hq.collectors._loop_resume import (
    MIN_MAX_ROUNDS as MIN_MAX_ROUNDS,
)
from nostromo_hq.collectors._loop_resume import (
    SEVERITY_MATCH_SETS as SEVERITY_MATCH_SETS,
)
from nostromo_hq.collectors.refactor_audit import (
    RefactorAuditError,
    RefactorAuditManager,
    _resolve_refactor_audit_cli,
)
from nostromo_hq.config import DashboardSettings


def _validate_controls(target_severity: str, max_rounds: int) -> tuple[str, int]:
    return validate_loop_controls(target_severity, max_rounds, RefactorAuditError)


class RefactorAuditLoopManager(_BaseAuditLoopManager):
    """Manage bounded per-project Refactor Until Clean (Audit <-> Fix) feedback loops."""

    LOOP_CONFIG = AuditLoopConfig(
        loops_dir_attr="refactor_loops_dir",
        error_cls=RefactorAuditError,
        cli_resolver=_resolve_refactor_audit_cli,
        report_filename="REFACTOR_AUDIT.md",
        agent_type="refactor-auditor",
        agent_label="Refactor Loop",
        run_id_prefix="refactor-audit-loop",
        thread_prefix="refactor-loop",
        ticket_noun="refactoring",
        cli_name="nostromo-refactor-audit",
        audit_noun="refactor",
        loop_label="refactor loop",
        sanitize_loop_label="refactor loop",
        manager_factory=RefactorAuditManager,
    )

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        refactor_audit_manager: RefactorAuditManager | None = None,
        crew_manager: Any | None = None,
        audit_runner: AuditRunnerFn | None = None,
        fix_dispatcher: FixDispatcherFn | None = None,
        ticket_poller: TicketPollerFn | None = None,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
    ) -> None:
        self._refactor_audit_manager = refactor_audit_manager
        super().__init__(
            settings,
            audit_manager=refactor_audit_manager,
            crew_manager=crew_manager,
            audit_runner=audit_runner,
            fix_dispatcher=fix_dispatcher,
            ticket_poller=ticket_poller,
            poll_interval_sec=poll_interval_sec,
        )
