"""Bounded autonomous Security Audit <-> Fix feedback loop state machine."""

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
from nostromo_hq.collectors._audit_loop_base import (
    merge_standalone_runs as merge_standalone_runs,
)
from nostromo_hq.collectors._loop_resume import (
    _COUNT_KEYS as _COUNT_KEYS,
)
from nostromo_hq.collectors._loop_resume import (
    ACTIVE_TICKET_STATUSES as ACTIVE_TICKET_STATUSES,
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
    NON_TERMINAL_PHASES as NON_TERMINAL_PHASES,
)
from nostromo_hq.collectors._loop_resume import (
    SEVERITY_MATCH_SETS as SEVERITY_MATCH_SETS,
)
from nostromo_hq.collectors._loop_resume import (
    VALID_PHASES as VALID_PHASES,
)
from nostromo_hq.collectors._loop_resume import (
    _default_state as _default_state,
)
from nostromo_hq.collectors._loop_resume import (
    _extract_ticket_keys as _extract_ticket_keys,
)
from nostromo_hq.collectors._loop_resume import (
    _format_loop_summary as _format_loop_summary,
)
from nostromo_hq.collectors._loop_resume import (
    _is_stalled as _is_stalled,
)
from nostromo_hq.collectors._loop_resume import (
    _safe_int as _safe_int,
)
from nostromo_hq.collectors._loop_resume import (
    _sanitize_loaded_state as _sanitize_loaded_state,
)
from nostromo_hq.collectors._loop_resume import (
    _str_list as _str_list,
)
from nostromo_hq.collectors._loop_resume import (
    _utc_iso as _utc_iso,
)
from nostromo_hq.collectors.security_audit import (
    SecurityAuditError,
    SecurityAuditManager,
    _resolve_audit_cli,
)
from nostromo_hq.config import DashboardSettings


def _validate_controls(target_severity: str, max_rounds: int) -> tuple[str, int]:
    return validate_loop_controls(target_severity, max_rounds, SecurityAuditError)


class SecurityAuditLoopManager(_BaseAuditLoopManager):
    """Manage bounded per-project Security Audit <-> Fix feedback loops."""

    LOOP_CONFIG = AuditLoopConfig(
        loops_dir_attr="security_loops_dir",
        error_cls=SecurityAuditError,
        cli_resolver=_resolve_audit_cli,
        report_filename="SECURITY_AUDIT.md",
        agent_type="security-auditor",
        agent_label="Security Harden Loop",
        run_id_prefix="security-harden-loop",
        thread_prefix="sec-harden-loop",
        ticket_noun="remediation",
        cli_name="nostromo-security-audit",
        audit_noun="security",
        loop_label="security harden loop",
        sanitize_loop_label="hardening loop",
        manager_factory=SecurityAuditManager,
    )

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        security_audit_manager: SecurityAuditManager | None = None,
        crew_manager: Any | None = None,
        audit_runner: AuditRunnerFn | None = None,
        fix_dispatcher: FixDispatcherFn | None = None,
        ticket_poller: TicketPollerFn | None = None,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
    ) -> None:
        self._security_audit_manager = security_audit_manager
        super().__init__(
            settings,
            audit_manager=security_audit_manager,
            crew_manager=crew_manager,
            audit_runner=audit_runner,
            fix_dispatcher=fix_dispatcher,
            ticket_poller=ticket_poller,
            poll_interval_sec=poll_interval_sec,
        )
