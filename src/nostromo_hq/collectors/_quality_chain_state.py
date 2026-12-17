"""State helpers, symlink-safe bounded JSON I/O, and model normalization for Quality Chains."""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors._errors import CollectorError
from nostromo_hq.collectors._git_trust import (
    has_git_entry,
    is_trusted_git_workspace,
    run_hardened_git,
    validate_git_dir,
)
from nostromo_hq.collectors._loop_resume import (
    DEFAULT_MAX_ROUNDS,
    DEFAULT_TARGET_SEVERITY,
    MAX_MAX_ROUNDS,
    MIN_MAX_ROUNDS,
    SEVERITY_MATCH_SETS,
    _safe_int,
    _utc_iso,
)
from nostromo_hq.collectors.workspaces_meta import ProjectOverviewError
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.quality_chain import (
    QualityChainItem,
    QualityChainStageInfo,
    QualityChainStages,
    QualityChainStageStatus,
    QualityChainStateStage,
    QualityChainTrigger,
)

logger = logging.getLogger(__name__)

MAX_CHAIN_STATE_BYTES = 256 * 1024
DEFAULT_CHAIN_POLL_INTERVAL_SEC = 1.5
STAGE_ORDER: tuple[str, ...] = ("refactor", "security", "cve")
ACTIVE_STAGES: frozenset[str] = frozenset(STAGE_ORDER)
VALID_CHAIN_STAGES: frozenset[str] = ACTIVE_STAGES | frozenset(
    {"idle", "clean", "failed", "stopped", "skipped_clean"}
)
VALID_STAGE_STATUSES: frozenset[str] = frozenset(
    {"pending", "running", "done", "failed", "skipped"}
)
VALID_TRIGGERS: frozenset[str] = frozenset({"manual", "overnight", "post_ship"})
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


class QualityChainError(CollectorError):
    """Structured error raised by QualityChainManager for FastAPI routes."""


def is_valid_project_name(name: str) -> bool:
    cleaned = str(name or "").strip()
    if not cleaned or cleaned in {".", ".."} or cleaned.startswith("."):
        return False
    return not any(bad in cleaned for bad in ("/", "\\", "\x00"))


