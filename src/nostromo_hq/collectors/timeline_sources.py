"""Timeline data source readers (JSONL, crew state, runs backfill, transcripts)."""

from __future__ import annotations

import errno
import json
import logging
import os
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.timeline_helpers import (
    _COMPLETED_AT_RE,
    _CREATED_AT_RE,
    _TRANSCRIPT_CACHE,
    _TRANSCRIPT_CACHE_LOCK,
    DEDUP_START_TOLERANCE_SEC,
    DEFAULT_RUNS_FALLBACK_DURATION_SEC,
    MAX_RUNS_FALLBACK_DURATION_SEC,
    MAX_TRANSCRIPT_CACHE_ENTRIES,
    MIN_RUNS_FALLBACK_DURATION_SEC,
    _canonical_role,
    _crew_sort_key,
    _extract_crew_from_text,
    _extract_ticket_from_text,
    _infer_role,
    _merge_intervals,
    _normalize_crew_id,
    _normalize_outcome,
    _normalize_ticket_key,
    _parse_iso_dt,
    _parse_non_negative_int,
    _ParsedTranscript,
    _RawSpan,
    _subtract_intervals,
    _TokenEvent,
)

logger = logging.getLogger(__name__)


def _read_crew_timeline_jsonl(path: Path) -> list[_RawSpan]:
    """Read stage intervals from append-only crew-timeline.jsonl."""
    if not path.is_file():
        return []
    spans: list[_RawSpan] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                start_dt = _parse_iso_dt(record.get("started_at") or record.get("start"))
                end_dt = _parse_iso_dt(record.get("finished_at") or record.get("end"))
                if start_dt is None or end_dt is None:
                    continue
                start_ts = start_dt.timestamp()
                end_ts = end_dt.timestamp()
                if end_ts <= start_ts:
                    continue
                stage = str(record.get("stage") or "STAGE").strip() or "STAGE"
                role = _infer_role(stage, roles=record.get("roles") or record.get("role"))
                outcome = _normalize_outcome(record.get("outcome"))
                project_raw = record.get("project")
                project = (
                    project_raw.strip()
                    if isinstance(project_raw, str) and project_raw.strip()
                    else None
                )
                spans.append(
                    _RawSpan(
                        crew_id=_normalize_crew_id(record.get("crew_id") or record.get("crew")),
                        ticket_key=_normalize_ticket_key(
                            record.get("ticket_key") or record.get("ticket")
                        ),
                        project=project,
                        stage=stage,
                        role=role,
                        outcome=outcome,
                        start_ts=start_ts,
                        end_ts=end_ts,
                        is_live=False,
                        source_priority=1,
                    )
                )
    except OSError as exc:
        logger.debug("Unable to read crew timeline file %s: %s", path, exc)
    return spans


