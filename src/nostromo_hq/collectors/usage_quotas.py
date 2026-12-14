"""Live `agy usage` quota parser and transcript token telemetry aggregator (TKT-0219)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.crew import CrewManager
from nostromo_hq.collectors.power_profile import load_power_profile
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
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
}

QUOTA_SUBPROCESS_TIMEOUT_SEC = 10.0
QUOTA_CACHE_TTL_SEC = 60.0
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


def clear_usage_quotas_caches() -> None:
    """Clear quota TTL and transcript parse caches (primarily for deterministic tests)."""
    with _QUOTA_CACHE_LOCK:
        _QUOTA_CACHE.clear()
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


def collect_usage_quotas(
    settings: DashboardSettings,
    *,
    window: UsageWindow = "24h",
    refresh_quota: bool = False,
    crew_manager: CrewManager | None = None,
    brain_dirs: Sequence[Path] | None = None,
    now_dt: datetime | None = None,
    now_mono: float | None = None,
) -> UsageQuotasPayload:
    """Collect live account quotas and per-crew/model/ticket token usage for the window."""
    resolved_now = now_dt if now_dt is not None else datetime.now().astimezone()
    window_end_ts = resolved_now.astimezone(UTC).timestamp()
    window_start_ts = window_end_ts - float(WINDOW_SECONDS[window])

    quota = collect_quota_snapshot(
        settings,
        refresh=refresh_quota,
        now_mono=now_mono,
        now_dt=resolved_now,
    )
    codex_transcripts, codex_rl = collect_codex_usage_and_quotas(settings, window_start_ts)
    if codex_rl is not None and codex_rl.buckets:
        merged_buckets = [*quota.buckets, *codex_rl.buckets]
        if quota.status != "ok":
            quota = QuotaSnapshot(
                status="ok",
                fetched_at=codex_rl.fetched_at or _now_iso(resolved_now),
                cached=False,
                error=None,
                buckets=merged_buckets,
            )
        else:
            quota = quota.model_copy(update={"buckets": merged_buckets})

    ticket_projects, active_by_crew, observed_crews = _hydrate_active_crews(
        settings,
        crew_manager,
    )

    crew_acc: dict[str, dict[str, Any]] = {cid: _empty_crew_bucket() for cid in observed_crews}
    model_acc: dict[str, dict[str, Any]] = {}
    ticket_acc: dict[str, dict[str, Any]] = {}
    pool_acc: dict[ModelPool, dict[str, int]] = {
        "gemini": {"turns": 0, "total_tokens": 0},
        "claude": {"turns": 0, "total_tokens": 0},
        "openai": {"turns": 0, "total_tokens": 0},
        "other": {"turns": 0, "total_tokens": 0},
    }

    roots = resolve_transcript_roots(settings, brain_dirs=brain_dirs)
    transcript_files = discover_safe_transcript_files(roots, window_start_ts)
    parsed_transcripts: list[ParsedUsageTranscript] = []
    for file_path in transcript_files:
        parsed_item = get_cached_usage_transcript(file_path)
        if parsed_item is not None and parsed_item.events:
            parsed_transcripts.append(parsed_item)
    parsed_transcripts.extend(codex_transcripts)

    total_sessions = 0
    total_turns = 0
    total_input = 0
    total_cache = 0
    total_output = 0

    for parsed in parsed_transcripts:
        if not parsed.events:
            continue
        if parsed.max_ts is not None and parsed.max_ts < window_start_ts:
            continue
        if parsed.min_ts is not None and parsed.min_ts > window_end_ts:
            continue

        in_window_events = [ev for ev in parsed.events if window_start_ts <= ev.ts <= window_end_ts]
        if not in_window_events:
            continue

        crew_key = parsed.crew_id if parsed.crew_id else IDE_OTHER_LABEL
        c_bucket = crew_acc.setdefault(crew_key, _empty_crew_bucket())
        c_bucket["sessions"] += 1
        total_sessions += 1
        if parsed.ticket_key:
            c_bucket["tickets"].add(parsed.ticket_key)

        t_bucket: dict[str, Any] | None = None
        if parsed.ticket_key:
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
            else:
                if not t_bucket["project"]:
                    t_bucket["project"] = parsed.project or ticket_projects.get(parsed.ticket_key)
                if not t_bucket["crew_id"] and parsed.crew_id:
                    t_bucket["crew_id"] = parsed.crew_id

        for ev in in_window_events:
            ev_total = ev.input_tokens + ev.cache_read_tokens + ev.output_tokens
            pool = classify_model_pool(ev.model)

            total_turns += 1
            total_input += ev.input_tokens
            total_cache += ev.cache_read_tokens
            total_output += ev.output_tokens

            pool_acc[pool]["turns"] += 1
            pool_acc[pool]["total_tokens"] += ev_total

            c_bucket["turns"] += 1
            c_bucket["input_tokens"] += ev.input_tokens
            c_bucket["cache_read_tokens"] += ev.cache_read_tokens
            c_bucket["output_tokens"] += ev.output_tokens
            c_bucket[f"{pool}_tokens"] += ev_total
            c_bucket["models"].add(ev.model)

            m_bucket = model_acc.setdefault(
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

    grand_total = total_input + total_cache + total_output

    crew_ids_sorted = sorted(
        (cid for cid in crew_acc if cid != IDE_OTHER_LABEL),
        key=_crew_sort_key,
    )
    ide_bucket = crew_acc.get(IDE_OTHER_LABEL)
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
                crew_acc[cid]["gemini_tokens"],
                crew_acc[cid]["claude_tokens"],
                crew_acc[cid]["openai_tokens"],
                crew_acc[cid]["other_tokens"],
                crew_acc[cid]["turns"],
            ),
            sessions=crew_acc[cid]["sessions"],
            tickets_count=len(crew_acc[cid]["tickets"]),
            turns=crew_acc[cid]["turns"],
            input_tokens=crew_acc[cid]["input_tokens"],
            cache_read_tokens=crew_acc[cid]["cache_read_tokens"],
            output_tokens=crew_acc[cid]["output_tokens"],
            total_tokens=(
                c_total := crew_acc[cid]["input_tokens"]
                + crew_acc[cid]["cache_read_tokens"]
                + crew_acc[cid]["output_tokens"]
            ),
            cache_hit_pct=_compute_cache_hit_pct(
                crew_acc[cid]["input_tokens"],
                crew_acc[cid]["cache_read_tokens"],
            ),
            share_pct=_compute_share_pct(c_total, grand_total),
            models_used=sorted(crew_acc[cid]["models"]),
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
            for model_name, mb in model_acc.items()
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
            for tkt_key, tb in ticket_acc.items()
        ),
        key=lambda row: (-row.total_tokens, -row.turns, row.ticket_key),
    )

    pools: list[PoolSummary] = [
        PoolSummary(
            pool="gemini",
            label="Gemini",
            turns=pool_acc["gemini"]["turns"],
            total_tokens=pool_acc["gemini"]["total_tokens"],
            share_pct=_compute_share_pct(pool_acc["gemini"]["total_tokens"], grand_total),
        ),
        PoolSummary(
            pool="claude",
            label="Claude",
            turns=pool_acc["claude"]["turns"],
            total_tokens=pool_acc["claude"]["total_tokens"],
            share_pct=_compute_share_pct(pool_acc["claude"]["total_tokens"], grand_total),
        ),
        PoolSummary(
            pool="openai",
            label="OpenAI Codex",
            turns=pool_acc["openai"]["turns"],
            total_tokens=pool_acc["openai"]["total_tokens"],
            share_pct=_compute_share_pct(pool_acc["openai"]["total_tokens"], grand_total),
        ),
    ]
    if pool_acc["other"]["turns"] > 0 or pool_acc["other"]["total_tokens"] > 0:
        pools.append(
            PoolSummary(
                pool="other",
                label="Other",
                turns=pool_acc["other"]["turns"],
                total_tokens=pool_acc["other"]["total_tokens"],
                share_pct=_compute_share_pct(pool_acc["other"]["total_tokens"], grand_total),
            )
        )

    totals: dict[str, int | float] = {
        "sessions": total_sessions,
        "turns": total_turns,
        "input_tokens": total_input,
        "cache_read_tokens": total_cache,
        "output_tokens": total_output,
        "total_tokens": grand_total,
        "cache_hit_pct": _compute_cache_hit_pct(total_input, total_cache),
    }

    return UsageQuotasPayload(
        status="ok",
        window=window,
        generated_at=_now_iso(resolved_now),
        quota=quota,
        totals=totals,
        pools=pools,
        crews=crews_rows,
        models=models_rows,
        top_tickets=ticket_rows[:TOP_TICKETS_LIMIT],
    )
