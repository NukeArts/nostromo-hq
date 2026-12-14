"""Collector 3: Agent telemetry log parser and statistics."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TelemetryPayload, TelemetryRun

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
_CREW_SLOT_RE = re.compile(r"^crew[\s_-]*(\d+)$", re.IGNORECASE)
_TICKET_KEY_RE = re.compile(r"\bTKT-\d+\b", re.IGNORECASE)
_WINDOW_24H = timedelta(hours=24)
_FUTURE_CLOCK_SKEW = timedelta(minutes=5)


@dataclass(slots=True)
class _TelemetrySummary:
    total_runs: int
    ok_count: int
    pass_count: int
    fail_count: int
    other_count: int
    pass_rate_percent: float | None
    success_rate_percent: float | None
    role_counts: Counter[str]
    project_counts: Counter[str]
    crew_counts: Counter[str]
    statuses_seen: set[str]
    runs_24h: int
    fails_24h: int
    avg_cycles: float | None
    qa_pass_count: int
    qa_fail_count: int
    qa_pass_rate_percent: float | None
    ui_pass_count: int
    ui_fail_count: int
    ui_pass_rate_percent: float | None
    gate_pass_count: int
    gate_fail_count: int
    gate_pass_rate_percent: float | None
    clean_streak: int
    last_fail_ts: str | None
    last_fail_role: str | None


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


def _parse_timestamp_utc(ts: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    cleaned = ts.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        return None


def _parse_timestamp_sort_key(ts: str) -> tuple[int, float]:
    """Convert an ISO-8601 string to a comparable UTC timestamp tuple."""
    parsed = _parse_timestamp_utc(ts)
    if parsed is None:
        return (0, 0.0)
    return (1, parsed.timestamp())


def _resolve_reference_now(now: datetime | None) -> datetime:
    """Normalize an optional reference timestamp to timezone-aware UTC."""
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _percent(numerator: int, denominator: int) -> float | None:
    return round((numerator / denominator) * 100.0, 1) if denominator > 0 else None


def _parse_telemetry_lines(
    raw_lines: list[str],
    telemetry_file: Path,
) -> tuple[list[TelemetryRun], int]:
    """Decode JSONL telemetry records, sort newest-first, and count malformed lines."""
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
    return [run for _, run in parsed_entries], malformed_lines_count


def _summarize_telemetry_runs(
    all_runs: list[TelemetryRun],
    *,
    window_start: datetime,
    window_end: datetime,
) -> _TelemetrySummary:
    """Aggregate pass/fail rates, 24h KPIs, clean streak, and facet counts across runs."""
    ok_count = 0
    pass_count = 0
    fail_count = 0
    other_count = 0
    runs_24h = 0
    fails_24h = 0
    qa_pass_count = 0
    qa_fail_count = 0
    ui_pass_count = 0
    ui_fail_count = 0
    clean_streak = 0
    seen_fail = False
    last_fail_ts: str | None = None
    last_fail_role: str | None = None
    dev_cycles_by_ticket: Counter[str] = Counter()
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

        normalized_role = run.role.strip().lower()
        normalized_status = run.status.strip().lower()
        is_fail = normalized_status in {"fail", "error"}

        if normalized_status == "ok":
            ok_count += 1
        elif normalized_status == "pass":
            pass_count += 1
        elif is_fail:
            fail_count += 1
        else:
            other_count += 1

        if not seen_fail:
            if is_fail:
                seen_fail = True
                last_fail_ts = run.ts
                last_fail_role = run.role
            else:
                clean_streak += 1

        run_dt = _parse_timestamp_utc(run.ts)
        if run_dt is not None and window_start <= run_dt <= window_end:
            runs_24h += 1
            if is_fail:
                fails_24h += 1

        if normalized_role == "dev":
            if ticket_match := _TICKET_KEY_RE.search(run.notes):
                dev_cycles_by_ticket[ticket_match.group(0).upper()] += 1
        elif normalized_role == "qa":
            qa_pass_count += int(normalized_status == "pass")
            qa_fail_count += int(is_fail)
        elif normalized_role == "ui-grader":
            ui_pass_count += int(normalized_status == "pass")
            ui_fail_count += int(is_fail)

    total_runs = len(all_runs)
    avg_cycles = (
        round(sum(dev_cycles_by_ticket.values()) / len(dev_cycles_by_ticket), 1)
        if dev_cycles_by_ticket
        else None
    )
    gate_pass_count = qa_pass_count + ui_pass_count
    gate_fail_count = qa_fail_count + ui_fail_count
    return _TelemetrySummary(
        total_runs=total_runs,
        ok_count=ok_count,
        pass_count=pass_count,
        fail_count=fail_count,
        other_count=other_count,
        pass_rate_percent=_percent(pass_count, pass_count + fail_count),
        success_rate_percent=_percent(ok_count + pass_count, total_runs),
        role_counts=role_counts,
        project_counts=project_counts,
        crew_counts=crew_counts,
        statuses_seen=statuses_seen,
        runs_24h=runs_24h,
        fails_24h=fails_24h,
        avg_cycles=avg_cycles,
        qa_pass_count=qa_pass_count,
        qa_fail_count=qa_fail_count,
        qa_pass_rate_percent=_percent(qa_pass_count, qa_pass_count + qa_fail_count),
        ui_pass_count=ui_pass_count,
        ui_fail_count=ui_fail_count,
        ui_pass_rate_percent=_percent(ui_pass_count, ui_pass_count + ui_fail_count),
        gate_pass_count=gate_pass_count,
        gate_fail_count=gate_fail_count,
        gate_pass_rate_percent=_percent(gate_pass_count, gate_pass_count + gate_fail_count),
        clean_streak=clean_streak,
        last_fail_ts=last_fail_ts,
        last_fail_role=last_fail_role,
    )


def _filter_telemetry_runs(
    all_runs: list[TelemetryRun],
    *,
    project: str | None,
    role: str | None,
    status: str | None,
    crew: str | None,
) -> list[TelemetryRun]:
    """Filter parsed telemetry runs by optional case-insensitive facet criteria."""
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
    return filtered


def collect_telemetry(
    settings: DashboardSettings,
    *,
    project: str | None = None,
    role: str | None = None,
    status: str | None = None,
    crew: str | None = None,
    limit: int = DEFAULT_LIMIT,
    now: datetime | None = None,
) -> TelemetryPayload:
    """Read runs.jsonl, compute summary stats, and return filtered runs newest-first."""
    telemetry_file = settings.telemetry_file
    safe_limit = max(1, min(limit, MAX_LIMIT))
    reference_now = _resolve_reference_now(now)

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

    all_runs, malformed_lines_count = _parse_telemetry_lines(raw_lines, telemetry_file)
    summary = _summarize_telemetry_runs(
        all_runs,
        window_start=reference_now - _WINDOW_24H,
        window_end=reference_now + _FUTURE_CLOCK_SKEW,
    )
    filtered = _filter_telemetry_runs(
        all_runs,
        project=project,
        role=role,
        status=status,
        crew=crew,
    )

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
        total_runs=summary.total_runs,
        filtered_runs=len(filtered),
        ok_count=summary.ok_count,
        pass_count=summary.pass_count,
        fail_count=summary.fail_count,
        other_count=summary.other_count,
        pass_rate_percent=summary.pass_rate_percent,
        success_rate_percent=summary.success_rate_percent,
        malformed_lines_count=malformed_lines_count,
        by_role=dict(sorted(summary.role_counts.items())),
        by_project=dict(sorted(summary.project_counts.items())),
        by_crew=dict(sorted(summary.crew_counts.items(), key=lambda item: _crew_sort_key(item[0]))),
        available_projects=sorted(summary.project_counts.keys()),
        available_roles=sorted(summary.role_counts.keys()),
        available_statuses=sorted(summary.statuses_seen),
        available_crews=sorted(summary.crew_counts.keys(), key=_crew_sort_key),
        runs_24h=summary.runs_24h,
        avg_cycles=summary.avg_cycles,
        qa_pass_count=summary.qa_pass_count,
        qa_fail_count=summary.qa_fail_count,
        qa_pass_rate_percent=summary.qa_pass_rate_percent,
        ui_pass_count=summary.ui_pass_count,
        ui_fail_count=summary.ui_fail_count,
        ui_pass_rate_percent=summary.ui_pass_rate_percent,
        gate_pass_count=summary.gate_pass_count,
        gate_fail_count=summary.gate_fail_count,
        gate_pass_rate_percent=summary.gate_pass_rate_percent,
        fails_24h=summary.fails_24h,
        clean_streak=summary.clean_streak,
        last_fail_ts=summary.last_fail_ts,
        last_fail_role=summary.last_fail_role,
        runs=filtered[:safe_limit],
    )
