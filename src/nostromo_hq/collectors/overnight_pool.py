"""Collector and persistence manager for the Autopilot Overnight Pool."""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import OvernightPoolState, OvernightPoolUpdate

logger = logging.getLogger(__name__)

DEFAULT_OVERNIGHT_START = "01:00"
DEFAULT_OVERNIGHT_END = "10:00"
DEFAULT_ACTIVITY_DEFER_MINUTES = 15
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_CONFIG_LOCK = threading.Lock()
_DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"


class OvernightPoolError(ValueError):
    """Raised when an invalid overnight pool configuration update is submitted."""


def _config_path(settings: DashboardSettings) -> Path:
    return settings.crew_state_dir.parent / "overnight-pool.json"


def _parse_hhmm(raw: str, *, strict: bool = False, fallback: str = DEFAULT_OVERNIGHT_START) -> str:
    cleaned = str(raw or "").strip()
    if _HHMM_RE.fullmatch(cleaned):
        return cleaned
    if strict:
        raise OvernightPoolError(f"Invalid 24-hour time {raw!r}; expected HH:MM (00:00–23:59).")
    return fallback


def _hhmm_to_minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":", 1)
    return int(hours) * 60 + int(minutes)


def _parse_iso_dt(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.astimezone()
    except ValueError:
        return None


def is_time_in_overnight_window(now_local: datetime, start_time: str, end_time: str) -> bool:
    """Return True if now_local falls inside [start_time, end_time) (supports midnight wrap)."""
    start_min = _hhmm_to_minutes(_parse_hhmm(start_time, fallback=DEFAULT_OVERNIGHT_START))
    end_min = _hhmm_to_minutes(_parse_hhmm(end_time, fallback=DEFAULT_OVERNIGHT_END))
    now_min = now_local.hour * 60 + now_local.minute
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= now_min < end_min
    return now_min >= start_min or now_min < end_min


def detect_latest_superboss_activity(
    cfg: dict[str, Any],
    *,
    brain_dir: Path | None = None,
    tz: Any = None,
) -> datetime | None:
    """Return the latest interactive Superboss/HQ activity timestamp (never triggered by crews)."""
    latest: datetime | None = _parse_iso_dt(cfg.get("last_activity_at"))
    resolved_brain = _DEFAULT_BRAIN_DIR if brain_dir is None else brain_dir
    if resolved_brain.is_dir():
        try:
            for transcript in resolved_brain.glob("*/.system_generated/logs/transcript.jsonl"):
                try:
                    mtime = transcript.stat().st_mtime
                except OSError:
                    continue
                dt = (
                    datetime.fromtimestamp(mtime, tz=tz)
                    if tz is not None
                    else datetime.fromtimestamp(mtime).astimezone()
                )
                if latest is None or dt > latest:
                    latest = dt
        except OSError as exc:
            logger.debug("Unable to scan brain transcripts at %s: %s", resolved_brain, exc)
    return latest


def _read_raw_config(path: Path) -> dict[str, Any]:
    enabled = True
    start_time = DEFAULT_OVERNIGHT_START
    end_time = DEFAULT_OVERNIGHT_END
    force_active = False
    defer_on_activity = True
    queue_low_to_overnight_pool = False
    activity_defer_minutes = DEFAULT_ACTIVITY_DEFER_MINUTES
    last_activity_at: str | None = None
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("enabled"), bool):
                    enabled = raw["enabled"]
                if isinstance(raw.get("force_active"), bool):
                    force_active = raw["force_active"]
                if isinstance(raw.get("defer_on_activity"), bool):
                    defer_on_activity = raw["defer_on_activity"]
                queue_low_to_overnight_pool = raw.get("queue_low_to_overnight_pool") is True
                mins = raw.get("activity_defer_minutes")
                if isinstance(mins, int) and not isinstance(mins, bool) and 1 <= mins <= 120:
                    activity_defer_minutes = mins
                if isinstance(raw.get("last_activity_at"), str) and raw["last_activity_at"].strip():
                    last_activity_at = raw["last_activity_at"].strip()
                start_time = _parse_hhmm(
                    str(raw.get("start_time") or ""), fallback=DEFAULT_OVERNIGHT_START
                )
                end_time = _parse_hhmm(
                    str(raw.get("end_time") or ""), fallback=DEFAULT_OVERNIGHT_END
                )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Failed to read overnight pool config %s: %s", path, exc)
    return {
        "enabled": enabled,
        "start_time": start_time,
        "end_time": end_time,
        "force_active": force_active,
        "defer_on_activity": defer_on_activity,
        "queue_low_to_overnight_pool": queue_low_to_overnight_pool,
        "activity_defer_minutes": activity_defer_minutes,
        "last_activity_at": last_activity_at,
    }