def discover_workspace_projects(workspace_dir: Path) -> list[tuple[str, Path]]:
    """List valid projects directly inside the configured workspace."""
    ws = workspace_dir
    if ws.is_symlink() or not ws.is_dir():
        return []
    try:
        resolved_ws = ws.resolve()
        entries = sorted(ws.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    found: list[tuple[str, Path]] = []
    for entry in entries:
        if not is_valid_project_name(entry.name) or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            resolved = entry.resolve()
            if resolved.parent == resolved_ws:
                found.append((entry.name, resolved))
        except OSError:
            continue
    return found


def resolve_project_dir(workspace_dir: Path, project_name: str) -> Path:
    cleaned = str(project_name or "").strip()
    if not is_valid_project_name(cleaned):
        raise QualityChainError(400, f"Invalid project name {project_name!r}.")
    if workspace_dir.is_symlink() or not workspace_dir.is_dir():
        raise QualityChainError(404, "Workspace directory is unavailable.")
    resolved_ws = workspace_dir.resolve()
    candidate = workspace_dir / cleaned
    if candidate.is_symlink():
        raise QualityChainError(400, f"Refusing symlinked project directory '{cleaned}'.")
    if not candidate.is_dir():
        raise QualityChainError(404, f"Project '{cleaned}' not found in workspace.")
    resolved = candidate.resolve()
    if resolved.parent != resolved_ws:
        raise QualityChainError(400, f"Invalid project path for '{cleaned}'.")
    return resolved


def read_git_head(
    settings: DashboardSettings,
    project_dir: Path,
    timeout: float = 4.5,
) -> str | None:
    """Return full git HEAD commit SHA for a trusted project_dir, or None if unavailable."""
    if not has_git_entry(project_dir):
        return None
    if not is_trusted_git_workspace(settings, project_dir.name, project_dir=project_dir):
        return None
    effective_timeout = min(max(0.5, float(timeout)), 4.5)
    try:
        validate_git_dir(project_dir)
        proc = run_hardened_git(project_dir, ["rev-parse", "HEAD"], effective_timeout)
    except (ProjectOverviewError, OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sha = (proc.stdout or "").strip()
    return sha if _COMMIT_SHA_RE.fullmatch(sha) else None


def clean_opt_str(val: Any, *, max_len: int = 300) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    return cleaned[:max_len] if cleaned else None


def clean_commit(val: Any) -> str | None:
    cleaned = clean_opt_str(val, max_len=64)
    return cleaned if cleaned and _COMMIT_SHA_RE.fullmatch(cleaned) else None


def head_already_checked(state: dict[str, Any], head: str | None, *, queue_low: bool) -> bool:
    """Check clean HEAD and, if requested, a completed overnight LOW pass."""
    return bool(
        head
        and head == clean_commit(state.get("last_clean_chain_commit"))
        and (not queue_low or head == clean_commit(state.get("last_overnight_low_commit")))
    )


def parse_iso_epoch(raw: str | None) -> float:
    if not raw or not isinstance(raw, str):
        return 0.0
    try:
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        return 0.0


def default_stage_dict() -> dict[str, Any]:
    return {
        "status": "pending",
        "started_at": None,
        "finished_at": None,
        "rounds": 0,
        "bounces": 0,
        "summary": None,
    }


def default_chain_state(project: str) -> dict[str, Any]:
    return {
        "project": project,
        "running": False,
        "stage": "idle",
        "force": False,
        "trigger": "manual",
        "head_commit": None,
        "last_clean_refactor_commit": None,
        "last_clean_security_commit": None,
        "last_clean_chain_commit": None,
        "last_overnight_low_commit": None,
        "queue_low_to_overnight_pool": False,
        "target_severity": DEFAULT_TARGET_SEVERITY,
        "max_rounds": DEFAULT_MAX_ROUNDS,
        "stages": {name: default_stage_dict() for name in STAGE_ORDER},
        "stop_requested": False,
        "started_at": None,
        "updated_at": None,
        "finished_at": None,
        "last_error": None,
        "resume_on_restart": False,
        "cross_check": False,
    }


def sanitize_stages(raw_stages: Any) -> dict[str, dict[str, Any]]:
    stages: dict[str, dict[str, Any]] = {}
    src = raw_stages if isinstance(raw_stages, dict) else {}
    for name in STAGE_ORDER:
        item = src.get(name) if isinstance(src.get(name), dict) else {}
        status = str(item.get("status") or "pending").strip().lower()
        if status not in VALID_STAGE_STATUSES:
            status = "pending"
        stages[name] = {
            "status": status,
            "started_at": clean_opt_str(item.get("started_at"), max_len=64),
            "finished_at": clean_opt_str(item.get("finished_at"), max_len=64),
            "rounds": _safe_int(item.get("rounds"), 0),
            "bounces": _safe_int(item.get("bounces"), 0),
            "summary": clean_opt_str(item.get("summary"), max_len=240),
        }
    return stages


def sanitize_chain_state(
    project: str,
    raw: Any,
    *,
    preserve_running_if_resumable: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Validate persisted chain JSON; recover interrupted running states unless resumable."""
    if not isinstance(raw, dict):
        return default_chain_state(project), False

    base = default_chain_state(project)
    stage = str(raw.get("stage") or "idle").strip().lower()
    if stage in VALID_CHAIN_STAGES:
        base["stage"] = stage
    trigger = str(raw.get("trigger") or "manual").strip().lower()
    if trigger in VALID_TRIGGERS:
        base["trigger"] = trigger
    sev = str(raw.get("target_severity") or DEFAULT_TARGET_SEVERITY).strip().lower()
    if sev in SEVERITY_MATCH_SETS:
        base["target_severity"] = sev
    rmax = raw.get("max_rounds")
    if type(rmax) is int and MIN_MAX_ROUNDS <= rmax <= MAX_MAX_ROUNDS:
        base["max_rounds"] = rmax

    base["force"] = bool(raw.get("force", False))
    base["head_commit"] = clean_commit(raw.get("head_commit"))
    base["last_clean_refactor_commit"] = clean_commit(raw.get("last_clean_refactor_commit"))
    base["last_clean_security_commit"] = clean_commit(raw.get("last_clean_security_commit"))
    base["last_clean_chain_commit"] = clean_commit(raw.get("last_clean_chain_commit"))
    base["last_overnight_low_commit"] = clean_commit(raw.get("last_overnight_low_commit"))
    base["queue_low_to_overnight_pool"] = raw.get("queue_low_to_overnight_pool") is True
    base["stages"] = sanitize_stages(raw.get("stages"))
    base["stop_requested"] = bool(raw.get("stop_requested", False))
    base["resume_on_restart"] = bool(raw.get("resume_on_restart", False))
    base["cross_check"] = raw.get("cross_check") is True
    for key in ("started_at", "updated_at", "finished_at", "last_error"):
        base[key] = clean_opt_str(raw.get(key))

    raw_running = bool(raw.get("running", False))
    if raw_running or base["stage"] in ACTIVE_STAGES:
        if (
            preserve_running_if_resumable
            and raw_running
            and base["resume_on_restart"]
            and not base["stop_requested"]
            and base["stage"] in ACTIVE_STAGES
        ):
            base["running"] = True
            return base, False

        now = _utc_iso()
        base.update(
            running=False,
            stage="stopped",
            stop_requested=False,
            resume_on_restart=False,
            finished_at=base["finished_at"] or base["updated_at"] or now,
            updated_at=now,
            last_error=base["last_error"] or "Previous quality chain was interrupted by restart.",
        )
        return base, True

    return base, False


def derive_loop_metrics(loop_state: dict[str, Any]) -> tuple[int, int]:
    """Return (rounds, bounces) from a Security/Refactor loop status dict."""
    round_num = _safe_int(loop_state.get("round"), 0)
    history = loop_state.get("history")
    hist_list = history if isinstance(history, list) else []
    dispatched = sum(
        1
        for entry in hist_list
        if isinstance(entry, dict)
        and isinstance(entry.get("ticket_keys"), list)
        and len(entry["ticket_keys"]) > 0
    )
    bounces = max(dispatched, max(0, round_num - 1), max(0, len(hist_list) - 1))
    rounds = max(round_num, len(hist_list))
    return rounds, bounces


def read_bounded_json_file(path: Path, resolved_dir: Path) -> dict[str, Any] | None:
    """Symlink-safe, bounded (<= 256 KiB) JSON object reader."""
    if path.is_symlink():
        logger.warning("Refusing symlinked quality chain state file: %s", path)
        return None
    try:
        lst = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(lst.st_mode):
        return None
    if lst.st_size > MAX_CHAIN_STATE_BYTES:
        logger.warning("Skipping oversized quality chain file %s (%d bytes)", path, lst.st_size)
        return None
    try:
        resolved = path.resolve()
        if resolved.parent != resolved_dir:
            logger.warning("Skipping path-escaping quality chain file: %s", path)
            return None
        with resolved.open("rb") as fh:
            raw_bytes = fh.read(MAX_CHAIN_STATE_BYTES + 1)
    except OSError as exc:
        logger.warning("Unable to read quality chain file %s: %s", path, exc)
        return None
    if len(raw_bytes) > MAX_CHAIN_STATE_BYTES:
        return None
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring corrupt quality chain JSON %s: %s", path, exc)
        return None
    return parsed if isinstance(parsed, dict) else None


def persist_chain_state(chains_dir: Path, project: str, state: dict[str, Any]) -> None:
    """Atomically and symlink-safely persist bounded (<= 256 KiB) JSON state."""
    if chains_dir.is_symlink():
        raise QualityChainError(400, "Refusing symlinked quality-chains directory.")
    chains_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = chains_dir.resolve()
    target = chains_dir / f"{project}.json"
    if target.is_symlink():
        raise QualityChainError(400, f"Refusing symlinked quality chain state for '{project}'.")
    if target.resolve().parent != resolved_dir:
        raise QualityChainError(400, "Invalid quality chain state path.")

    payload_bytes = (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(payload_bytes) > MAX_CHAIN_STATE_BYTES:
        raise QualityChainError(500, f"Quality chain state for '{project}' exceeds 256 KiB.")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "wb",
            dir=str(chains_dir),
            prefix=f".{project}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(payload_bytes)
            tmp.flush()
            os.fsync(tmp.fileno())
        if target.is_symlink():
            raise QualityChainError(400, f"Refusing symlinked quality chain state for '{project}'.")
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def chain_state_to_model(state: dict[str, Any], *, head_commit: str | None) -> QualityChainItem:
    """Convert raw chain state dict into a typed QualityChainItem."""
    effective_head = head_commit or clean_commit(state.get("head_commit"))
    last_clean = clean_commit(state.get("last_clean_chain_commit"))
    is_head_clean = bool(effective_head and last_clean and effective_head == last_clean)
    raw_stages = state.get("stages") if isinstance(state.get("stages"), dict) else {}
    stage_models: dict[str, QualityChainStageInfo] = {}
    for name in STAGE_ORDER:
        s_raw = raw_stages.get(name) if isinstance(raw_stages.get(name), dict) else {}
        status_str = str(s_raw.get("status") or "pending").lower()
        status_val: QualityChainStageStatus = (
            status_str if status_str in VALID_STAGE_STATUSES else "pending"  # type: ignore[assignment]
        )
        stage_models[name] = QualityChainStageInfo(
            status=status_val,
            started_at=clean_opt_str(s_raw.get("started_at"), max_len=64),
            finished_at=clean_opt_str(s_raw.get("finished_at"), max_len=64),
            rounds=_safe_int(s_raw.get("rounds"), 0),
            bounces=_safe_int(s_raw.get("bounces"), 0),
            summary=clean_opt_str(s_raw.get("summary"), max_len=240),
        )

    stage_str = str(state.get("stage") or "idle").lower()
    stage_val: QualityChainStateStage = (
        stage_str if stage_str in VALID_CHAIN_STAGES else "idle"  # type: ignore[assignment]
    )
    trig_str = str(state.get("trigger") or "manual").lower()
    trig_val: QualityChainTrigger = (
        trig_str if trig_str in VALID_TRIGGERS else "manual"  # type: ignore[assignment]
    )
    return QualityChainItem(
        project=str(state.get("project") or ""),
        running=bool(state.get("running", False)),
        stage=stage_val,
        force=bool(state.get("force", False)),
        trigger=trig_val,
        head_commit=effective_head,
        last_clean_refactor_commit=clean_commit(state.get("last_clean_refactor_commit")),
        last_clean_security_commit=clean_commit(state.get("last_clean_security_commit")),
        last_clean_chain_commit=last_clean,
        is_head_clean=is_head_clean,
        stages=QualityChainStages(
            refactor=stage_models["refactor"],
            security=stage_models["security"],
            cve=stage_models["cve"],
        ),
        started_at=clean_opt_str(state.get("started_at"), max_len=64),
        updated_at=clean_opt_str(state.get("updated_at"), max_len=64),
        finished_at=clean_opt_str(state.get("finished_at"), max_len=64),
        last_error=clean_opt_str(state.get("last_error")),
        resume_on_restart=bool(state.get("resume_on_restart", False)),
        cross_check=state.get("cross_check") is True,
    )
