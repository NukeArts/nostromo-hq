"""Shared state helpers and symlink-safe disk scanner for audit loop persistence and resume."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_MAX_STATE_BYTES = 256 * 1024
_RESUMABLE_PHASES: frozenset[str] = frozenset({"auditing", "fixing", "waiting_crews"})

DEFAULT_TARGET_SEVERITY = "medium"
DEFAULT_MAX_ROUNDS = 3
MIN_MAX_ROUNDS = 1
MAX_MAX_ROUNDS = 5
DEFAULT_POLL_INTERVAL_SEC = 6.0

SEVERITY_MATCH_SETS: dict[str, frozenset[str]] = {
    "high": frozenset({"critical", "high"}),
    "medium": frozenset({"critical", "high", "medium"}),
    "low": frozenset({"critical", "high", "medium", "low"}),
}
NON_TERMINAL_PHASES = frozenset({"auditing", "fixing", "waiting_crews"})
VALID_PHASES = NON_TERMINAL_PHASES | frozenset(
    {"idle", "clean", "stopped", "stalled", "max_rounds_reached", "failed"}
)
ACTIVE_TICKET_STATUSES = frozenset({"open", "in_progress", "in_review"})
_COUNT_KEYS = ("critical", "high", "medium", "low", "info", "total")
_POS_ID_RE = re.compile(r"^[CHMLI]\d{2}-([0-9a-f]{8})$")


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _default_state(
    project: str,
    target_severity: str = DEFAULT_TARGET_SEVERITY,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    stop_on_no_progress: bool = True,
    cross_check: bool = False,
) -> dict[str, Any]:
    return {
        "project": project,
        "running": False,
        "round": 0,
        "phase": "idle",
        "target_severity": target_severity,
        "max_rounds": max_rounds,
        "stop_on_no_progress": stop_on_no_progress,
        "cross_check": cross_check,
        "history": [],
        "active_ticket_keys": [],
        "stop_requested": False,
        "friction_summary": None,
        "started_at": None,
        "updated_at": None,
        "finished_at": None,
        "last_error": None,
    }


def _is_stalled(prev_ids: list[str], curr_ids: list[str]) -> bool:
    if not prev_ids or not curr_ids:
        return False
    if set(prev_ids) == set(curr_ids):
        return True
    if len(prev_ids) != len(curr_ids):
        return False
    sig = lambda fid: f"{fid[0]}-{m.group(1)}" if (m := _POS_ID_RE.match(fid)) else fid  # noqa: E731
    return sorted(sig(x) for x in prev_ids) == sorted(sig(x) for x in curr_ids)


def _extract_ticket_keys(result: Any) -> list[str]:
    raw: list[str] = []
    if isinstance(result, dict):
        raw.extend(str(k).strip() for k in (result.get("ticket_keys") or []) if str(k).strip())
        for item in result.get("items") or []:
            if isinstance(item, dict) and item.get("ticket_key"):
                raw.append(str(item["ticket_key"]).strip())
    elif isinstance(result, list):
        raw.extend(str(k).strip() for k in result if str(k).strip())
    return list({k.upper(): k for k in raw}.values())


def _str_list(val: Any, *, strip: bool = False) -> list[str]:
    if not isinstance(val, list):
        return []
    return (
        [x.strip() for x in val if isinstance(x, str) and x.strip()]
        if strip
        else [x for x in val if isinstance(x, str)]
    )


def _safe_int(val: Any, default: int = 0, *, minimum: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        num = val if isinstance(val, int) else int(val.strip()) if isinstance(val, str) else None
    except ValueError:
        return default
    return num if num is not None and num >= minimum else default


def _format_loop_summary(state: dict[str, Any]) -> str:
    rnd = _safe_int(state.get("round"), 1, minimum=1)
    max_r = _safe_int(state.get("max_rounds"), DEFAULT_MAX_ROUNDS, minimum=1)
    phase = str(state.get("phase") or "auditing")
    if phase == "auditing":
        return f"Cycle {rnd}/{max_r} · {'Re-auditing' if rnd > 1 else 'Auditing'}"
    if phase == "fixing":
        return f"Cycle {rnd}/{max_r} · Dispatching fixes"
    if phase == "waiting_crews":
        n = len(state.get("active_ticket_keys") or [])
        suffix = f" ({n} {'ticket' if n == 1 else 'tickets'})" if n > 0 else ""
        return f"Cycle {rnd}/{max_r} · Fixing{suffix}"
    return f"Cycle {rnd}/{max_r}"


def _sanitize_loaded_state(
    project: str,
    raw: Any,
    *,
    loop_label: str = "hardening loop",
) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, dict):
        return _default_state(project), False
    base = _default_state(project)
    sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
    if sev in SEVERITY_MATCH_SETS:
        base["target_severity"] = sev
    rmax, rnum = raw.get("max_rounds"), raw.get("round")
    if type(rmax) is int and MIN_MAX_ROUNDS <= rmax <= MAX_MAX_ROUNDS:
        base["max_rounds"] = rmax
    if type(rnum) is int and rnum >= 0:
        base["round"] = rnum
    base["stop_on_no_progress"] = bool(raw.get("stop_on_no_progress", True))
    base["cross_check"] = raw.get("cross_check") is True
    rphase = str(raw.get("phase") or "idle").strip().lower()
    if rphase in VALID_PHASES:
        base["phase"] = rphase

    if isinstance(raw.get("history"), list):
        hist: list[dict[str, Any]] = []
        for item in raw["history"]:
            if not isinstance(item, dict):
                continue
            cnts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
            hist.append(
                {
                    "round": _safe_int(item.get("round"), len(hist) + 1, minimum=1),
                    "counts": {k: _safe_int(cnts.get(k), 0) for k in _COUNT_KEYS},
                    "matching_count": _safe_int(item.get("matching_count"), 0),
                    "finding_ids": _str_list(item.get("finding_ids")),
                    "ticket_keys": _str_list(item.get("ticket_keys")),
                }
            )
        base["history"] = hist

    base["active_ticket_keys"] = _str_list(raw.get("active_ticket_keys"), strip=True)
    for key in ("started_at", "updated_at", "finished_at", "friction_summary", "last_error"):
        val = raw.get(key)
        base[key] = val if isinstance(val, str) and val.strip() else None
    base["stop_requested"] = bool(raw.get("stop_requested", False))

    if bool(raw.get("running", False)) or base["phase"] in NON_TERMINAL_PHASES:
        now = _utc_iso()
        phase = "stopped" if base["phase"] in (NON_TERMINAL_PHASES | {"idle"}) else base["phase"]
        msg = (
            base["friction_summary"]
            or f"Previous {loop_label} was interrupted by a server restart."
        )
        base.update(
            running=False,
            phase=phase,
            stop_requested=False,
            active_ticket_keys=[],
            finished_at=base["finished_at"] or base["updated_at"] or now,
            updated_at=now,
            friction_summary=msg,
        )
        return base, True
    return base, False


def build_resumed_loop_state(proj: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Construct a validated running loop state from a persisted restart-resume record."""
    sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
    if sev not in SEVERITY_MATCH_SETS:
        sev = DEFAULT_TARGET_SEVERITY
    max_rounds = min(
        MAX_MAX_ROUNDS,
        _safe_int(raw.get("max_rounds"), DEFAULT_MAX_ROUNDS, minimum=1),
    )
    round_num = min(max_rounds, _safe_int(raw.get("round"), 1, minimum=1))
    phase = str(raw.get("phase") or "auditing").strip().lower()
    state = _default_state(
        proj,
        sev,
        max_rounds,
        bool(raw.get("stop_on_no_progress", True)),
        raw.get("cross_check") is True,
    )
    raw_history = raw.get("history")
    if isinstance(raw_history, list):
        state["history"] = [
            {
                "round": _safe_int(item.get("round"), idx + 1, minimum=1),
                "counts": dict(item.get("counts") or {}),
                "matching_count": _safe_int(item.get("matching_count"), 0),
                "finding_ids": _str_list(item.get("finding_ids")),
                "ticket_keys": _str_list(item.get("ticket_keys")),
            }
            for idx, item in enumerate(raw_history)
            if isinstance(item, dict)
        ]
    active_tickets = _str_list(raw.get("active_ticket_keys"), strip=True)
    now = _utc_iso()
    state.update(
        running=True,
        round=round_num,
        phase=phase,
        active_ticket_keys=active_tickets,
        started_at=raw.get("started_at") or now,
        updated_at=now,
        finished_at=None,
        stop_requested=False,
        resume_on_restart=False,
    )
    return state