def _write_raw_config(path: Path, cfg: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _build_state(
    cfg: dict[str, Any],
    *,
    path: Path,
    queued_count: int = 0,
    now_local: datetime | None = None,
    brain_dir: Path | None = None,
) -> OvernightPoolState:
    now = now_local or datetime.now().astimezone()
    enabled = bool(cfg["enabled"])
    start_time = str(cfg["start_time"])
    end_time = str(cfg["end_time"])
    force_active = bool(cfg["force_active"])
    defer_on_activity = bool(cfg.get("defer_on_activity", True))
    defer_minutes = int(cfg.get("activity_defer_minutes") or DEFAULT_ACTIVITY_DEFER_MINUTES)
    in_window = is_time_in_overnight_window(now, start_time, end_time)

    last_activity_dt = detect_latest_superboss_activity(cfg, brain_dir=brain_dir, tz=now.tzinfo)
    deferred_by_activity = False
    deferred_until_dt: datetime | None = None

    if defer_on_activity and last_activity_dt is not None:
        candidate_until = last_activity_dt + timedelta(minutes=defer_minutes)
        if now < candidate_until:
            deferred_until_dt = candidate_until
            if not force_active and enabled and in_window:
                deferred_by_activity = True

    active_now = bool(force_active or (enabled and in_window and not deferred_by_activity))

    if force_active:
        status_label = "Active (Manual)"
    elif deferred_by_activity and deferred_until_dt is not None:
        status_label = f"Deferred → {deferred_until_dt.astimezone(now.tzinfo).strftime('%H:%M')}"
    elif enabled and in_window:
        status_label = "Active (Window)"
    elif enabled:
        status_label = f"Armed ({start_time}–{end_time})"
    else:
        status_label = "Stopped"

    return OvernightPoolState(
        enabled=enabled,
        start_time=start_time,
        end_time=end_time,
        force_active=force_active,
        defer_on_activity=defer_on_activity,
        queue_low_to_overnight_pool=cfg["queue_low_to_overnight_pool"],
        activity_defer_minutes=defer_minutes,
        in_window=in_window,
        active_now=active_now,
        deferred_by_activity=deferred_by_activity,
        last_activity_at=last_activity_dt.isoformat(timespec="seconds")
        if last_activity_dt
        else None,
        deferred_until=deferred_until_dt.isoformat(timespec="seconds")
        if deferred_until_dt
        else None,
        queued_count=max(0, int(queued_count)),
        status_label=status_label,
        config_path=str(path),
    )


def overnight_low_queue_enabled(settings: DashboardSettings) -> bool:
    """Read the LOW queue policy without scanning for recent user activity."""
    return _read_raw_config(_config_path(settings))["queue_low_to_overnight_pool"]


def load_overnight_pool_state(
    settings: DashboardSettings,
    *,
    queued_count: int = 0,
    now_local: datetime | None = None,
    brain_dir: Path | None = None,
) -> OvernightPoolState:
    """Load persisted Overnight Pool settings and evaluate current window + activity deferral."""
    path = _config_path(settings)
    cfg = _read_raw_config(path)
    return _build_state(
        cfg,
        path=path,
        queued_count=queued_count,
        now_local=now_local,
        brain_dir=brain_dir,
    )


def record_overnight_user_activity(
    settings: DashboardSettings,
    *,
    queued_count: int = 0,
    now_local: datetime | None = None,
    brain_dir: Path | None = None,
) -> OvernightPoolState:
    """Record interactive Superboss/HQ user activity to slide the overnight start deferral."""
    path = _config_path(settings)
    now = now_local or datetime.now().astimezone()
    with _CONFIG_LOCK:
        cfg = _read_raw_config(path)
        cfg["last_activity_at"] = now.isoformat(timespec="seconds")
        _write_raw_config(path, cfg)
    return _build_state(
        cfg,
        path=path,
        queued_count=queued_count,
        now_local=now,
        brain_dir=brain_dir,
    )


def update_overnight_pool_state(
    settings: DashboardSettings,
    payload: OvernightPoolUpdate,
    *,
    queued_count: int = 0,
    now_local: datetime | None = None,
    brain_dir: Path | None = None,
) -> OvernightPoolState:
    """Update, validate, and persist Overnight Pool settings atomically."""
    path = _config_path(settings)
    now = now_local or datetime.now().astimezone()
    with _CONFIG_LOCK:
        cfg = _read_raw_config(path)

        if payload.start_time is not None:
            cfg["start_time"] = _parse_hhmm(payload.start_time, strict=True)
        if payload.end_time is not None:
            cfg["end_time"] = _parse_hhmm(payload.end_time, strict=True)
        if payload.enabled is not None:
            cfg["enabled"] = bool(payload.enabled)
        if payload.force_active is not None:
            cfg["force_active"] = bool(payload.force_active)
        if payload.defer_on_activity is not None:
            cfg["defer_on_activity"] = bool(payload.defer_on_activity)
        if payload.queue_low_to_overnight_pool is not None:
            cfg["queue_low_to_overnight_pool"] = payload.queue_low_to_overnight_pool
        if payload.activity_defer_minutes is not None:
            cfg["activity_defer_minutes"] = int(payload.activity_defer_minutes)

        if payload.action == "start":
            cfg["force_active"] = True
        elif payload.action == "stop":
            cfg["force_active"] = False
            if is_time_in_overnight_window(now, str(cfg["start_time"]), str(cfg["end_time"])):
                cfg["enabled"] = False

        _write_raw_config(path, cfg)
    logger.info(
        "Updated overnight pool config: enabled=%s force_active=%s defer=%s(%dm) window=%s-%s",
        cfg["enabled"],
        cfg["force_active"],
        cfg["defer_on_activity"],
        cfg["activity_defer_minutes"],
        cfg["start_time"],
        cfg["end_time"],
    )
    return _build_state(
        cfg,
        path=path,
        queued_count=queued_count,
        now_local=now,
        brain_dir=brain_dir,
    )
