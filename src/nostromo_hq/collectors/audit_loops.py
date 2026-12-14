"""Cross-project collector aggregating Security Harden and Refactor Until Clean loops."""

from __future__ import annotations

import copy
import json
import logging
import os
import stat
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.security_audit_loop import (
    _COUNT_KEYS,
    DEFAULT_MAX_ROUNDS,
    DEFAULT_TARGET_SEVERITY,
    MAX_MAX_ROUNDS,
    MIN_MAX_ROUNDS,
    NON_TERMINAL_PHASES,
    SEVERITY_MATCH_SETS,
    VALID_PHASES,
    _safe_int,
    _str_list,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.agents import CrewRunInfo
from nostromo_hq.models.audit_loops import (
    AuditLoopCrewSlot,
    AuditLoopHistoryEntry,
    AuditLoopItem,
    AuditLoopPhase,
    AuditLoopsPayload,
    AuditLoopType,
)

logger = logging.getLogger(__name__)

MAX_LOOP_FILE_BYTES = 256 * 1024  # 256 KiB hard ceiling for persisted loop JSON


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso_epoch(raw: str | None) -> float:
    if not raw or not isinstance(raw, str):
        return 0.0
    text = raw.strip()
    if not text:
        return 0.0
    try:
        normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _is_valid_project_stem(stem: str) -> bool:
    if not stem or stem in {".", ".."} or stem.startswith("."):
        return False
    return not any(bad in stem for bad in ("/", "\\", "\x00"))


def _sanitize_optional_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    return cleaned if cleaned else None


def _derive_bounce_count(
    *,
    phase: str,
    round_num: int,
    history: list[AuditLoopHistoryEntry],
) -> int:
    """Derive how many times the auditor threw findings back to Crews."""
    dispatched_rounds = sum(1 for entry in history if len(entry.ticket_keys) > 0)
    in_fixing_mid_round = (
        phase == "fixing"
        and bool(history)
        and history[-1].matching_count > 0
        and len(history[-1].ticket_keys) == 0
    )
    from_dispatch = dispatched_rounds + (1 if in_fixing_mid_round else 0)
    from_round = max(0, round_num - 1)
    from_history = max(0, len(history) - 1)
    return max(from_dispatch, from_round, from_history)


def _normalize_loop_record(
    project: str,
    loop_type: AuditLoopType,
    raw: Any,
    *,
    is_live_in_process: bool,
) -> AuditLoopItem | None:
    """Validate and normalize a raw loop state dict into an AuditLoopItem."""
    if not isinstance(raw, dict):
        return None

    sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
    if sev not in SEVERITY_MATCH_SETS:
        sev = DEFAULT_TARGET_SEVERITY

    raw_max = raw.get("max_rounds")
    max_rounds = (
        raw_max
        if type(raw_max) is int and MIN_MAX_ROUNDS <= raw_max <= MAX_MAX_ROUNDS
        else DEFAULT_MAX_ROUNDS
    )
    raw_round = raw.get("round")
    round_num = raw_round if type(raw_round) is int and raw_round >= 0 else 0

    raw_phase = str(raw.get("phase") or "idle").strip().lower()
    phase: str = raw_phase if raw_phase in VALID_PHASES else "idle"

    history: list[AuditLoopHistoryEntry] = []
    raw_history = raw.get("history")
    if isinstance(raw_history, list):
        for item in raw_history:
            if not isinstance(item, dict):
                continue
            raw_counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
            counts = {k: _safe_int(raw_counts.get(k), 0) for k in _COUNT_KEYS}
            history.append(
                AuditLoopHistoryEntry(
                    round=_safe_int(item.get("round"), len(history) + 1, minimum=1),
                    counts=counts,
                    matching_count=_safe_int(item.get("matching_count"), 0),
                    ticket_keys=_str_list(item.get("ticket_keys"), strip=True),
                )
            )

    active_ticket_keys = _str_list(raw.get("active_ticket_keys"), strip=True)
    started_at = _sanitize_optional_str(raw.get("started_at"))
    updated_at = _sanitize_optional_str(raw.get("updated_at"))
    finished_at = _sanitize_optional_str(raw.get("finished_at"))
    friction_summary = _sanitize_optional_str(raw.get("friction_summary"))
    last_error = _sanitize_optional_str(raw.get("last_error"))

    raw_running = bool(raw.get("running", False))
    if is_live_in_process and raw_running:
        running = True
    else:
        running = False
        if raw_running or phase in NON_TERMINAL_PHASES:
            phase = "stopped" if phase in (NON_TERMINAL_PHASES | {"idle"}) else phase
            active_ticket_keys = []
            finished_at = finished_at or updated_at or started_at
            if not friction_summary:
                label = "hardening" if loop_type == "security" else "refactor"
                friction_summary = f"Previous {label} loop was interrupted by a server restart."

    # Exclude untouched idle records with empty history.
    if not running and phase == "idle" and not history:
        return None

    bounce_count = _derive_bounce_count(phase=phase, round_num=round_num, history=history)
    typed_phase: AuditLoopPhase = phase  # type: ignore[assignment]
    return AuditLoopItem(
        project=project,
        loop_type=loop_type,
        running=running,
        phase=typed_phase,
        round=round_num,
        max_rounds=max_rounds,
        target_severity=sev,
        history=history,
        active_ticket_keys=active_ticket_keys,
        bounce_count=bounce_count,
        started_at=started_at,
        updated_at=updated_at,
        finished_at=finished_at,
        friction_summary=friction_summary,
        last_error=last_error,
        active_crew_slots=[],
    )


def _snapshot_manager_states(manager: Any | None) -> dict[str, tuple[dict[str, Any], bool]]:
    """Return {project: (state_copy, is_live)} safely from a loop manager if provided."""
    if manager is None:
        return {}
    lock = getattr(manager, "_lock", None)
    states = getattr(manager, "_states", None)
    active_tokens = getattr(manager, "_active_tokens", None)
    if not isinstance(states, dict):
        return {}

    result: dict[str, tuple[dict[str, Any], bool]] = {}
    if lock is not None:
        with lock:
            tokens = set(active_tokens.keys()) if isinstance(active_tokens, dict) else set()
            for proj, st in states.items():
                if isinstance(proj, str) and isinstance(st, dict):
                    is_live = bool(st.get("running") and proj in tokens)
                    result[proj] = (copy.deepcopy(st), is_live)
    else:
        tokens = set(active_tokens.keys()) if isinstance(active_tokens, dict) else set()
        for proj, st in states.items():
            if isinstance(proj, str) and isinstance(st, dict):
                is_live = bool(st.get("running") and proj in tokens)
                result[proj] = (copy.deepcopy(st), is_live)
    return result


def _scan_loop_dir(
    loops_dir: Path,
    loop_type: AuditLoopType,
    *,
    already_loaded: set[str],
) -> list[tuple[str, dict[str, Any]]]:
    """Scan a persisted loop state directory, skipping symlinks, oversize, and corrupt JSON."""
    if not loops_dir.exists():
        return []
    if loops_dir.is_symlink():
        logger.warning("Skipping symlinked %s loops directory: %s", loop_type, loops_dir)
        return []
    if not loops_dir.is_dir():
        return []

    try:
        resolved_dir = loops_dir.resolve()
        entries = sorted(loops_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        logger.warning("Unable to list %s loops directory %s: %s", loop_type, loops_dir, exc)
        return []

    loaded: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        if entry.name.startswith(".") or entry.suffix != ".json":
            continue
        if entry.is_symlink():
            logger.warning("Skipping symlinked %s loop state file: %s", loop_type, entry)
            continue

        project = entry.stem
        if not _is_valid_project_stem(project) or project in already_loaded:
            continue

        try:
            lst = os.lstat(entry)
        except OSError:
            continue
        if not stat.S_ISREG(lst.st_mode):
            continue
        if lst.st_size > MAX_LOOP_FILE_BYTES:
            logger.warning(
                "Skipping oversized %s loop state file %s (%d bytes > %d)",
                loop_type,
                entry,
                lst.st_size,
                MAX_LOOP_FILE_BYTES,
            )
            continue

        try:
            resolved = entry.resolve()
            if resolved.parent != resolved_dir:
                logger.warning("Skipping path-escaping %s loop state file: %s", loop_type, entry)
                continue
            with resolved.open("rb") as fh:
                raw_bytes = fh.read(MAX_LOOP_FILE_BYTES + 1)
        except OSError as exc:
            logger.warning("Failed reading %s loop state file %s: %s", loop_type, entry, exc)
            continue

        if len(raw_bytes) > MAX_LOOP_FILE_BYTES:
            logger.warning("Skipping oversized %s loop state file %s", loop_type, entry)
            continue

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning("Skipping malformed %s loop state JSON %s: %s", loop_type, entry, exc)
            continue

        if not isinstance(parsed, dict):
            logger.warning("Skipping non-object %s loop state JSON %s", loop_type, entry)
            continue

        loaded.append((project, parsed))
    return loaded


def _match_active_crew_slots(
    item: AuditLoopItem,
    running_crews: Sequence[CrewRunInfo],
) -> list[AuditLoopCrewSlot]:
    """Cross-reference running CrewManager runs against a loop's ticket keys."""
    if not running_crews:
        return []

    ticket_keys_upper: set[str] = {k.upper() for k in item.active_ticket_keys if k.strip()}
    for entry in item.history:
        for key in entry.ticket_keys:
            if key.strip():
                ticket_keys_upper.add(key.upper())

    if not ticket_keys_upper:
        return []

    matched: list[AuditLoopCrewSlot] = []
    seen: set[tuple[str, str]] = set()
    for idx, run in enumerate(running_crews):
        if run.status != "running":
            continue
        run_key = str(run.ticket_key or "").strip().upper()
        if not run_key or run_key not in ticket_keys_upper:
            continue
        if run.project and run.project.strip().lower() != item.project.strip().lower():
            continue
        slot_name = (run.crew_id or "").strip() or f"Crew {idx + 1}"
        dedupe = (slot_name.lower(), run_key)
        if dedupe in seen:
            continue
        seen.add(dedupe)
        matched.append(
            AuditLoopCrewSlot(
                crew_id=slot_name,
                ticket_key=run.ticket_key.strip(),
                stage=_sanitize_optional_str(run.current_stage),
                started_at=_sanitize_optional_str(run.started_at),
            )
        )
    return sorted(matched, key=lambda s: (s.crew_id.lower(), s.ticket_key.upper()))


def collect_audit_loops(
    settings: DashboardSettings,
    *,
    security_loop_manager: Any | None = None,
    refactor_loop_manager: Any | None = None,
    crew_runs: Sequence[CrewRunInfo] | None = None,
) -> AuditLoopsPayload:
    """Collect active and recent Security & Refactor loops across all workspace projects."""
    running_crews = [r for r in (crew_runs or ()) if getattr(r, "status", None) == "running"]
    items: list[AuditLoopItem] = []

    sources: tuple[tuple[AuditLoopType, Any | None, Path], ...] = (
        ("security", security_loop_manager, settings.security_loops_dir),
        ("refactor", refactor_loop_manager, settings.refactor_loops_dir),
    )

    for loop_type, manager, loops_dir in sources:
        mem_states = _snapshot_manager_states(manager)
        seen_projects: set[str] = set()

        for proj, (raw_state, is_live) in mem_states.items():
            seen_projects.add(proj)
            normalized = _normalize_loop_record(
                proj, loop_type, raw_state, is_live_in_process=is_live
            )
            if normalized is not None:
                normalized.active_crew_slots = _match_active_crew_slots(normalized, running_crews)
                items.append(normalized)

        for proj, raw_state in _scan_loop_dir(loops_dir, loop_type, already_loaded=seen_projects):
            normalized = _normalize_loop_record(
                proj, loop_type, raw_state, is_live_in_process=False
            )
            if normalized is not None:
                normalized.active_crew_slots = _match_active_crew_slots(normalized, running_crews)
                items.append(normalized)

    items.sort(
        key=lambda item: (
            0 if item.running else 1,
            -_parse_iso_epoch(item.updated_at or item.finished_at or item.started_at),
            item.project.lower(),
            item.loop_type,
        )
    )

    active_count = sum(1 for item in items if item.running)
    return AuditLoopsPayload(
        loops=items,
        active_count=active_count,
        total_count=len(items),
        generated_at=_utc_now_iso(),
    )