def scan_resumable_loop_states(loops_dir: Path) -> list[tuple[str, dict[str, Any]]]:
    """Return validated (project, raw_state) pairs marked running + resume_on_restart."""
    if not loops_dir.exists() or loops_dir.is_symlink() or not loops_dir.is_dir():
        return []
    try:
        resolved_dir = loops_dir.resolve()
        entries = sorted(loops_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        logger.warning("Unable to scan loops directory %s for resume: %s", loops_dir, exc)
        return []

    resumable: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        if entry.name.startswith(".") or entry.suffix != ".json":
            continue
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            resolved = entry.resolve()
            if resolved.parent != resolved_dir:
                continue
            if resolved.stat().st_size > _MAX_STATE_BYTES:
                continue
            raw = json.loads(resolved.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Skipping unreadable loop state %s during resume: %s", entry.name, exc)
            continue

        if not isinstance(raw, dict):
            continue
        if not raw.get("running") or not raw.get("resume_on_restart"):
            continue
        if raw.get("stop_requested"):
            continue
        phase = str(raw.get("phase") or "").strip().lower()
        if phase not in _RESUMABLE_PHASES:
            continue
        project = str(raw.get("project") or entry.stem).strip()
        if not project:
            continue
        resumable.append((project, raw))
    return resumable
