"""Data collectors for nostromo-hq."""

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.audit_loops import collect_audit_loops
from nostromo_hq.collectors.autopilot import (
    AutopilotControlError,
    collect_autopilot_status,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
)
from nostromo_hq.collectors.containers import collect_containers
from nostromo_hq.collectors.crew import CrewManager, parse_crew_log
from nostromo_hq.collectors.cve_researcher import CveResearcherError, CveResearcherManager
from nostromo_hq.collectors.dependencies import (
    DependenciesError,
    build_cyclonedx_sbom,
    build_dependencies_csv,
    collect_dependencies,
    filter_dependencies_payload,
)
from nostromo_hq.collectors.design_fleet_rerun import (
    collect_design_fleet_candidates,
    run_design_fleet_rerun,
)
from nostromo_hq.collectors.design_studio import (
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    DesignChatRunner,
    DesignStudioError,
    delete_project_design_ref,
    get_project_design,
    resolve_project_design_ref,
    run_design_chat,
    save_project_brand,
    save_project_design_ref,
    summarize_project_design,
)
from nostromo_hq.collectors.design_studio_concept import (
    DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
    DesignConceptRunner,
    build_concept_prompt,
    generate_design_concept,
)
from nostromo_hq.collectors.ide_mirror import (
    IdeMirrorError,
    build_ide_handoff_snapshot,
    collect_ide_live_session,
)
from nostromo_hq.collectors.metadata import collect_app_commit
from nostromo_hq.collectors.metrics import collect_metrics
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.metrics_llm_correlation import collect_metrics_llm_correlation
from nostromo_hq.collectors.metrics_model_benchmark import collect_metrics_model_benchmark
from nostromo_hq.collectors.overnight_pool import (
    OvernightPoolError,
    load_overnight_pool_state,
    record_overnight_user_activity,
    update_overnight_pool_state,
)
from nostromo_hq.collectors.power_profile import load_power_profile, save_power_profile
from nostromo_hq.collectors.project_archive import (
    ProjectArchiveError,
    archive_project,
    list_archived_projects,
    permanently_delete_archived_project,
    restore_project,
)
from nostromo_hq.collectors.telemetry import collect_telemetry
from nostromo_hq.collectors.ticket_estimator import (
    collect_ticket_estimates,
    estimate_ticket,
    load_telemetry_baseline,
)
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    bump_ticket,
    collect_tickets_overview,
    create_ticket,
    fetch_ticket_detail,
    post_ticket_dialogue,
    remove_ticket_overnight,
    set_ticket_overnight,
    unbump_ticket,
    update_ticket_status,
)
from nostromo_hq.collectors.timeline import (
    TimelineQueryError,
    clear_timeline_caches,
    collect_timeline,
)
from nostromo_hq.collectors.uber_agent import (
    UberAgentError,
    UberAgentManager,
    parse_upload_request_bytes,
)
from nostromo_hq.collectors.uber_handoff import (
    build_uber_to_ide_handoff,
    filter_ide_delta_payload,
)
from nostromo_hq.collectors.usage_quotas import (
    clear_usage_quotas_caches,
    collect_quota_snapshot,
    collect_usage_quotas,
    parse_agy_usage_output,
)
from nostromo_hq.collectors.workloads import collect_agent_resources, collect_workloads
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    collect_project_overview,
    collect_workspaces,
    get_project_git_diff,
    resolve_project_download,
    run_project_git_action,
)

__all__ = [
    "AutopilotControlError",
    "CollectorError",
    "CrewManager",
    "CveResearcherError",
    "CveResearcherManager",
    "DependenciesError",
    "MetricsHistoryStore",
    "OvernightPoolError",
    "ProjectArchiveError",
    "DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS",
    "DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS",
    "DesignChatRunner",
    "DesignConceptRunner",
    "DesignStudioError",
    "IdeMirrorError",
    "ProjectOverviewError",
    "TicketsServiceError",
    "TimelineQueryError",
    "UberAgentError",
    "UberAgentManager",
    "archive_project",
    "build_concept_prompt",
    "build_cyclonedx_sbom",
    "build_dependencies_csv",
    "build_ide_handoff_snapshot",
    "build_uber_to_ide_handoff",
    "bump_ticket",
    "clear_timeline_caches",
    "clear_usage_quotas_caches",
    "collect_agents",
    "collect_agent_resources",
    "collect_app_commit",
    "collect_audit_loops",
    "collect_autopilot_status",
    "collect_containers",
    "collect_dependencies",
    "collect_design_fleet_candidates",
    "collect_ide_live_session",
    "collect_metrics",
    "collect_metrics_llm_correlation",
    "collect_metrics_model_benchmark",
    "collect_project_overview",
    "collect_quota_snapshot",
    "collect_telemetry",
    "collect_ticket_estimates",
    "collect_tickets_overview",
    "collect_timeline",
    "collect_usage_quotas",
    "collect_workloads",
    "collect_workspaces",
    "create_ticket",
    "delete_project_design_ref",
    "estimate_ticket",
    "fetch_ticket_detail",
    "filter_dependencies_payload",
    "filter_ide_delta_payload",
    "list_archived_projects",
    "load_overnight_pool_state",
    "load_power_profile",
    "load_telemetry_baseline",
    "generate_design_concept",
    "get_project_design",
    "get_project_git_diff",
    "parse_agy_usage_output",
    "parse_crew_log",
    "parse_upload_request_bytes",
    "permanently_delete_archived_project",
    "post_ticket_dialogue",
    "record_overnight_user_activity",
    "remove_ticket_overnight",
    "resolve_project_design_ref",
    "resolve_project_download",
    "restore_project",
    "save_power_profile",
    "run_design_chat",
    "run_design_fleet_rerun",
    "run_project_git_action",
    "save_project_brand",
    "save_project_design_ref",
    "set_autopilot_enabled",
    "set_ticket_overnight",
    "summarize_project_design",
    "trigger_autopilot_sweep",
    "unbump_ticket",
    "update_overnight_pool_state",
    "update_ticket_status",
]
