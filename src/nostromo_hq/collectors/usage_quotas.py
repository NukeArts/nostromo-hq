"""Live `agy usage` quota parser and transcript token telemetry aggregator (TKT-0219)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.collectors.metrics_history import MetricsHistoryStore
from nostromo_hq.collectors.model_effort_usage import build_model_effort_entries
from nostromo_hq.collectors.power_profile import load_power_profile
from nostromo_hq.collectors.quota_history import (
    QUOTA_SAMPLE_INTERVAL_SEC,
    record_live_quota_snapshot,
)
from nostromo_hq.collectors.timeline_helpers import (
    _crew_sort_key,
    _normalize_crew_id,
    _normalize_ticket_key,
)
from nostromo_hq.collectors.usage_quotas_codex import (
    clear_codex_usage_cache,
    collect_codex_usage_and_quotas,
)
from nostromo_hq.collectors.usage_quotas_transcripts import (
    ParsedUsageTranscript,
    build_crew_pool_tokens,
    clear_transcript_usage_cache,
    discover_safe_transcript_files,
    get_cached_usage_transcript,
    load_ticket_project_map,
    resolve_transcript_roots,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.usage_quotas import (
    CrewPrimaryPool,
    CrewUsageRow,
    ModelPool,
    ModelUsageRow,
    PoolSummary,
    QuotaBucket,
    QuotaSeverity,
    QuotaSnapshot,
    TicketUsageRow,
    UsageQuotasPayload,
    UsageWindow,
)

logger = logging.getLogger(__name__)

WINDOW_SECONDS: dict[UsageWindow, int] = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
}

QUOTA_SUBPROCESS_TIMEOUT_SEC = 10.0
QUOTA_CACHE_TTL_SEC = 60.0
USAGE_PAYLOAD_CACHE_TTL_SEC = 30.0
TOP_TICKETS_LIMIT = 12
IDE_OTHER_LABEL = "IDE / Other"

_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-9;?]*[ -/]*[@-~]|[@-Z\\-_])"
)
_QUOTA_LINE_RE = re.compile(
    r"^(?P<group>.+?)(?:\t+|\s{2,})(?P<window>.+?Limit\s+Remaining)"
    r"(?:\t+|\s+)(?P<pct>\d{1,3})%(?:(?:\t+|\s+)(?P<reset>.+))?$",
    re.IGNORECASE,
)
_QUOTA_FALLBACK_RE = re.compile(
    r"^(?P<group>.+?)\s+(?P<window>(?:Weekly|Five\s+Hour|Daily|Hourly|Monthly)"
    r"\s+Limit\s+Remaining)\s+(?P<pct>\d{1,3})%(?:\s+(?P<reset>.+))?$",
    re.IGNORECASE,
)

_QUOTA_CACHE_LOCK = threading.Lock()
_QUOTA_CACHE: dict[str, tuple[float, QuotaSnapshot]] = {}
_PAYLOAD_CACHE_LOCK = threading.Lock()
_PAYLOAD_CACHE: dict[tuple[Any, ...], tuple[float, UsageQuotasPayload]] = {}
_ROUTE_CACHE_CLEAR_HOOKS: list[Callable[[], None]] = []


def register_usage_quotas_cache_clear_hook(hook: Callable[[], None]) -> None:
    """Register a route-level cache clear callback for ``clear_usage_quotas_caches()``."""
    with _PAYLOAD_CACHE_LOCK:
        if hook not in _ROUTE_CACHE_CLEAR_HOOKS:
            _ROUTE_CACHE_CLEAR_HOOKS.append(hook)


def clear_usage_quotas_caches() -> None:
    """Clear quota TTL, 30s payload TTL, route caches, and transcript parse caches."""
    with _QUOTA_CACHE_LOCK:
        _QUOTA_CACHE.clear()
    with _PAYLOAD_CACHE_LOCK:
        _PAYLOAD_CACHE.clear()
        hooks = list(_ROUTE_CACHE_CLEAR_HOOKS)
    for hook in hooks:
        try:
            hook()
        except Exception:
            logger.debug("Usage-quotas route cache clear hook failed", exc_info=True)
    clear_transcript_usage_cache()
    clear_codex_usage_cache()


def _now_iso(now_dt: datetime | None = None) -> str:
    dt = now_dt if now_dt is not None else datetime.now().astimezone()
    return dt.isoformat(timespec="seconds")


def classify_model_pool(model: str) -> ModelPool:
    """Classify a model name into gemini, claude, openai (OpenAI Codex), or other."""
    lowered = model.strip().lower()
    if "claude" in lowered:
        return "claude"
    if "gemini" in lowered:
        return "gemini"
    if (
        lowered.startswith(("gpt-", "o1-", "o3-", "o4-", "codex"))
        or lowered in {"gpt", "o1", "o3", "o4"}
        or "codex" in lowered
        or "gpt-" in lowered
    ):
        return "openai"
    return "other"


def _quota_severity(remaining_pct: int) -> QuotaSeverity:
    if remaining_pct < 15:
        return "danger"
    if remaining_pct <= 40:
        return "warn"
    return "ok"


def _strip_terminal_controls(raw_text: str) -> list[str]:
    """Strip ANSI escape sequences and spinner carriage-return overwrites."""
    cleaned_lines: list[str] = []
    for raw_line in raw_text.splitlines():
        no_ansi = _ANSI_ESCAPE_RE.sub("", raw_line)
        segments = [seg.strip() for seg in no_ansi.split("\r") if seg.strip()]
        if not segments:
            continue
        cleaned_lines.append(segments[-1])
    return cleaned_lines


def parse_agy_usage_output(raw_output: str) -> list[QuotaBucket]:
    """Parse `agy usage` stdout (TTY space-aligned or piped tab-separated) into buckets."""
    buckets: list[QuotaBucket] = []
    for line in _strip_terminal_controls(raw_output):
        match = _QUOTA_LINE_RE.match(line) or _QUOTA_FALLBACK_RE.match(line)
        if not match:
            continue
        provider_group = " ".join(match.group("group").split())
        window_label = " ".join(match.group("window").split())
        try:
            remaining_raw = int(match.group("pct"))
        except ValueError:
            continue
        remaining_pct = max(0, min(100, remaining_raw))
        used_pct = 100 - remaining_pct
        reset_raw = (match.group("reset") or "").strip()
        resets_at = reset_raw if reset_raw and reset_raw not in {"-", "—", "N/A", "n/a"} else None
        buckets.append(
            QuotaBucket(
                provider_group=provider_group,
                window_label=window_label,
                remaining_pct=remaining_pct,
                used_pct=used_pct,
                resets_at=resets_at,
                severity=_quota_severity(remaining_pct),
            )
        )
    return buckets


def _resolve_agy_binary_optional(settings: DashboardSettings) -> str | None:
    """Resolve `agy` binary path without raising when missing."""
    if settings.agy_bin:
        candidate = Path(settings.agy_bin).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        found = shutil.which(settings.agy_bin)
        if found:
            return found
        return None

    found = shutil.which("agy")
    if found:
        return found

    local_fallback = Path.home() / ".local" / "bin" / "agy"
    if local_fallback.is_file() and os.access(local_fallback, os.X_OK):
        return str(local_fallback)
    return None


def collect_quota_snapshot(
    settings: DashboardSettings,
    *,
    refresh: bool = False,
    now_mono: float | None = None,
    now_dt: datetime | None = None,
) -> QuotaSnapshot:
    """Run `agy usage` with 10s timeout, 60s TTL cache, and graceful unavailable fallback."""
    agy_bin = _resolve_agy_binary_optional(settings)
    if agy_bin is None:
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=None,
            cached=False,
            error="agy CLI binary not found on host.",
            buckets=[],
        )

    mono = time.monotonic() if now_mono is None else now_mono
    cache_key = agy_bin
    if not refresh:
        with _QUOTA_CACHE_LOCK:
            cached_entry = _QUOTA_CACHE.get(cache_key)
            if cached_entry is not None and (mono - cached_entry[0]) < QUOTA_CACHE_TTL_SEC:
                return cached_entry[1].model_copy(update={"cached": True})

    fetched_at = _now_iso(now_dt)
    try:
        proc = subprocess.run(
            [agy_bin, "usage"],
            capture_output=True,
            text=True,
            timeout=QUOTA_SUBPROCESS_TIMEOUT_SEC,
            check=False,
        )
    except FileNotFoundError:
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=None,
            cached=False,
            error="agy CLI binary not found.",
            buckets=[],
        )
    except subprocess.TimeoutExpired:
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=fetched_at,
            cached=False,
            error=f"agy usage timed out after {int(QUOTA_SUBPROCESS_TIMEOUT_SEC)}s.",
            buckets=[],
        )
    except OSError as exc:
        logger.debug("Failed to invoke agy usage: %s", exc)
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=fetched_at,
            cached=False,
            error=f"Unable to run agy usage: {exc}",
            buckets=[],
        )

    combined_output = proc.stdout or ""
    if proc.returncode != 0:
        err_lines = _strip_terminal_controls(proc.stderr or combined_output)
        err_detail = err_lines[-1] if err_lines else f"agy usage exited with code {proc.returncode}"
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=fetched_at,
            cached=False,
            error=err_detail[:240],
            buckets=[],
        )

    buckets = parse_agy_usage_output(combined_output)
    if not buckets:
        return QuotaSnapshot(
            status="unavailable",
            fetched_at=fetched_at,
            cached=False,
            error="No quota buckets returned by agy usage.",
            buckets=[],
        )

    snapshot = QuotaSnapshot(
        status="ok",
        fetched_at=fetched_at,
        cached=False,
        error=None,
        buckets=buckets,
    )
    with _QUOTA_CACHE_LOCK:
        _QUOTA_CACHE[cache_key] = (mono, snapshot)
    return snapshot


def _compute_cache_hit_pct(input_tokens: int, cache_read_tokens: int) -> float:
    denom = input_tokens + cache_read_tokens
    if denom <= 0:
        return 0.0
    return round((cache_read_tokens / denom) * 100.0, 1)


def _compute_share_pct(part: int, whole: int) -> float:
    if whole <= 0 or part <= 0:
        return 0.0
    return round((part / whole) * 100.0, 1)


def _resolve_crew_primary_pool(
    gemini_tokens: int,
    claude_tokens: int,
    openai_tokens: int,
    other_tokens: int,
    turns: int,
) -> CrewPrimaryPool:
    if turns <= 0 and (gemini_tokens + claude_tokens + openai_tokens + other_tokens) <= 0:
        return "idle"
    active_known: list[CrewPrimaryPool] = []
    if gemini_tokens > 0:
        active_known.append("gemini")
    if claude_tokens > 0:
        active_known.append("claude")
    if openai_tokens > 0:
        active_known.append("openai")
    if len(active_known) == 1 and other_tokens <= 0:
        return active_known[0]
    return "mixed"


def _empty_crew_bucket() -> dict[str, Any]:
    return {
        "sessions": 0,
        "tickets": set(),
        "turns": 0,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "gemini_tokens": 0,
        "claude_tokens": 0,
        "openai_tokens": 0,
        "other_tokens": 0,
        "models": set(),
    }


def _hydrate_active_crews(
    settings: DashboardSettings,
    crew_manager: CrewManager | None,
) -> tuple[dict[str, str], dict[str, str | None], set[str]]:
    ticket_projects = load_ticket_project_map(settings)
    active_by_crew: dict[str, str | None] = {}
    observed_crews: set[str] = set()

    mgr = crew_manager or CrewManager(settings, proc_root=settings.procfs_root)
    try:
        crew_payload = mgr.list_runs()
        for run in crew_payload.runs:
            tkt = _normalize_ticket_key(run.ticket_key)
            if tkt and run.project:
                ticket_projects[tkt] = run.project
            if run.crew_id:
                norm_crew = _normalize_crew_id(run.crew_id)
                observed_crews.add(norm_crew)
                if run.status == "running":
                    active_by_crew[norm_crew] = tkt or run.ticket_key
    except Exception as exc:
        logger.debug("Unable to hydrate active crew runs for usage quotas: %s", exc)

    max_crews = max(1, load_power_profile(settings).max_crews)
    for slot_num in range(1, max_crews + 1):
        observed_crews.add(f"Crew {slot_num}")
    return ticket_projects, active_by_crew, observed_crews


@dataclass(slots=True)
class _UsageAccumulators:
    crew_acc: dict[str, dict[str, Any]]
    model_acc: dict[str, dict[str, Any]]
    ticket_acc: dict[str, dict[str, Any]]
    pool_acc: dict[ModelPool, dict[str, int]]
    total_sessions: int = 0
    total_turns: int = 0
    total_input: int = 0
    total_cache: int = 0
    total_output: int = 0


def _refresh_expired_codex_bucket(bucket: QuotaBucket, resolved_now: datetime) -> QuotaBucket:
    """Reset a stale Codex window bucket once its resets_at timestamp has passed."""
    raw_reset = bucket.resets_at
    if not raw_reset:
        return bucket
    try:
        reset_dt = datetime.fromisoformat(raw_reset.replace("Z", "+00:00"))
        if reset_dt.tzinfo is None:
            reset_dt = reset_dt.replace(tzinfo=UTC)
    except ValueError:
        return bucket
    if resolved_now >= reset_dt:
        return bucket.model_copy(
            update={
                "remaining_pct": 100,
                "used_pct": 0,
                "resets_at": None,
                "severity": "ok",
            }
        )
    return bucket


def _merge_codex_quotas(
    quota: QuotaSnapshot,
    codex_rl: Any,
    resolved_now: datetime,
) -> QuotaSnapshot:
    """Append live Codex rate-limit buckets onto the base quota snapshot."""
    if codex_rl is None or not codex_rl.buckets:
        return quota
    refreshed_codex = [_refresh_expired_codex_bucket(b, resolved_now) for b in codex_rl.buckets]
    merged_buckets = [*quota.buckets, *refreshed_codex]
    if quota.status != "ok":
        return QuotaSnapshot(
            status="ok",
            fetched_at=codex_rl.fetched_at or _now_iso(resolved_now),
            cached=False,
            error=None,
            buckets=merged_buckets,
        )
    return quota.model_copy(update={"buckets": merged_buckets})


def _get_or_init_ticket_bucket(
    ticket_acc: dict[str, dict[str, Any]],
    parsed: ParsedUsageTranscript,
    ticket_projects: dict[str, str],
) -> dict[str, Any] | None:
    if not parsed.ticket_key:
        return None
    t_bucket = ticket_acc.get(parsed.ticket_key)
    if t_bucket is None:
        t_bucket = {
            "project": parsed.project or ticket_projects.get(parsed.ticket_key),
            "crew_id": parsed.crew_id,
            "turns": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "models": set(),
        }
        ticket_acc[parsed.ticket_key] = t_bucket
        return t_bucket
    if not t_bucket["project"]:
        t_bucket["project"] = parsed.project or ticket_projects.get(parsed.ticket_key)
    if not t_bucket["crew_id"] and parsed.crew_id:
        t_bucket["crew_id"] = parsed.crew_id
    return t_bucket


def _accumulate_transcript_usage(
    parsed_transcripts: list[ParsedUsageTranscript],
    *,
    window_start_ts: float,
    window_end_ts: float,
    ticket_projects: dict[str, str],
    observed_crews: set[str],
) -> _UsageAccumulators:
    """Aggregate in-window token events across crew, model, ticket, and pool buckets."""
    acc = _UsageAccumulators(
        crew_acc={cid: _empty_crew_bucket() for cid in observed_crews},
        model_acc={},
        ticket_acc={},
        pool_acc={
            "gemini": {"turns": 0, "total_tokens": 0},
            "claude": {"turns": 0, "total_tokens": 0},
            "openai": {"turns": 0, "total_tokens": 0},
            "other": {"turns": 0, "total_tokens": 0},
        },
    )

    for parsed in parsed_transcripts:
        if not parsed.events:
            continue
        if parsed.max_ts is not None and parsed.max_ts < window_start_ts:
            continue
        if parsed.min_ts is not None and parsed.min_ts > window_end_ts:
            continue

        in_window = [ev for ev in parsed.events if window_start_ts <= ev.ts <= window_end_ts]
        if not in_window:
            continue

        crew_key = parsed.crew_id if parsed.crew_id else IDE_OTHER_LABEL
        c_bucket = acc.crew_acc.setdefault(crew_key, _empty_crew_bucket())
        c_bucket["sessions"] += 1
        acc.total_sessions += 1
        if parsed.ticket_key:
            c_bucket["tickets"].add(parsed.ticket_key)
        t_bucket = _get_or_init_ticket_bucket(acc.ticket_acc, parsed, ticket_projects)

        for ev in in_window:
            ev_total = ev.input_tokens + ev.cache_read_tokens + ev.output_tokens
            pool = classify_model_pool(ev.model)
            acc.total_turns += 1
            acc.total_input += ev.input_tokens
            acc.total_cache += ev.cache_read_tokens
            acc.total_output += ev.output_tokens

            acc.pool_acc[pool]["turns"] += 1
            acc.pool_acc[pool]["total_tokens"] += ev_total

            c_bucket["turns"] += 1
            c_bucket["input_tokens"] += ev.input_tokens
            c_bucket["cache_read_tokens"] += ev.cache_read_tokens
            c_bucket["output_tokens"] += ev.output_tokens
            c_bucket[f"{pool}_tokens"] += ev_total
            c_bucket["models"].add(ev.model)

            m_bucket = acc.model_acc.setdefault(
                ev.model,
                {
                    "pool": pool,
                    "turns": 0,
                    "input_tokens": 0,
                    "cache_read_tokens": 0,
                    "output_tokens": 0,
                },
            )
            m_bucket["turns"] += 1
            m_bucket["input_tokens"] += ev.input_tokens
            m_bucket["cache_read_tokens"] += ev.cache_read_tokens
            m_bucket["output_tokens"] += ev.output_tokens

            if t_bucket is not None:
                t_bucket["turns"] += 1
                t_bucket["input_tokens"] += ev.input_tokens
                t_bucket["cache_read_tokens"] += ev.cache_read_tokens
                t_bucket["output_tokens"] += ev.output_tokens
                t_bucket["models"].add(ev.model)

    return acc


def _build_usage_tables(
    acc: _UsageAccumulators,
    active_by_crew: dict[str, str],
) -> tuple[
    list[CrewUsageRow],
    list[ModelUsageRow],
    list[TicketUsageRow],
    list[PoolSummary],
    dict[str, int | float],
]:
    """Convert accumulated counters into sorted Pydantic rows and totals."""
    grand_total = acc.total_input + acc.total_cache + acc.total_output
    crew_ids_sorted = sorted(
        (cid for cid in acc.crew_acc if cid != IDE_OTHER_LABEL),
        key=_crew_sort_key,
    )
    ide_bucket = acc.crew_acc.get(IDE_OTHER_LABEL)
    ide_tokens = (
        ide_bucket["input_tokens"] + ide_bucket["cache_read_tokens"] + ide_bucket["output_tokens"]
        if ide_bucket is not None
        else 0
    )
    if ide_bucket is not None and (ide_bucket["turns"] > 0 or ide_tokens > 0):
        crew_ids_sorted.append(IDE_OTHER_LABEL)

    crews_rows = [
        CrewUsageRow(
            crew_id=cid,
            active=cid in active_by_crew,
            active_ticket_key=active_by_crew.get(cid),
            primary_pool=_resolve_crew_primary_pool(
                acc.crew_acc[cid]["gemini_tokens"],
                acc.crew_acc[cid]["claude_tokens"],
                acc.crew_acc[cid]["openai_tokens"],
                acc.crew_acc[cid]["other_tokens"],
                acc.crew_acc[cid]["turns"],
            ),
            sessions=acc.crew_acc[cid]["sessions"],
            tickets_count=len(acc.crew_acc[cid]["tickets"]),
            turns=acc.crew_acc[cid]["turns"],
            input_tokens=acc.crew_acc[cid]["input_tokens"],
            cache_read_tokens=acc.crew_acc[cid]["cache_read_tokens"],
            output_tokens=acc.crew_acc[cid]["output_tokens"],
            total_tokens=(
                c_total := acc.crew_acc[cid]["input_tokens"]
                + acc.crew_acc[cid]["cache_read_tokens"]
                + acc.crew_acc[cid]["output_tokens"]
            ),
            cache_hit_pct=_compute_cache_hit_pct(
                acc.crew_acc[cid]["input_tokens"],
                acc.crew_acc[cid]["cache_read_tokens"],
            ),
            share_pct=_compute_share_pct(c_total, grand_total),
            models_used=sorted(acc.crew_acc[cid]["models"]),
            pool_tokens=build_crew_pool_tokens(acc.crew_acc[cid]),
        )
        for cid in crew_ids_sorted
    ]

    models_rows = sorted(
        (
            ModelUsageRow(
                model=model_name,
                pool=mb["pool"],
                turns=mb["turns"],
                input_tokens=mb["input_tokens"],
                cache_read_tokens=mb["cache_read_tokens"],
                output_tokens=mb["output_tokens"],
                total_tokens=(
                    m_total := mb["input_tokens"] + mb["cache_read_tokens"] + mb["output_tokens"]
                ),
                share_pct=_compute_share_pct(m_total, grand_total),
            )
            for model_name, mb in acc.model_acc.items()
        ),
        key=lambda row: (-row.total_tokens, -row.turns, row.model),
    )

    ticket_rows = sorted(
        (
            TicketUsageRow(
                ticket_key=tkt_key,
                project=tb["project"],
                crew_id=tb["crew_id"],
                turns=tb["turns"],
                input_tokens=tb["input_tokens"],
                cache_read_tokens=tb["cache_read_tokens"],
                output_tokens=tb["output_tokens"],
                total_tokens=(tb["input_tokens"] + tb["cache_read_tokens"] + tb["output_tokens"]),
                models_used=sorted(tb["models"]),
            )
            for tkt_key, tb in acc.ticket_acc.items()
        ),
        key=lambda row: (-row.total_tokens, -row.turns, row.ticket_key),
    )

    pool_specs: list[tuple[ModelPool, str]] = [
        ("gemini", "Gemini"),
        ("claude", "Claude"),
        ("openai", "OpenAI Codex"),
    ]
    if acc.pool_acc["other"]["turns"] > 0 or acc.pool_acc["other"]["total_tokens"] > 0:
        pool_specs.append(("other", "Other"))
    pools = [
        PoolSummary(
            pool=pool_key,
            label=label,
            turns=acc.pool_acc[pool_key]["turns"],
            total_tokens=acc.pool_acc[pool_key]["total_tokens"],
            share_pct=_compute_share_pct(acc.pool_acc[pool_key]["total_tokens"], grand_total),
        )
        for pool_key, label in pool_specs
    ]

    totals: dict[str, int | float] = {
        "sessions": acc.total_sessions,
        "turns": acc.total_turns,
        "input_tokens": acc.total_input,
        "cache_read_tokens": acc.total_cache,
        "output_tokens": acc.total_output,
        "total_tokens": grand_total,
        "cache_hit_pct": _compute_cache_hit_pct(acc.total_input, acc.total_cache),
    }
    return crews_rows, models_rows, ticket_rows, pools, totals


def sample_usage_quota_history(settings: DashboardSettings, history: MetricsHistoryStore) -> None:
    """Poll the quota sources without aggregating the usage dashboard."""
    now = datetime.now(UTC)
    try:
        agy = collect_quota_snapshot(settings, refresh=True, now_dt=now)
    except Exception:
        logger.warning("Background AGY quota collection failed", exc_info=True)
        agy = QuotaSnapshot(status="error")
    try:
        _, codex = collect_codex_usage_and_quotas(
            settings, now.timestamp() - QUOTA_SAMPLE_INTERVAL_SEC
        )
    except Exception:
        logger.warning("Background Codex quota collection failed", exc_info=True)
        codex = None
    record_live_quota_snapshot(history, agy, codex, datetime.now(UTC))


def collect_usage_quotas(
    settings: DashboardSettings,
    *,
    window: UsageWindow = "24h",
    refresh_quota: bool = False,
    quota_history: MetricsHistoryStore | None = None,
    crew_manager: CrewManager | None = None,
    brain_dirs: Sequence[Path] | None = None,
    now_dt: datetime | None = None,
    now_mono: float | None = None,
) -> UsageQuotasPayload:
    """Collect live account quotas and per-crew/model/ticket token usage for the window."""
    cache_key = (
        window,
        str(settings.transcripts_dir),
        str(settings.ide_brain_dir),
        str(settings.codex_sessions_dir),
        str(settings.crew_timeline_path),
        tuple(str(p) for p in brain_dirs) if brain_dirs is not None else None,
        now_dt.isoformat() if now_dt is not None else None,
    )
    mono = time.monotonic() if now_mono is None else now_mono
    if not refresh_quota:
        with _PAYLOAD_CACHE_LOCK:
            cached_entry = _PAYLOAD_CACHE.get(cache_key)
            if cached_entry is not None and (mono - cached_entry[0]) < USAGE_PAYLOAD_CACHE_TTL_SEC:
                return cached_entry[1]
            _PAYLOAD_CACHE.pop(cache_key, None)

    resolved_now = now_dt if now_dt is not None else datetime.now().astimezone()
    window_end_ts = resolved_now.astimezone(UTC).timestamp()
    window_start_ts = window_end_ts - float(WINDOW_SECONDS[window])

    base_quota = collect_quota_snapshot(
        settings,
        refresh=refresh_quota,
        now_mono=now_mono,
        now_dt=resolved_now,
    )
    codex_transcripts, codex_rl = collect_codex_usage_and_quotas(settings, window_start_ts)
    quota = _merge_codex_quotas(base_quota, codex_rl, resolved_now)

    ticket_projects, active_by_crew, observed_crews = _hydrate_active_crews(
        settings,
        crew_manager,
    )
    roots = resolve_transcript_roots(settings, brain_dirs=brain_dirs)
    parsed_transcripts: list[ParsedUsageTranscript] = []
    for file_path in discover_safe_transcript_files(roots, window_start_ts):
        parsed_item = get_cached_usage_transcript(file_path)
        if parsed_item is not None and parsed_item.events:
            parsed_transcripts.append(parsed_item)
    parsed_transcripts.extend(codex_transcripts)

    acc = _accumulate_transcript_usage(
        parsed_transcripts,
        window_start_ts=window_start_ts,
        window_end_ts=window_end_ts,
        ticket_projects=ticket_projects,
        observed_crews=observed_crews,
    )
    crews_rows, models_rows, ticket_rows, pools, totals = _build_usage_tables(acc, active_by_crew)
    model_effort_rows = build_model_effort_entries(
        parsed_transcripts,
        window_start_ts=window_start_ts,
        window_end_ts=window_end_ts,
        grand_total_tokens=int(totals.get("total_tokens", 0)),
        classify_pool=classify_model_pool,
        timeline_path=settings.crew_timeline_path,
    )

    if quota_history is not None and quota.status == "ok":
        record_live_quota_snapshot(quota_history, base_quota, codex_rl, now_dt or datetime.now(UTC))

    payload = UsageQuotasPayload(
        status="ok",
        window=window,
        generated_at=_now_iso(resolved_now),
        quota=quota,
        totals=totals,
        pools=pools,
        crews=crews_rows,
        models=models_rows,
        model_effort=model_effort_rows,
        top_tickets=ticket_rows[:TOP_TICKETS_LIMIT],
    )
    with _PAYLOAD_CACHE_LOCK:
        if len(_PAYLOAD_CACHE) >= 64:
            _PAYLOAD_CACHE.pop(next(iter(_PAYLOAD_CACHE)), None)
        _PAYLOAD_CACHE[cache_key] = (mono, payload)
    return payload
