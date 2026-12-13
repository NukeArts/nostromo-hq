"""Zero-network, telemetry-calibrated ticket effort & Nightly Advisor estimator."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Literal

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    TicketDetailProxy,
    TicketEstimate,
    TicketEstimatesPayload,
    TicketsOverviewPayload,
    TicketSummary,
)

logger = logging.getLogger(__name__)

MAX_CREW_STATE_BYTES = 512 * 1024
MIN_SAMPLE_DURATION_SEC = 30.0
MAX_SAMPLE_DURATION_SEC = 12 * 3600.0
MIN_ESTIMATE_MINUTES = 1
MAX_ESTIMATE_MINUTES = 240

_DEFAULT_MINUTES_BY_TYPE: dict[str, float] = {
    "docs": 12.0,
    "bug": 18.0,
    "chore": 22.0,
    "task": 24.0,
    "research": 25.0,
    "feature": 32.0,
    "refactor": 38.0,
}

_CANONICAL_TYPE_ALIASES: dict[str, str] = {
    "bug": "bug",
    "bugfix": "bug",
    "fix": "bug",
    "hotfix": "bug",
    "feat": "feature",
    "feature": "feature",
    "enhancement": "feature",
    "task": "task",
    "chore": "chore",
    "maintenance": "chore",
    "ops": "chore",
    "refactor": "refactor",
    "cleanup": "refactor",
    "tech-debt": "refactor",
    "techdebt": "refactor",
    "doc": "docs",
    "docs": "docs",
    "documentation": "docs",
    "research": "research",
    "spike": "research",
}

_TICKET_KEY_RE = re.compile(r"\bTKT-\d+\b", re.IGNORECASE)
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+", re.MULTILINE)
_HEADING_LINE_RE = re.compile(r"^\s*#{1,4}\s+", re.MULTILINE)
_AC_ITEM_RE = re.compile(r"\bAC-\d+\b", re.IGNORECASE)

_HIGH_COMPLEXITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(refactor|rewrite|overhaul|modulariz\w*|split\s+monolith)\b", re.I),
    re.compile(r"\b(migrat\w+|schema\s+change|database\s+schema|backfill)\b", re.I),
    re.compile(r"\b(architecture|pipeline|concurrency|worktree|parallel|orchestrat\w*)\b", re.I),
    re.compile(r"\b(multi-?file|across\s+all|all\s+repos|batch|audit|security\s+audit)\b", re.I),
    re.compile(r"\b(end-?to-?end|e2e|full-?stack|backend\s+and\s+frontend)\b", re.I),
)

_LOW_COMPLEXITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(typo|copy\s+fix|rename|bump\s+version|one-?liner|quick\s+fix)\b", re.I),
    re.compile(r"\b(tweak|minor|small\s+fix|label\s+fix|padding|margin|alignment)\b", re.I),
)

_HIGH_HUMAN_BENEFIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(ui|ux|css|theme|dark\s+mode|light\s+mode|contrast|visual|layout|responsive|mobile)\b",
        re.I,
    ),
    re.compile(
        r"\b(button|modal|drawer|tooltip|card|pill|badge|tab|header|sidebar|dialog|form|dropdown)\b",
        re.I,
    ),
    re.compile(
        r"\b(chart|graph|sparkline|timeline|dashboard|frontend|preview|scroll|hover|click|keyboard|shortcut)\b",
        re.I,
    ),
    re.compile(
        r"\b(broken|crash|regression|overflow|clipping|clipped|blank|flicker|jitter|cls|user-?facing|interactive)\b",
        re.I,
    ),
)

_LOW_HUMAN_BENEFIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(refactor|cleanup|clean\s+up|dead\s+code|dedup\w*|extract\s+module|split\s+file|monolith)\b",
        re.I,
    ),
    re.compile(
        r"\b(batch|chore|lint|ruff|format|deps|dependenc\w+|upgrade|bump\s+deps|ci\b|infra\b)\b",
        re.I,
    ),
    re.compile(
        r"\b(audit|security\s+audit|migrat\w+|backfill|cron|systemd|script|internal|logging|telemetry|archive|prune)\b",
        re.I,
    ),
    re.compile(r"\b(readme|changelog|docs?\b|documentation|unit\s+test|test\s+suite)\b", re.I),
)


@dataclass
class TelemetryBaseline:
    """Aggregated local duration and cycle/failure baselines for ticket estimation."""

    by_project_type: dict[tuple[str, str], list[float]] = field(
        default_factory=lambda: defaultdict(list)
    )
    by_project: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    by_type: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    all_durations: list[float] = field(default_factory=list)
    project_avg_cycles: dict[str, float] = field(default_factory=dict)
    project_fail_rate: dict[str, float] = field(default_factory=dict)
    project_run_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_duration_samples(self) -> int:
        return len(self.all_durations)

    @property
    def total_telemetry_samples(self) -> int:
        if self.all_durations:
            return len(self.all_durations)
        return sum(self.project_run_counts.values())

    @property
    def has_telemetry(self) -> bool:
        return self.total_telemetry_samples > 0


def _normalize_project(project: str | None) -> str:
    return str(project or "").strip().lower()


def _normalize_ticket_type(raw_type: str | None, branch: str | None = None) -> str:
    cleaned = str(raw_type or "").strip().lower()
    if cleaned in _CANONICAL_TYPE_ALIASES:
        return _CANONICAL_TYPE_ALIASES[cleaned]
    if branch:
        prefix = str(branch).strip().split("/", 1)[0].strip().lower()
        if prefix in _CANONICAL_TYPE_ALIASES:
            return _CANONICAL_TYPE_ALIASES[prefix]
    return "task"


def _parse_iso_utc(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        return None


def _extract_duration_minutes(record: dict[str, object]) -> float | None:
    """Extract a sane completed-run duration in minutes from a crew-state dict."""
    total_sec = record.get("total_duration_sec")
    duration_sec: float | None = None
    if isinstance(total_sec, (int, float)) and not isinstance(total_sec, bool):
        duration_sec = float(total_sec)
    else:
        started = _parse_iso_utc(record.get("started_at"))
        finished = _parse_iso_utc(record.get("finished_at") or record.get("updated_at"))
        if started is not None and finished is not None:
            duration_sec = (finished - started).total_seconds()

    if duration_sec is None:
        return None
    if not (MIN_SAMPLE_DURATION_SEC <= duration_sec <= MAX_SAMPLE_DURATION_SEC):
        return None
    return duration_sec / 60.0


def _load_crew_state_samples(crew_state_dir: Path, baseline: TelemetryBaseline) -> None:
    """Populate duration samples from completed local crew-state/*.json records."""
    if not crew_state_dir.is_dir():
        return
    try:
        candidates = sorted(crew_state_dir.glob("*.json"))
    except OSError as exc:
        logger.warning("Unable to scan crew-state dir %s: %s", crew_state_dir, exc)
        return

    for path in candidates:
        try:
            if not path.is_file() or path.stat().st_size > MAX_CREW_STATE_BYTES:
                continue
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.debug("Skipping unreadable crew-state file %s: %s", path, exc)
            continue

        if not isinstance(data, dict):
            continue
        status = str(data.get("status") or "").strip().lower()
        if status != "succeeded":
            continue

        duration_min = _extract_duration_minutes(data)
        if duration_min is None:
            continue

        project = _normalize_project(
            data.get("project") if isinstance(data.get("project"), str) else None
        )
        branch = data.get("branch") if isinstance(data.get("branch"), str) else None
        explicit_type = data.get("type") if isinstance(data.get("type"), str) else None
        ticket_type = _normalize_ticket_type(explicit_type, branch=branch)

        baseline.all_durations.append(duration_min)
        baseline.by_type[ticket_type].append(duration_min)
        if project:
            baseline.by_project[project].append(duration_min)
            baseline.by_project_type[(project, ticket_type)].append(duration_min)


def _load_runs_jsonl_signals(runs_path: Path, baseline: TelemetryBaseline) -> None:
    """Populate per-project cycle and failure rate signals from runs.jsonl."""
    if not runs_path.is_file():
        return
    try:
        raw_lines = runs_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        logger.warning("Unable to read telemetry file %s: %s", runs_path, exc)
        return

    project_totals: Counter[str] = Counter()
    project_fails: Counter[str] = Counter()
    dev_cycles_by_project_ticket: dict[str, Counter[str]] = defaultdict(Counter)

    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue

        project = _normalize_project(
            data.get("project") if isinstance(data.get("project"), str) else None
        )
        if not project:
            continue

        role = str(data.get("role") or "").strip().lower()
        status = str(data.get("status") or "").strip().lower()
        notes = str(data.get("notes") or "")

        project_totals[project] += 1
        if status in {"fail", "failed", "error"}:
            project_fails[project] += 1

        if role == "dev":
            explicit_ticket = data.get("ticket")
            ticket_match = (
                explicit_ticket.strip().upper()
                if isinstance(explicit_ticket, str) and explicit_ticket.strip()
                else None
            )
            if not ticket_match:
                m = _TICKET_KEY_RE.search(notes)
                if m:
                    ticket_match = m.group(0).upper()
            if ticket_match:
                dev_cycles_by_project_ticket[project][ticket_match] += 1

    for project, total in project_totals.items():
        baseline.project_run_counts[project] = total
        baseline.project_fail_rate[project] = project_fails[project] / total if total > 0 else 0.0
        ticket_cycles = dev_cycles_by_project_ticket.get(project)
        if ticket_cycles:
            baseline.project_avg_cycles[project] = sum(ticket_cycles.values()) / len(ticket_cycles)


def load_telemetry_baseline(settings: DashboardSettings) -> TelemetryBaseline:
    """Load local crew-state and runs.jsonl baselines without any network calls."""
    baseline = TelemetryBaseline()
    _load_crew_state_samples(settings.crew_state_dir, baseline)
    runs_path = settings.runs_jsonl_path or settings.telemetry_file
    _load_runs_jsonl_signals(runs_path, baseline)
    return baseline


def _score_complexity(
    ticket_type: str,
    title: str,
    description: str,
) -> Literal["low", "medium", "high"]:
    """Score deterministic ticket complexity from type, structure, and scope keywords."""
    score = 0
    if ticket_type == "refactor":
        score += 2
    elif ticket_type == "feature":
        score += 1
    elif ticket_type in {"bug", "docs"}:
        score -= 1

    combined = f"{title}\n{description}".strip()
    length = len(combined)
    if length < 80:
        score -= 1
    elif length > 600:
        score += 2
    elif length >= 240:
        score += 1

    bullets = len(_BULLET_LINE_RE.findall(description))
    headings = len(_HEADING_LINE_RE.findall(description))
    ac_items = len(_AC_ITEM_RE.findall(description))
    structure_items = bullets + ac_items
    if structure_items >= 8 or headings >= 4:
        score += 2
    elif structure_items >= 4 or headings >= 2:
        score += 1

    high_hits = sum(1 for pat in _HIGH_COMPLEXITY_PATTERNS if pat.search(combined))
    score += min(3, high_hits)

    low_hits = sum(1 for pat in _LOW_COMPLEXITY_PATTERNS if pat.search(combined))
    if high_hits == 0:
        score -= min(2, low_hits)

    if score <= 0:
        return "low"
    if score <= 2:
        return "medium"
    return "high"


def _score_human_benefit(
    ticket_type: str,
    title: str,
    description: str,
) -> Literal["high", "medium", "low"]:
    """Score immediate interactive human-testing benefit (high for visible UI/UX/bugs)."""
    combined = f"{title}\n{description}".strip()
    score = 0

    if ticket_type == "bug":
        score += 2
    elif ticket_type == "feature":
        score += 1
    elif ticket_type in {"chore", "refactor", "docs"}:
        score -= 2

    high_hits = sum(1 for pat in _HIGH_HUMAN_BENEFIT_PATTERNS if pat.search(combined))
    if high_hits >= 2:
        score += 3
    elif high_hits == 1:
        score += 2

    low_hits = sum(1 for pat in _LOW_HUMAN_BENEFIT_PATTERNS if pat.search(combined))
    score -= min(3, low_hits)

    if score >= 2:
        return "high"
    if score <= -1:
        return "low"
    return "medium"


def _resolve_base_minutes(
    project: str,
    ticket_type: str,
    baseline: TelemetryBaseline,
) -> tuple[float, Literal["telemetry", "default"], int]:
    """Select the most specific calibrated baseline duration in minutes."""
    type_default = _DEFAULT_MINUTES_BY_TYPE.get(ticket_type, 24.0)
    task_default = _DEFAULT_MINUTES_BY_TYPE["task"]
    type_ratio = type_default / task_default

    pt_samples = baseline.by_project_type.get((project, ticket_type), [])
    p_samples = baseline.by_project.get(project, [])
    t_samples = baseline.by_type.get(ticket_type, [])

    if len(pt_samples) >= 2:
        return float(median(pt_samples)), "telemetry", len(pt_samples)
    if len(pt_samples) == 1 and len(p_samples) >= 2:
        blended = 0.6 * pt_samples[0] + 0.4 * float(median(p_samples))
        return blended, "telemetry", len(p_samples)
    if len(pt_samples) == 1:
        return pt_samples[0], "telemetry", 1
    if p_samples:
        return float(median(p_samples)) * type_ratio, "telemetry", len(p_samples)
    if t_samples:
        return float(median(t_samples)), "telemetry", len(t_samples)
    if baseline.all_durations:
        return (
            float(median(baseline.all_durations)) * type_ratio,
            "telemetry",
            len(baseline.all_durations),
        )

    project_runs = baseline.project_run_counts.get(project, 0)
    if project_runs >= 2:
        return type_default, "telemetry", project_runs

    return type_default, "default", 0


def _compute_friction_factor(project: str, baseline: TelemetryBaseline) -> float:
    """Compute a mild bounded multiplier from project cycle & failure telemetry."""
    if not project or baseline.project_run_counts.get(project, 0) < 2:
        return 1.0
    avg_cycles = baseline.project_avg_cycles.get(project, 1.0)
    fail_rate = baseline.project_fail_rate.get(project, 0.0)
    cycle_bump = max(0.0, avg_cycles - 1.0) * 0.12
    fail_bump = max(0.0, fail_rate) * 0.25
    return min(1.35, max(0.90, 1.0 + cycle_bump + fail_bump))


def _round_minutes(value: float) -> int:
    """Round minute estimates to clean human-readable increments."""
    clamped = max(float(MIN_ESTIMATE_MINUTES), min(float(MAX_ESTIMATE_MINUTES), value))
    if clamped >= 25.0:
        return max(MIN_ESTIMATE_MINUTES, int(round(clamped / 5.0) * 5))
    return max(MIN_ESTIMATE_MINUTES, int(round(clamped)))


def _format_est_label(est_min: int, est_max: int) -> str:
    """Format a compact estimate duration label like '~15m' or '~1h 15m'."""
    mid = max(1, int(round((est_min + est_max) / 2.0)))
    if mid < 60:
        return f"~{mid}m"
    hours, mins = divmod(mid, 60)
    return f"~{hours}h {mins}m" if mins else f"~{hours}h"


def estimate_ticket(
    ticket: TicketSummary,
    baseline: TelemetryBaseline | None = None,
    *,
    settings: DashboardSettings | None = None,
) -> TicketEstimate:
    """Compute a deterministic, telemetry-calibrated TicketEstimate for a ticket."""
    resolved_baseline = baseline
    if resolved_baseline is None:
        resolved_baseline = (
            load_telemetry_baseline(settings) if settings is not None else TelemetryBaseline()
        )

    project = _normalize_project(ticket.project)
    ticket_type = _normalize_ticket_type(ticket.type, branch=ticket.branch)
    title = str(ticket.title or "")
    description = str(ticket.description or "")

    complexity = _score_complexity(ticket_type, title, description)
    human_benefit = _score_human_benefit(ticket_type, title, description)

    base_minutes, calibration_source, sample_count = _resolve_base_minutes(
        project, ticket_type, resolved_baseline
    )
    friction_factor = _compute_friction_factor(project, resolved_baseline)

    complexity_multiplier = {"low": 0.78, "medium": 1.0, "high": 1.35}[complexity]
    center = base_minutes * complexity_multiplier * friction_factor

    if calibration_source == "telemetry" and sample_count >= 5:
        spread = 0.15
    elif calibration_source == "telemetry":
        spread = 0.20
    else:
        spread = 0.25

    est_min = _round_minutes(center * (1.0 - spread))
    est_max = _round_minutes(center * (1.0 + spread))
    if est_max < est_min:
        est_max = est_min
    est_label = _format_est_label(est_min, est_max)

    if human_benefit == "low" and (complexity in {"medium", "high"} or est_max >= 25):
        recommend_overnight = True
        recommendation_label = "Overnight"
        recommendation_reason = (
            f"Internal/maintenance scope ({est_label}) with low immediate UI-testing "
            "benefit — ideal for the Overnight Pool."
        )
    elif complexity == "high" and human_benefit != "high" and est_max >= 30:
        recommend_overnight = True
        recommendation_label = "Overnight"
        recommendation_reason = (
            f"High-complexity effort ({est_label}) with modest interactive review "
            "urgency — well suited for Overnight execution."
        )
    elif est_min >= 45 and human_benefit != "high":
        recommend_overnight = True
        recommendation_label = "Overnight"
        recommendation_reason = (
            f"Extended runtime ({est_label}) without urgent daytime visual review — "
            "queue Overnight to keep daytime slots responsive."
        )
    else:
        recommend_overnight = False
        recommendation_label = "Daytime"
        if human_benefit == "high":
            recommendation_reason = (
                f"High immediate interactive/UI testing value ({est_label}) — "
                "best run during Daytime for prompt visual review."
            )
        elif complexity == "low" and est_max < 25:
            recommendation_reason = (
                f"Quick turnaround ({est_label}) — fast enough to run right away "
                "in the Daytime queue."
            )
        else:
            recommendation_reason = (
                f"Balanced effort ({est_label}) with active review benefit — "
                "suited for the Daytime queue."
            )

    return TicketEstimate(
        complexity=complexity,
        est_minutes_min=est_min,
        est_minutes_max=est_max,
        est_label=est_label,
        human_benefit=human_benefit,
        recommend_overnight=recommend_overnight,
        recommendation_label=recommendation_label,
        recommendation_reason=recommendation_reason,
        calibration_source=calibration_source,
        sample_count=sample_count,
    )


def _is_done_ticket(ticket: TicketSummary) -> bool:
    return str(ticket.status or "").strip().lower() == "done"


def attach_estimates_to_tickets(
    tickets: list[TicketSummary],
    settings: DashboardSettings,
    *,
    baseline: TelemetryBaseline | None = None,
) -> list[TicketSummary]:
    """Attach fresh TicketEstimate payloads to all non-done tickets in a batch."""
    if not tickets:
        return tickets
    resolved_baseline = baseline if baseline is not None else load_telemetry_baseline(settings)
    for ticket in tickets:
        if _is_done_ticket(ticket):
            ticket.estimate = None
        else:
            ticket.estimate = estimate_ticket(ticket, baseline=resolved_baseline)
    return tickets


def attach_estimate_to_ticket[TicketT: (TicketSummary, TicketDetailProxy)](
    ticket: TicketT,
    settings: DashboardSettings,
    *,
    baseline: TelemetryBaseline | None = None,
) -> TicketT:
    """Attach a fresh TicketEstimate to a single ticket when non-done."""
    if _is_done_ticket(ticket):
        ticket.estimate = None
        return ticket
    resolved_baseline = baseline if baseline is not None else load_telemetry_baseline(settings)
    ticket.estimate = estimate_ticket(ticket, baseline=resolved_baseline)
    return ticket


def collect_ticket_estimates(
    settings: DashboardSettings,
    *,
    overview: TicketsOverviewPayload | None = None,
) -> TicketEstimatesPayload:
    """Collect calibrated estimates for all open/non-done tickets."""
    baseline = load_telemetry_baseline(settings)
    calibration_source: Literal["telemetry", "default"] = (
        "telemetry" if baseline.has_telemetry else "default"
    )
    sample_count = baseline.total_telemetry_samples

    if overview is None:
        from nostromo_hq.collectors.tickets import collect_tickets_overview

        resolved_overview = collect_tickets_overview(settings)
    else:
        resolved_overview = overview

    if resolved_overview.status != "ok":
        return TicketEstimatesPayload(
            status=resolved_overview.status,
            error=resolved_overview.error,
            calibration_source=calibration_source,
            sample_count=sample_count,
            total=0,
            estimates={},
        )

    estimates: dict[str, TicketEstimate] = {}
    for ticket in resolved_overview.tickets:
        if _is_done_ticket(ticket):
            continue
        est = ticket.estimate or estimate_ticket(ticket, baseline=baseline)
        estimates[ticket.ticket_key] = est

    return TicketEstimatesPayload(
        status="ok",
        error=None,
        calibration_source=calibration_source,
        sample_count=sample_count,
        total=len(estimates),
        estimates=estimates,
    )
