"""Shared symlink-safe disk scanner for restart-resumable audit loop states."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_MAX_STATE_BYTES = 256 * 1024
_RESUMABLE_PHASES: frozenset[str] = frozenset({"auditing", "fixing", "waiting_crews"})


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
