"""Data collectors for nostromo-hq."""

from nostromo_hq.collectors.agents import collect_agents
from nostromo_hq.collectors.autopilot import (
    AutopilotControlError,
    collect_autopilot_status,
    set_autopilot_enabled,
    trigger_autopilot_sweep,
)
from nostromo_hq.collectors.containers import collect_containers
from nostromo_hq.collectors.crew import CrewManager, parse_crew_log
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
from nostromo_hq.collectors.metadata import collect_app_commit
from nostromo_hq.collectors.metrics import collect_metrics
from nostromo_hq.collectors.telemetry import collect_telemetry
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    collect_tickets_overview,
    create_ticket,
    fetch_ticket_detail,
    post_ticket_dialogue,
    update_ticket_status,
)
from nostromo_hq.collectors.uber_agent import (
    UberAgentError,
    UberAgentManager,
    parse_upload_request_bytes,
)
from nostromo_hq.collectors.workloads import collect_workloads
from nostromo_hq.collectors.workspaces import (
    ProjectOverviewError,
    collect_project_overview,
    collect_workspaces,
    resolve_project_download,
)

__all__ = [
    "AutopilotControlError",
    "CrewManager",
    "DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS",
    "DesignChatRunner",
    "DesignStudioError",
    "ProjectOverviewError",
    "TicketsServiceError",
    "UberAgentError",
    "UberAgentManager",
    "collect_agents",
    "collect_app_commit",
    "collect_autopilot_status",
    "collect_containers",
    "collect_metrics",
    "collect_project_overview",
    "collect_telemetry",
    "collect_tickets_overview",
    "collect_workloads",
    "collect_workspaces",
    "create_ticket",
    "delete_project_design_ref",
    "fetch_ticket_detail",
    "get_project_design",
    "parse_crew_log",
    "parse_upload_request_bytes",
    "post_ticket_dialogue",
    "resolve_project_design_ref",
    "resolve_project_download",
    "run_design_chat",
    "save_project_brand",
    "save_project_design_ref",
    "set_autopilot_enabled",
    "summarize_project_design",
    "trigger_autopilot_sweep",
    "update_ticket_status",
]
