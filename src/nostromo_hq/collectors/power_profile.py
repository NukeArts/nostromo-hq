"""Persistent mini-PC power & thermal throttle profile (Quiet | Balanced | Full)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any

from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import PowerProfileName, PowerProfileState

logger = logging.getLogger(__name__)

DEFAULT_THERMAL_GUARD_C = 85.0

POWER_PROFILES: dict[PowerProfileName, dict[str, Any]] = {
    "quiet": {
        "max_crews": 1,
        "cpu_quota": "200%",
        "nice": 10,
        "description": "Quiet fan (1 crew max · 2 cores · nice +10)",
    },
    "balanced": {
        "max_crews": 3,
        "cpu_quota": "400%",
        "nice": 5,
        "description": "Balanced (3 crews · 4 cores · thermal guard 85°C)",
    },
    "full": {
        "max_crews": 6,
        "cpu_quota": None,
        "nice": 0,
        "description": "Full speed (6 crews · full cgroup CPU · 92°C brake)",
    },
}


def _build_state(profile: PowerProfileName, thermal_guard_c: float) -> PowerProfileState:
    cfg = POWER_PROFILES[profile]
    return PowerProfileState(
        profile=profile,
        max_crews=int(cfg["max_crews"]),
        cpu_quota=cfg["cpu_quota"],
        nice=int(cfg["nice"]),
        thermal_guard_c=round(thermal_guard_c, 1),
        description=str(cfg["description"]),
    )


def load_power_profile(settings: DashboardSettings) -> PowerProfileState:
    """Read persisted power-profile.json cleanly, defaulting to balanced."""
    path: Path = settings.power_profile_file.expanduser()
    profile: PowerProfileName = "balanced"
    thermal_guard_c = DEFAULT_THERMAL_GUARD_C
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cand = str(raw.get("profile") or "").strip().lower()
                if cand in POWER_PROFILES:
                    profile = cand  # type: ignore[assignment]
                tg = raw.get("thermal_guard_c")
                if isinstance(tg, (int, float)) and 50.0 <= float(tg) <= 95.0:
                    thermal_guard_c = float(tg)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Failed to parse power profile %s: %s", path, exc)
    return _build_state(profile, thermal_guard_c)


def save_power_profile(
    settings: DashboardSettings,
    profile: PowerProfileName,
    *,
    thermal_guard_c: float | None = None,
) -> PowerProfileState:
    """Atomically persist the selected mini-PC power/fan profile."""
    current = load_power_profile(settings)
    guard = (
        round(float(thermal_guard_c), 1) if thermal_guard_c is not None else current.thermal_guard_c
    )
    next_state = _build_state(profile, guard)
    path = settings.power_profile_file.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    try:
        tmp.write_text(
            json.dumps(
                {
                    "profile": next_state.profile,
                    "thermal_guard_c": next_state.thermal_guard_c,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()
    return next_state
