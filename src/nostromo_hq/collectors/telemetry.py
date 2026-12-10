"""Collector 3: Agent telemetry log parser and statistics."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TelemetryPayload, TelemetryRun

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
_CREW_SLOT_RE = re.compile(r"^crew[\s_-]*(\d+)$", re.IGNORECASE)


def _parse_crew(value: Any) -> str | None:
    """Safely parse and trim an optional crew slot string from raw JSON."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _crew_sort_key(label: str) -> tuple[int, int, str, str]:
    """Sort numeric crew slots naturally (Crew 1, Crew 2, Crew 10) before custom labels."""
    match = _CREW_SLOT_RE.match(label.strip())
    if match:
        return (0, int(match.group(1)), label.casefold(), label)
    return (1, 0, label.casefold(), label)


def _parse_timestamp_sort_key(ts: str) -> tuple[int, float]:
    """Convert an ISO-8601 string to a comparable UTC timestamp tuple."""
    if not ts:
        return (0, 0.0)
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return (1, parsed.timestamp())
    except ValueError:
        return (0, 0.0)


def collect_telemetry(
    settings: DashboardSettings,
    *,
    project: str | None = None,
    role: str | None = None,
    status: str | None = None,
    crew: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> TelemetryPayload:
    """Read runs.jsonl, compute summary stats, and return filtered runs newest-first."""
    telemetry_file = settings.telemetry_file
    safe_limit = max(1, min(limit, MAX_LIMIT))

    if not telemetry_file.exists():
        return TelemetryPayload(
            status="ok",
            error=None,
            telemetry_file=str(telemetry_file),
        )

    try:
        raw_lines = telemetry_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        message = f"Failed to read telemetry file {telemetry_file}: {exc}"
        logger.warning("%s", message)
        return TelemetryPayload(
            status="unavailable",
            error=message,
            telemetry_file=str(telemetry_file),
        )

    parsed_entries: list[tuple[int, TelemetryRun]] = []
    malformed_lines_count = 0

    for line_no, raw_line in enumerate(raw_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            data = json.loads(stripped)
            if not isinstance(data, dict):
                raise ValueError("JSON line is not an object")
            run = TelemetryRun(
                ts=str(data.get("ts") or ""),
                project=str(data.get("project") or "unknown"),
                role=str(data.get("role") or "unknown"),
                status=str(data.get("status") or "unknown"),
                notes=str(data.get("notes") or ""),
                crew=_parse_crew(data.get("crew")),
            )
            parsed_entries.append((line_no, run))
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            malformed_lines_count += 1
            logger.warning(
                "Skipping malformed telemetry line %d in %s: %s",
                line_no,
                telemetry_file,
                exc,
            )

    parsed_entries.sort(
        key=lambda item: (*_parse_timestamp_sort_key(item[1].ts), item[0]),
        reverse=True,
    )
    all_runs = [run for _, run in parsed_entries]

    total_runs = len(all_runs)
    ok_count = 0
    pass_count = 0
    fail_count = 0
    other_count = 0
    role_counts: Counter[str] = Counter()
    project_counts: Counter[str] = Counter()
    crew_counts: Counter[str] = Counter()
    statuses_seen: set[str] = set()

    for run in all_runs:
        role_counts[run.role] += 1
        project_counts[run.project] += 1
        if run.crew is not None:
            crew_counts[run.crew] += 1
        statuses_seen.add(run.status)

        normalized_status = run.status.strip().lower()
        if normalized_status == "ok":
            ok_count += 1
        elif normalized_status == "pass":
            pass_count += 1
        elif normalized_status in {"fail", "error"}:
            fail_count += 1
        else:
            other_count += 1

    graded_total = pass_count + fail_count
    pass_rate_percent = round((pass_count / graded_total) * 100.0, 1) if graded_total > 0 else None
    success_rate_percent = (
        round(((ok_count + pass_count) / total_runs) * 100.0, 1) if total_runs > 0 else None
    )

    project_filter = project.strip().lower() if project and project.strip() else None
    role_filter = role.strip().lower() if role and role.strip() else None
    status_filter = status.strip().lower() if status and status.strip() else None
    crew_filter = crew.strip().lower() if crew and crew.strip() else None

    filtered: list[TelemetryRun] = []
    for run in all_runs:
        if project_filter and run.project.strip().lower() != project_filter:
            continue
        if role_filter and run.role.strip().lower() != role_filter:
            continue
        if status_filter and run.status.strip().lower() != status_filter:
            continue
        if crew_filter and (run.crew is None or run.crew.strip().lower() != crew_filter):
            continue
        filtered.append(run)

    collector_status = "degraded" if malformed_lines_count > 0 else "ok"
    collector_error = (
        f"Skipped {malformed_lines_count} malformed JSON line(s)"
        if malformed_lines_count > 0
        else None
    )

    return TelemetryPayload(
        status=collector_status,
        error=collector_error,
        telemetry_file=str(telemetry_file),
        total_runs=total_runs,
        filtered_runs=len(filtered),
        ok_count=ok_count,
        pass_count=pass_count,
        fail_count=fail_count,
        other_count=other_count,
        pass_rate_percent=pass_rate_percent,
        success_rate_percent=success_rate_percent,
        malformed_lines_count=malformed_lines_count,
        by_role=dict(sorted(role_counts.items())),
        by_project=dict(sorted(project_counts.items())),
        by_crew=dict(sorted(crew_counts.items(), key=lambda item: _crew_sort_key(item[0]))),
        available_projects=sorted(project_counts.keys()),
        available_roles=sorted(role_counts.keys()),
        available_statuses=sorted(statuses_seen),
        available_crews=sorted(crew_counts.keys(), key=_crew_sort_key),
        runs=filtered[:safe_limit],
    )
