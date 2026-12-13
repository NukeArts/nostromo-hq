"""Collector and persistence manager for the Autopilot Overnight Pool."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import OvernightPoolState, OvernightPoolUpdate

logger = logging.getLogger(__name__)

DEFAULT_OVERNIGHT_START = "22:00"
DEFAULT_OVERNIGHT_END = "07:00"
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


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


def _read_raw_config(path: Path) -> dict[str, Any]:
    enabled = True
    start_time = DEFAULT_OVERNIGHT_START
    end_time = DEFAULT_OVERNIGHT_END
    force_active = False
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("enabled"), bool):
                    enabled = raw["enabled"]
                if isinstance(raw.get("force_active"), bool):
                    force_active = raw["force_active"]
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
    }


def _build_state(
    cfg: dict[str, Any],
    *,
    path: Path,
    queued_count: int = 0,
    now_local: datetime | None = None,
) -> OvernightPoolState:
    now = now_local or datetime.now().astimezone()
    enabled = bool(cfg["enabled"])
    start_time = str(cfg["start_time"])
    end_time = str(cfg["end_time"])
    force_active = bool(cfg["force_active"])
    in_window = is_time_in_overnight_window(now, start_time, end_time)
    active_now = bool(force_active or (enabled and in_window))

    if force_active:
        status_label = "Active (Manual)"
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
        in_window=in_window,
        active_now=active_now,
        queued_count=max(0, int(queued_count)),
        status_label=status_label,
        config_path=str(path),
    )


def load_overnight_pool_state(
    settings: DashboardSettings,
    *,
    queued_count: int = 0,
    now_local: datetime | None = None,
) -> OvernightPoolState:
    """Load persisted Overnight Pool settings and evaluate current window status."""
    path = _config_path(settings)
    cfg = _read_raw_config(path)
    return _build_state(cfg, path=path, queued_count=queued_count, now_local=now_local)


def update_overnight_pool_state(
    settings: DashboardSettings,
    payload: OvernightPoolUpdate,
    *,
    queued_count: int = 0,
    now_local: datetime | None = None,
) -> OvernightPoolState:
    """Update, validate, and persist Overnight Pool settings atomically."""
    path = _config_path(settings)
    cfg = _read_raw_config(path)
    now = now_local or datetime.now().astimezone()

    if payload.start_time is not None:
        cfg["start_time"] = _parse_hhmm(payload.start_time, strict=True)
    if payload.end_time is not None:
        cfg["end_time"] = _parse_hhmm(payload.end_time, strict=True)
    if payload.enabled is not None:
        cfg["enabled"] = bool(payload.enabled)
    if payload.force_active is not None:
        cfg["force_active"] = bool(payload.force_active)

    if payload.action == "start":
        cfg["force_active"] = True
    elif payload.action == "stop":
        cfg["force_active"] = False
        # If currently inside the scheduled window, disarm schedule so Stop genuinely stops now.
        if is_time_in_overnight_window(now, str(cfg["start_time"]), str(cfg["end_time"])):
            cfg["enabled"] = False

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    logger.info(
        "Updated overnight pool config: enabled=%s force_active=%s window=%s-%s",
        cfg["enabled"],
        cfg["force_active"],
        cfg["start_time"],
        cfg["end_time"],
    )
    return _build_state(cfg, path=path, queued_count=queued_count, now_local=now)