def _is_process_alive(pid_raw: object) -> bool:
    """Return True if pid_raw refers to a live OS process (or is not a valid int PID)."""
    if not isinstance(pid_raw, int) or isinstance(pid_raw, bool):
        return True
    if pid_raw <= 1:
        return False
    try:
        os.kill(pid_raw, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH


def _parse_stage_timing_spans(
    stage_timings: list[Any],
    *,
    data: dict[str, Any],
    crew_id: str,
    ticket_key: str | None,
    project: str | None,
    run_status: str,
    current_stage: str,
    active_roles: Any,
    now_ts: float,
) -> tuple[list[_RawSpan], bool]:
    """Convert a crew-state ``stage_timings`` list into ``_RawSpan`` entries."""
    spans: list[_RawSpan] = []
    has_open_live_stage = False
    is_running = run_status == "running"
    total_timings = len(stage_timings)

    for idx, item in enumerate(stage_timings):
        if not isinstance(item, dict):
            continue
        stage = str(item.get("stage") or current_stage or "STAGE").strip() or "STAGE"
        start_dt = _parse_iso_dt(item.get("started_at"))
        if start_dt is None:
            continue
        start_ts = start_dt.timestamp()
        end_dt = _parse_iso_dt(item.get("finished_at"))
        is_live_span = False
        if end_dt is not None:
            end_ts = end_dt.timestamp()
        elif is_running:
            end_ts = max(now_ts, start_ts + 1.0)
            is_live_span = True
            has_open_live_stage = True
        else:
            fallback_end = _parse_iso_dt(data.get("finished_at")) or _parse_iso_dt(
                data.get("updated_at")
            )
            if fallback_end is None:
                continue
            end_ts = fallback_end.timestamp()

        if end_ts <= start_ts:
            continue

        is_last = idx == total_timings - 1
        if is_live_span:
            outcome = "running"
        elif is_last and run_status == "failed":
            outcome = "failed"
        else:
            outcome = _normalize_outcome(item.get("outcome"))

        role = _infer_role(
            stage,
            roles=item.get("roles") or (active_roles if is_live_span else None),
        )
        spans.append(
            _RawSpan(
                crew_id=crew_id,
                ticket_key=ticket_key,
                project=project,
                stage=stage,
                role=role,
                outcome=outcome,
                start_ts=start_ts,
                end_ts=end_ts,
                is_live=is_live_span,
                source_priority=2,
            )
        )
    return spans, has_open_live_stage


def _parse_legacy_crew_state_span(
    data: dict[str, Any],
    *,
    crew_id: str,
    ticket_key: str | None,
    project: str | None,
    run_status: str,
    current_stage: str,
    active_roles: Any,
    now_ts: float,
) -> _RawSpan | None:
    """Parse a legacy crew-state file containing only top-level started_at/finished_at."""
    start_dt = _parse_iso_dt(data.get("started_at"))
    if start_dt is None:
        return None
    start_ts = start_dt.timestamp()
    end_dt = _parse_iso_dt(data.get("finished_at"))
    is_live_span = False
    if end_dt is not None:
        end_ts = end_dt.timestamp()
    elif run_status == "running":
        end_ts = max(now_ts, start_ts + 1.0)
        is_live_span = True
    else:
        updated_dt = _parse_iso_dt(data.get("updated_at"))
        if updated_dt is None:
            return None
        end_ts = updated_dt.timestamp()

    if end_ts <= start_ts:
        return None
    stage_label = current_stage or "RUN"
    outcome = "running" if is_live_span else ("failed" if run_status == "failed" else "ok")
    return _RawSpan(
        crew_id=crew_id,
        ticket_key=ticket_key,
        project=project,
        stage=stage_label,
        role=_infer_role(stage_label, roles=active_roles),
        outcome=outcome,
        start_ts=start_ts,
        end_ts=end_ts,
        is_live=is_live_span,
        source_priority=3,
    )


def _parse_crew_state_file(file_path: Path, now_ts: float) -> list[_RawSpan]:
    """Parse a single crew-state JSON file into one or more raw timeline spans."""
    try:
        raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []

    crew_id = _normalize_crew_id(data.get("crew_id"))
    ticket_key = _normalize_ticket_key(data.get("ticket_key") or file_path.stem)
    project_raw = data.get("project")
    project = project_raw.strip() if isinstance(project_raw, str) and project_raw.strip() else None
    run_status = str(data.get("status") or "").strip().lower()
    if run_status == "running" and not _is_process_alive(data.get("pid")):
        run_status = "failed"

    current_stage = str(data.get("current_stage") or "").strip()
    active_roles = data.get("active_roles")
    stage_timings = data.get("stage_timings")

    if isinstance(stage_timings, list) and stage_timings:
        spans, has_open_live_stage = _parse_stage_timing_spans(
            stage_timings,
            data=data,
            crew_id=crew_id,
            ticket_key=ticket_key,
            project=project,
            run_status=run_status,
            current_stage=current_stage,
            active_roles=active_roles,
            now_ts=now_ts,
        )
        if run_status == "running" and not has_open_live_stage and current_stage:
            live_start_dt = _parse_iso_dt(data.get("stage_started_at")) or _parse_iso_dt(
                data.get("started_at")
            )
            if live_start_dt is not None:
                start_ts = live_start_dt.timestamp()
                spans.append(
                    _RawSpan(
                        crew_id=crew_id,
                        ticket_key=ticket_key,
                        project=project,
                        stage=current_stage,
                        role=_infer_role(current_stage, roles=active_roles),
                        outcome="running",
                        start_ts=start_ts,
                        end_ts=max(now_ts, start_ts + 1.0),
                        is_live=True,
                        source_priority=2,
                    )
                )
        return spans

    legacy_span = _parse_legacy_crew_state_span(
        data,
        crew_id=crew_id,
        ticket_key=ticket_key,
        project=project,
        run_status=run_status,
        current_stage=current_stage,
        active_roles=active_roles,
        now_ts=now_ts,
    )
    return [legacy_span] if legacy_span is not None else []


def _read_crew_state_dir(state_dir: Path, now_ts: float) -> list[_RawSpan]:
    """Read stage_timings, live open stages, and legacy runs from crew-state/*.json."""
    if not state_dir.is_dir():
        return []
    try:
        entries = sorted(state_dir.glob("*.json"))
    except OSError as exc:
        logger.debug("Unable to scan crew state dir %s: %s", state_dir, exc)
        return []

    spans: list[_RawSpan] = []
    for file_path in entries:
        spans.extend(_parse_crew_state_file(file_path, now_ts))
    return spans


def _parse_runs_jsonl_rows(
    runs_path: Path,
    window_start_ts: float,
    window_end_ts: float,
) -> list[tuple[float, str, str | None, str | None, str, str]]:
    """Read and filter telemetry rows from runs.jsonl within the expanded timeline window."""
    parsed_rows: list[tuple[float, str, str | None, str | None, str, str]] = []
    min_ts = window_start_ts - MAX_RUNS_FALLBACK_DURATION_SEC
    max_ts = window_end_ts + MAX_RUNS_FALLBACK_DURATION_SEC
    standalone_roles = {"security-auditor", "refactor-auditor", "design-checkup"}

    try:
        with runs_path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                ts_dt = _parse_iso_dt(rec.get("ts"))
                if ts_dt is None:
                    continue
                ts = ts_dt.timestamp()
                if ts < min_ts or ts > max_ts:
                    continue
                role = _canonical_role(str(rec.get("role") or "dev"))
                raw_crew = rec.get("crew")
                crew_id = (
                    "Standalone"
                    if not raw_crew and role in standalone_roles
                    else _normalize_crew_id(raw_crew)
                )
                notes = str(rec.get("notes") or "")
                ticket_key = _normalize_ticket_key(rec.get("ticket")) or _extract_ticket_from_text(
                    notes
                )
                project_raw = rec.get("project")
                project = (
                    project_raw.strip()
                    if isinstance(project_raw, str) and project_raw.strip()
                    else None
                )
                parsed_rows.append(
                    (ts, crew_id, ticket_key, project, role, _normalize_outcome(rec.get("status")))
                )
    except OSError as exc:
        logger.debug("Unable to read runs.jsonl backfill %s: %s", runs_path, exc)
        return []
    return parsed_rows


def _is_backfill_row_covered(
    ts: float,
    ticket_key: str | None,
    crew_existing: list[tuple[float, float, str | None]],
) -> bool:
    """Return True if a runs.jsonl row is already covered by a higher-priority span."""
    for ex_s, ex_e, ex_ticket in crew_existing:
        if ex_s - 60.0 <= ts <= ex_e + 60.0:
            return True
        if ticket_key and ex_ticket == ticket_key and abs(ts - ex_e) <= 300.0:
            return True
    return False


def _compute_backfill_start_ts(
    ts: float,
    prev_end: float | None,
    crew_existing: list[tuple[float, float, str | None]],
) -> float:
    """Infer a non-overlapping start timestamp for a runs.jsonl backfill span."""
    if prev_end is not None and MIN_RUNS_FALLBACK_DURATION_SEC <= (ts - prev_end) <= (
        MAX_RUNS_FALLBACK_DURATION_SEC
    ):
        start_ts = prev_end
    else:
        start_ts = ts - DEFAULT_RUNS_FALLBACK_DURATION_SEC
        if prev_end is not None and start_ts < prev_end:
            start_ts = max(prev_end, ts - MIN_RUNS_FALLBACK_DURATION_SEC)

    for _ex_s, ex_e, _ in crew_existing:
        if ex_e <= ts and ex_e > start_ts:
            start_ts = ex_e
    if ts - start_ts < 1.0:
        start_ts = ts - MIN_RUNS_FALLBACK_DURATION_SEC
    return start_ts


def _read_runs_jsonl_backfill(
    runs_path: Path,
    existing_spans: list[_RawSpan],
    window_start_ts: float,
    window_end_ts: float,
) -> list[_RawSpan]:
    """Backfill older activity from runs.jsonl when absent from crew-timeline/crew-state."""
    if not runs_path.is_file():
        return []

    parsed_rows = _parse_runs_jsonl_rows(runs_path, window_start_ts, window_end_ts)
    if not parsed_rows:
        return []
    parsed_rows.sort(key=lambda item: item[0])

    existing_by_crew: dict[str, list[tuple[float, float, str | None]]] = {}
    for sp in existing_spans:
        existing_by_crew.setdefault(sp.crew_id, []).append((sp.start_ts, sp.end_ts, sp.ticket_key))

    stage_name_map = {"security-auditor": "SECURITY-AUDIT", "refactor-auditor": "REFACTOR-AUDIT"}
    backfill: list[_RawSpan] = []
    last_end_by_crew: dict[str, float] = {}
    for ts, crew_id, ticket_key, project, role, outcome in parsed_rows:
        crew_existing = existing_by_crew.get(crew_id, [])
        if _is_backfill_row_covered(ts, ticket_key, crew_existing):
            last_end_by_crew[crew_id] = max(last_end_by_crew.get(crew_id, 0.0), ts)
            continue

        start_ts = _compute_backfill_start_ts(ts, last_end_by_crew.get(crew_id), crew_existing)
        backfill.append(
            _RawSpan(
                crew_id=crew_id,
                ticket_key=ticket_key,
                project=project,
                stage=stage_name_map.get(role, role.upper()),
                role=role,
                outcome=outcome,
                start_ts=start_ts,
                end_ts=ts,
                is_live=False,
                source_priority=4,
            )
        )
        last_end_by_crew[crew_id] = ts
    return backfill


def _deduplicate_spans(raw_spans: list[_RawSpan]) -> list[_RawSpan]:
    """Merge and deduplicate spans across crew-timeline.jsonl, crew-state, and reruns."""
    # Sort by source priority first (1 = authoritative crew-timeline), then start time
    ordered = sorted(
        raw_spans,
        key=lambda sp: (sp.source_priority, sp.start_ts, -sp.end_ts),
    )

    accepted: list[_RawSpan] = []
    for candidate in ordered:
        duplicate_idx: int | None = None
        for idx, existing in enumerate(accepted):
            if existing.crew_id != candidate.crew_id:
                continue

            same_ticket = (
                existing.ticket_key is not None
                and candidate.ticket_key is not None
                and existing.ticket_key == candidate.ticket_key
            ) or (existing.ticket_key is None and candidate.ticket_key is None)

            # Suppress coarse legacy crew-state run when finer stage spans exist for same ticket
            if (
                candidate.source_priority == 3
                and existing.source_priority in {1, 2}
                and same_ticket
                and existing.start_ts < candidate.end_ts
                and existing.end_ts > candidate.start_ts
            ):
                duplicate_idx = idx
                break

            same_stage = existing.stage.strip().upper() == candidate.stage.strip().upper()
            start_close = abs(existing.start_ts - candidate.start_ts) <= DEDUP_START_TOLERANCE_SEC

            if same_ticket and same_stage and start_close:
                duplicate_idx = idx
                break

        if duplicate_idx is not None:
            existing = accepted[duplicate_idx]
            # If same source priority, keep the richer / longer interval
            if candidate.source_priority == existing.source_priority and (
                candidate.end_ts > existing.end_ts or (not existing.project and candidate.project)
            ):
                accepted[duplicate_idx] = _RawSpan(
                    crew_id=existing.crew_id,
                    ticket_key=existing.ticket_key or candidate.ticket_key,
                    project=existing.project or candidate.project,
                    stage=existing.stage,
                    role=existing.role,
                    outcome=candidate.outcome
                    if candidate.end_ts > existing.end_ts
                    else existing.outcome,
                    start_ts=min(existing.start_ts, candidate.start_ts),
                    end_ts=max(existing.end_ts, candidate.end_ts),
                    is_live=existing.is_live and candidate.is_live,
                    source_priority=existing.source_priority,
                )
            continue

        accepted.append(candidate)

    accepted.sort(key=lambda sp: (_crew_sort_key(sp.crew_id), sp.start_ts, sp.end_ts))
    return accepted


def _read_transcript_steps(path: Path) -> list[dict[str, Any]]:
    """Read JSON dict steps from a transcript.jsonl file safely."""
    steps: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    steps.append(obj)
    except OSError as exc:
        logger.debug("Unable to read transcript %s: %s", path, exc)
    return steps


def _extract_transcript_metadata(steps: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Extract (ticket_key, crew_id) from step 0 and/or the first USER_INPUT step."""
    ticket_key: str | None = None
    crew_id: str | None = None
    for step in steps:
        step_type = str(step.get("type") or "").strip().upper()
        if step.get("step_index") != 0 and step_type != "USER_INPUT":
            continue
        content = step.get("content")
        if isinstance(content, str):
            ticket_key = ticket_key or _extract_ticket_from_text(content)
            crew_id = crew_id or _extract_crew_from_text(content)
        if (step_type == "USER_INPUT" and isinstance(content, str) and content.strip()) or (
            ticket_key is not None and crew_id is not None
        ):
            break
    return ticket_key, crew_id


def _find_next_step_timestamp(
    steps: list[dict[str, Any]],
    parsed_step_ts: list[float | None],
    start_idx: int,
) -> tuple[float | None, str]:
    """Return the next step's (timestamp, step_type) before a turn boundary."""
    for j in range(start_idx + 1, len(steps)):
        j_type = str(steps[j].get("type") or "").strip().upper()
        if parsed_step_ts[j] is not None:
            return parsed_step_ts[j], j_type
        if j_type in {"USER_INPUT", "SYSTEM_MESSAGE"}:
            break
    return None, ""


def _find_next_planner_timestamp(
    steps: list[dict[str, Any]],
    parsed_step_ts: list[float | None],
    start_idx: int,
) -> float | None:
    """Return the timestamp of the next PLANNER_RESPONSE before a turn boundary."""
    for j in range(start_idx + 1, len(steps)):
        j_type = str(steps[j].get("type") or "").strip().upper()
        if j_type in {"USER_INPUT", "SYSTEM_MESSAGE"}:
            break
        if j_type == "PLANNER_RESPONSE" and parsed_step_ts[j] is not None:
            return parsed_step_ts[j]
    return None


def _parse_tool_step_interval(
    step: dict[str, Any],
    created_ts: float | None,
    steps: list[dict[str, Any]],
    parsed_step_ts: list[float | None],
    idx: int,
) -> tuple[float | None, float | None]:
    """Resolve (start_ts, end_ts) for a local tool execution step."""
    content = step.get("content")
    header_slice = content[:256] if isinstance(content, str) else ""
    tool_start_dt = None
    tool_end_dt = _parse_iso_dt(step.get("completed_at"))

    if header_slice:
        m_start = _CREATED_AT_RE.search(header_slice)
        if m_start:
            tool_start_dt = _parse_iso_dt(m_start.group(1))
        if tool_end_dt is None:
            m_end = _COMPLETED_AT_RE.search(header_slice)
            if m_end:
                tool_end_dt = _parse_iso_dt(m_end.group(1))

    start_ts = tool_start_dt.timestamp() if tool_start_dt is not None else created_ts
    end_ts = tool_end_dt.timestamp() if tool_end_dt is not None else None
    if end_ts is None and start_ts is not None:
        end_ts = _find_next_planner_timestamp(steps, parsed_step_ts, idx)
    return start_ts, end_ts


def _extract_transcript_turn_spans(
    steps: list[dict[str, Any]],
) -> tuple[
    list[tuple[float, float]],
    list[tuple[float, float]],
    list[_TokenEvent],
    float | None,
    float | None,
]:
    """Extract raw cloud intervals, local intervals, token events, and (min_ts, max_ts)."""
    parsed_step_ts = [
        dt.timestamp() if (dt := _parse_iso_dt(step.get("created_at"))) is not None else None
        for step in steps
    ]
    cloud_raw: list[tuple[float, float]] = []
    local_raw: list[tuple[float, float]] = []
    tokens: list[_TokenEvent] = []
    min_ts: float | None = None
    max_ts: float | None = None

    def _track_bounds(s: float, e: float) -> None:
        nonlocal min_ts, max_ts
        min_ts = s if min_ts is None or s < min_ts else min_ts
        max_ts = e if max_ts is None or e > max_ts else max_ts

    for idx, step in enumerate(steps):
        step_type = str(step.get("type") or "").strip().upper()
        created_ts = parsed_step_ts[idx]

        if step_type == "PLANNER_RESPONSE":
            if created_ts is None:
                continue
            in_tok = _parse_non_negative_int(step.get("input_tokens"))
            out_tok = _parse_non_negative_int(step.get("output_tokens"))
            cache_tok = _parse_non_negative_int(step.get("cache_read_tokens"))
            if in_tok or out_tok or cache_tok:
                tokens.append(
                    _TokenEvent(
                        ts=created_ts,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cache_read_tokens=cache_tok,
                    )
                )
            completed_dt = _parse_iso_dt(step.get("completed_at"))
            next_ts, next_type = _find_next_step_timestamp(steps, parsed_step_ts, idx)
            if completed_dt is not None:
                end_ts: float | None = completed_dt.timestamp()
            elif next_ts is not None and next_type not in {"USER_INPUT", "SYSTEM_MESSAGE"}:
                end_ts = next_ts
            else:
                end_ts = None

            if end_ts is not None and end_ts > created_ts:
                cloud_raw.append((created_ts, end_ts))
                _track_bounds(created_ts, end_ts)
            else:
                _track_bounds(created_ts, created_ts)
        elif step_type not in {"USER_INPUT", "SYSTEM_MESSAGE", ""}:
            start_ts, end_ts = _parse_tool_step_interval(
                step, created_ts, steps, parsed_step_ts, idx
            )
            if start_ts is not None and end_ts is not None and end_ts > start_ts:
                local_raw.append((start_ts, end_ts))
                _track_bounds(start_ts, end_ts)
            elif start_ts is not None:
                _track_bounds(start_ts, start_ts)

    return cloud_raw, local_raw, tokens, min_ts, max_ts


def _parse_transcript_file(path: Path) -> _ParsedTranscript:
    """Parse a single transcript.jsonl file read-only into cloud/local intervals and tokens."""
    steps = _read_transcript_steps(path)
    if not steps:
        return _ParsedTranscript(
            ticket_key=None,
            crew_id=None,
            min_ts=None,
            max_ts=None,
            cloud_intervals=(),
            local_intervals=(),
            token_events=(),
        )

    ticket_key, crew_id = _extract_transcript_metadata(steps)
    cloud_raw, local_raw, tokens, min_ts, max_ts = _extract_transcript_turn_spans(steps)
    merged_cloud = _merge_intervals(cloud_raw)
    merged_local = _subtract_intervals(_merge_intervals(local_raw), merged_cloud)

    return _ParsedTranscript(
        ticket_key=ticket_key,
        crew_id=crew_id,
        min_ts=min_ts,
        max_ts=max_ts,
        cloud_intervals=tuple(merged_cloud),
        local_intervals=tuple(merged_local),
        token_events=tuple(tokens),
    )


def _get_cached_transcript(path: Path) -> _ParsedTranscript | None:
    """Load and cache a transcript.jsonl keyed by resolved path, mtime_ns, and size."""
    try:
        stat_result = path.stat()
    except OSError:
        return None
    cache_key = path.resolve()
    mtime_ns = stat_result.st_mtime_ns
    size = stat_result.st_size

    with _TRANSCRIPT_CACHE_LOCK:
        cached = _TRANSCRIPT_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size:
            return cached[2]

    parsed = _parse_transcript_file(path)

    with _TRANSCRIPT_CACHE_LOCK:
        if len(_TRANSCRIPT_CACHE) >= MAX_TRANSCRIPT_CACHE_ENTRIES:
            # Evict oldest inserted entry to keep memory bounded
            _TRANSCRIPT_CACHE.pop(next(iter(_TRANSCRIPT_CACHE)), None)
        _TRANSCRIPT_CACHE[cache_key] = (mtime_ns, size, parsed)
    return parsed


def _collect_transcripts_in_window(
    transcripts_dir: Path,
    window_start_ts: float,
    window_end_ts: float,
) -> list[_ParsedTranscript]:
    """Scan transcripts_dir for transcript.jsonl files overlapping [window_start, window_end]."""
    if not transcripts_dir.is_dir():
        return []

    results: list[_ParsedTranscript] = []
    try:
        brain_entries = list(transcripts_dir.iterdir())
    except OSError as exc:
        logger.debug("Unable to scan transcripts dir %s: %s", transcripts_dir, exc)
        return []

    for entry in brain_entries:
        if not entry.is_dir():
            continue
        transcript_path = entry / ".system_generated" / "logs" / "transcript.jsonl"
        try:
            st = transcript_path.stat()
        except OSError:
            continue
        # Fast-path skip genuinely ancient files modified before the requested window
        if st.st_mtime < window_start_ts - 60.0:
            continue
        parsed = _get_cached_transcript(transcript_path)
        if parsed is None or parsed.min_ts is None or parsed.max_ts is None:
            continue
        if parsed.max_ts < window_start_ts or parsed.min_ts > window_end_ts:
            continue
        results.append(parsed)
    return results
