"""Persistence, watchdog schedule control, and 1-click upgrade ticket creation for CVE scans."""

from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nostromo_hq.collectors.autopilot import (
    _format_epoch_us,
    _parse_show_output,
    _parse_systemd_timestamp,
)
from nostromo_hq.collectors.cve_http import MAX_REPORT_BYTES, sanitize_https_url
from nostromo_hq.collectors.dependencies import DependenciesError, collect_dependencies
from nostromo_hq.collectors.dependencies_parsers import (
    is_concrete_version,
    normalize_package_name,
)
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    collect_tickets_overview,
    create_ticket,
    set_ticket_overnight,
)
from nostromo_hq.collectors.workspaces_meta import _PROJECT_NAME_RE
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.cve_researcher import (
    CveFinding,
    CveResearcherStatusPayload,
    CveTicketCreateResponse,
    CveTicketResultItem,
    CveWatchdogCadence,
    CveWatchdogSchedule,
    CveWatchdogUpdateRequest,
    DriftRemediateItem,
    DriftRemediateRequest,
    DriftRemediateResponse,
)

logger = logging.getLogger(__name__)

CVE_WATCH_TIMER_UNIT = "nostromo-cve-watch.timer"
CVE_WATCH_SERVICE_UNIT = "nostromo-cve-watch.service"

CADENCE_MAP: dict[CveWatchdogCadence, tuple[str, str]] = {
    "6h": ("Every 6h", "*-*-* 00/6:00:00"),
    "daily_03": ("Daily 03:00", "*-*-* 03:00:00"),
    "weekly": ("Weekly (Sun 03:00)", "Sun *-*-* 03:00:00"),
}


def _alerted_ids_path(settings: DashboardSettings) -> Path:
    return settings.cve_report_file.expanduser().parent / "cve-alerted.json"


def _markdown_report_path(settings: DashboardSettings) -> Path:
    return settings.cve_report_file.expanduser().with_suffix(".md")


def load_alerted_cve_ids(settings: DashboardSettings) -> set[str]:
    """Load set of previously seen/alerted CVE finding IDs."""
    path = _alerted_ids_path(settings)
    try:
        if path.is_symlink() or not path.is_file():
            return set()
        if path.stat().st_size > MAX_REPORT_BYTES:
            return set()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {str(item).strip() for item in raw if str(item).strip()}
        if isinstance(raw, dict) and isinstance(raw.get("ids"), list):
            return {str(item).strip() for item in raw["ids"] if str(item).strip()}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return set()
    return set()


def save_alerted_cve_ids(settings: DashboardSettings, ids: set[str]) -> None:
    """Persist seen/alerted CVE finding IDs atomically."""
    path = _alerted_ids_path(settings)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"ids": sorted(ids)[:2000]}
        encoded = json.dumps(payload, indent=2).encode("utf-8")
        if len(encoded) > MAX_REPORT_BYTES:
            encoded = json.dumps({"ids": sorted(ids)[:500]}).encode("utf-8")
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(encoded)
        tmp.replace(path)
    except OSError as exc:
        logger.debug("Failed to persist alerted CVE IDs: %s", exc)


def render_cve_markdown_summary(report: CveResearcherStatusPayload) -> str:
    """Render a concise Markdown summary of the CVE report with clickable HTTPS citations."""
    lines: list[str] = [
        "# Supply-Chain CVE & Security Advisory Report",
        "",
        f"- **Status:** `{report.status}` ({report.phase})",
        f"- **Last Scanned:** `{report.last_scanned_at or report.finished_at or 'never'}`",
        (
            f"- **Packages Scanned:** {report.packages_scanned} across "
            f"{report.projects_scanned} projects"
        ),
        f"- **Ecosystems:** {', '.join(report.ecosystems_scanned) or 'none'}",
        (
            f"- **Findings:** {report.severity_counts.total} total "
            f"(Critical: {report.severity_counts.critical}, High: {report.severity_counts.high}, "
            f"Medium: {report.severity_counts.medium}, Low: {report.severity_counts.low})"
        ),
        "",
    ]
    if not report.findings:
        lines.append("No known advisories matched pinned workspace dependencies.")
        return "\n".join(lines) + "\n"

    lines.append("## Findings")
    lines.append("")
    for item in report.findings[:100]:
        vers = ", ".join(item.installed_versions) or "unpinned"
        fix = f" -> fix `{item.fixed_version}`" if item.fixed_version else " (no fix published)"
        projs = ", ".join(item.projects) or "workspace"
        lines.append(
            f"- **[{item.severity.upper()}] `{item.id}`** — `{item.ecosystem}:{item.package}` "
            f"(`{vers}`{fix}) in `{projs}`"
        )
        if item.summary:
            lines.append(f"  - {item.summary}")
        safe_links = [
            f"[{src.label}]({src.url})"
            for src in item.sources
            if sanitize_https_url(src.url) is not None
        ]
        if safe_links:
            lines.append(f"  - Sources: {' · '.join(safe_links)}")
    return "\n".join(lines) + "\n"


def persist_cve_report(
    settings: DashboardSettings,
    report: CveResearcherStatusPayload,
    *,
    max_report_bytes: int = MAX_REPORT_BYTES,
) -> int:
    """Atomically write cve-report.json and cve-report.md enforcing the 256 KiB JSON cap."""
    report_path = settings.cve_report_file.expanduser()
    report_path.parent.mkdir(parents=True, exist_ok=True)

    trimmed = report.model_copy(deep=True)
    trimmed.report_path = str(report_path)

    def _serialize(model: CveResearcherStatusPayload) -> bytes:
        return json.dumps(model.model_dump(mode="json"), separators=(",", ":")).encode("utf-8")

    encoded = _serialize(trimmed)
    if len(encoded) > max_report_bytes:
        # Phase 1: strip verbose details while keeping all finding metadata & citations
        for finding in trimmed.findings:
            finding.details = ""
            if len(finding.summary) > 180:
                finding.summary = finding.summary[:177] + "..."
            finding.sources = finding.sources[:3]
        encoded = _serialize(trimmed)

    if len(encoded) > max_report_bytes:
        # Phase 2: trim lowest-severity tail findings until JSON fits strictly <= max_report_bytes
        trimmed.warnings.append(
            f"Persisted report truncated to satisfy {max_report_bytes // 1024} KiB cap."
        )
        while len(encoded) > max_report_bytes and trimmed.findings:
            trimmed.findings.pop()
            encoded = _serialize(trimmed)
        if len(encoded) > max_report_bytes:
            trimmed.warnings = trimmed.warnings[:5]
            encoded = _serialize(trimmed)

    trimmed.report_bytes = len(encoded)
    encoded = _serialize(trimmed)
    while len(encoded) > max_report_bytes and trimmed.findings:
        trimmed.findings.pop()
        trimmed.report_bytes = len(encoded)
        encoded = _serialize(trimmed)

    tmp = report_path.with_suffix(".tmp")
    tmp.write_bytes(encoded)
    tmp.replace(report_path)

    md_path = _markdown_report_path(settings)
    md_bytes = render_cve_markdown_summary(trimmed).encode("utf-8")[:max_report_bytes]
    md_tmp = md_path.with_suffix(".md.tmp")
    md_tmp.write_bytes(md_bytes)
    md_tmp.replace(md_path)
    return len(encoded)


def load_persisted_cve_report(
    settings: DashboardSettings,
    *,
    max_report_bytes: int = MAX_REPORT_BYTES,
) -> CveResearcherStatusPayload | None:
    """Load the latest persisted CVE report JSON if valid and within size bounds."""
    report_path = settings.cve_report_file.expanduser()
    try:
        if report_path.is_symlink() or not report_path.is_file():
            return None
        size = report_path.stat().st_size
        if size > max_report_bytes:
            logger.warning("Ignoring oversized CVE report %s (%d B)", report_path, size)
            return None
        raw = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        parsed = CveResearcherStatusPayload.model_validate(raw)
        parsed.running = False
        parsed.report_bytes = size
        parsed.report_path = str(report_path)
        return parsed
    except Exception as exc:
        logger.debug("Could not load persisted CVE report %s: %s", report_path, exc)
        return None


def load_watchdog_config(settings: DashboardSettings) -> dict[str, Any]:
    """Load persisted watchdog preference JSON (cadence, overnight_enabled)."""
    path = settings.cve_watch_config_file.expanduser()
    defaults: dict[str, Any] = {
        "cadence": "daily_03",
        "overnight_enabled": False,
        "enabled_preference": False,
    }
    try:
        if path.is_symlink() or not path.is_file():
            return defaults
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cadence = raw.get("cadence")
            if cadence in CADENCE_MAP:
                defaults["cadence"] = cadence
            if isinstance(raw.get("overnight_enabled"), bool):
                defaults["overnight_enabled"] = raw["overnight_enabled"]
            if isinstance(raw.get("enabled_preference"), bool):
                defaults["enabled_preference"] = raw["enabled_preference"]
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return defaults


def save_watchdog_config(settings: DashboardSettings, config: dict[str, Any]) -> None:
    """Atomically save watchdog preference JSON."""
    path = settings.cve_watch_config_file.expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        logger.debug("Failed to save CVE watchdog config: %s", exc)


def _run_user_systemctl(args: list[str], timeout: float) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


def _extract_timer_json_timestamps(stdout: str) -> tuple[str | None, str | None]:
    text = stdout.strip()
    if not text:
        return None, None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(parsed, list):
        return None, None
    for item in parsed:
        if isinstance(item, dict) and item.get("unit") == CVE_WATCH_TIMER_UNIT:
            return _format_epoch_us(item.get("next")), _format_epoch_us(item.get("last"))
    return None, None


def collect_watchdog_schedule(
    settings: DashboardSettings,
    *,
    query_systemd: bool = True,
) -> CveWatchdogSchedule:
    """Inspect nostromo-cve-watch.timer via systemd --user and merge saved preferences."""
    cfg = load_watchdog_config(settings)
    cadence: CveWatchdogCadence = cfg["cadence"]
    cadence_label, on_calendar = CADENCE_MAP[cadence]
    unit_file = settings.systemd_user_dir.expanduser() / CVE_WATCH_TIMER_UNIT
    installed = unit_file.is_file()
    enabled = bool(cfg.get("enabled_preference", False))
    active = False
    next_run_at: str | None = None
    last_run_at: str | None = None

    if query_systemd:
        timeout = min(settings.subprocess_timeout, 2.5)
        show_proc = _run_user_systemctl(
            [
                "show",
                CVE_WATCH_TIMER_UNIT,
                "--property=LoadState,UnitFileState,ActiveState,NextElapseUSecRealtime,LastTriggerUSec",
            ],
            timeout,
        )
        if show_proc is not None and show_proc.returncode == 0:
            props = _parse_show_output(show_proc.stdout)
            if props.get("LoadState") == "loaded":
                installed = True
                active = props.get("ActiveState") == "active"
                enabled = props.get("UnitFileState") in {"enabled", "static", "indirect"} or active
                next_run_at = _parse_systemd_timestamp(props.get("NextElapseUSecRealtime"))
                last_run_at = _parse_systemd_timestamp(props.get("LastTriggerUSec"))

        if installed and (next_run_at is None or last_run_at is None):
            timers_proc = _run_user_systemctl(
                ["list-timers", CVE_WATCH_TIMER_UNIT, "--all", "--output=json"],
                timeout,
            )
            if timers_proc is not None and timers_proc.returncode == 0:
                t_next, t_last = _extract_timer_json_timestamps(timers_proc.stdout)
                next_run_at = next_run_at or t_next
                last_run_at = last_run_at or t_last

    return CveWatchdogSchedule(
        unit_name=CVE_WATCH_TIMER_UNIT,
        installed=installed,
        enabled=enabled,
        active=active,
        cadence=cadence,
        cadence_label=cadence_label,
        on_calendar=on_calendar,
        next_run_at=next_run_at,
        last_run_at=last_run_at,
        overnight_enabled=bool(cfg.get("overnight_enabled", False)),
    )


def update_watchdog_schedule(
    settings: DashboardSettings,
    update: CveWatchdogUpdateRequest,
    *,
    query_systemd: bool = True,
) -> CveWatchdogSchedule:
    """Update saved CVE watchdog preferences and toggle systemd timer if installed."""
    cfg = load_watchdog_config(settings)
    if update.cadence is not None and update.cadence in CADENCE_MAP:
        cfg["cadence"] = update.cadence
    if update.overnight_enabled is not None:
        cfg["overnight_enabled"] = bool(update.overnight_enabled)
    if update.enabled is not None:
        cfg["enabled_preference"] = bool(update.enabled)
        if query_systemd:
            unit_file = settings.systemd_user_dir.expanduser() / CVE_WATCH_TIMER_UNIT
            if unit_file.is_file():
                action = ["enable", "--now"] if update.enabled else ["disable", "--now"]
                _run_user_systemctl([*action, CVE_WATCH_TIMER_UNIT], settings.subprocess_timeout)
    save_watchdog_config(settings, cfg)
    return collect_watchdog_schedule(settings, query_systemd=query_systemd)


def _format_ticket_title(finding: CveFinding) -> str:
    if finding.fixed_version:
        return (
            f"[Security][CVE] Upgrade {finding.package} to {finding.fixed_version} ({finding.id})"
        )
    return f"[Security][CVE] Remediate {finding.package} ({finding.id})"


def _format_ticket_description(finding: CveFinding, project: str) -> str:
    vers = ", ".join(finding.installed_versions) or "unpinned"
    fix_line = (
        f"`{finding.fixed_version}`"
        if finding.fixed_version
        else "No fixed release reported yet — inspect advisories for mitigation/replacement."
    )
    manifests = ", ".join(f"`{m}`" for m in finding.manifests) or "unknown"
    aliases = ", ".join(f"`{a}`" for a in finding.aliases) if finding.aliases else "none"
    lines = [
        (
            f"Remediate supply-chain vulnerability `{finding.id}` affecting "
            f"`{finding.ecosystem}:{finding.package}` in `{project}`."
        ),
        "",
        "### Advisory Details",
        f"- **Severity:** `{finding.severity.upper()}`"
        + (f" (CVSS {finding.cvss_score:.1f})" if finding.cvss_score is not None else ""),
        f"- **Package:** `{finding.package}` (`{finding.ecosystem}`)",
        f"- **Installed Version(s):** `{vers}`",
        f"- **Recommended Fix Version:** {fix_line}",
        f"- **Aliases:** {aliases}",
        f"- **Manifest(s):** {manifests}",
    ]
    if finding.summary:
        lines.append(f"- **Summary:** {finding.summary}")
    safe_sources = [s for s in finding.sources if sanitize_https_url(s.url) is not None]
    if safe_sources:
        lines.append("")
        lines.append("### Verified Web Sources")
        for src in safe_sources:
            lines.append(f"- [{src.label} ({src.source_type})]({src.url})")
    lines.extend(
        [
            "",
            "### Verification",
            "- Bump dependency manifest/lockfile to the fixed version (or apply mitigation).",
            "- Re-run tests and confirm the advisory clears in HQ External Libraries.",
        ]
    )
    return "\n".join(lines)


def _index_existing_cve_tickets(
    settings: DashboardSettings,
    selected: list[CveFinding],
) -> dict[tuple[str, str], str]:
    """Index open/in-progress tickets for CVE upgrade ticket deduplication."""
    existing_tickets: dict[tuple[str, str], str] = {}
    overview = collect_tickets_overview(settings)
    if overview.status != "ok":
        return existing_tickets
    selected_ids = [f.id for f in selected]
    for tkt in overview.tickets:
        if tkt.status == "done":
            continue
        low_title = (tkt.title or "").lower()
        existing_tickets[(tkt.project, low_title)] = tkt.ticket_key
        for fid in selected_ids:
            if fid.lower() in low_title:
                existing_tickets[(tkt.project, fid.lower())] = tkt.ticket_key
    return existing_tickets


def _try_mark_ticket_overnight(settings: DashboardSettings, ticket_key: str) -> None:
    """Best-effort mark a newly created ticket as overnight."""
    try:
        set_ticket_overnight(settings, ticket_key)
    except TicketsServiceError as exc:
        logger.warning("Created %s but could not mark overnight: %s", ticket_key, exc)


def _create_or_reuse_cve_finding_ticket(
    settings: DashboardSettings,
    finding: CveFinding,
    project: str,
    title: str,
    *,
    overnight: bool,
    existing_tickets: dict[tuple[str, str], str],
) -> CveTicketResultItem:
    """Reuse an open CVE ticket for (finding, project) or create a new upgrade ticket."""
    dup_key = (project, finding.id.lower())
    title_key = (project, title.lower())
    existing_key = existing_tickets.get(dup_key) or existing_tickets.get(title_key)
    if existing_key:
        finding.ticket_id = existing_key
        return CveTicketResultItem(
            finding_id=finding.id,
            project=project,
            package=finding.package,
            ticket_id=existing_key,
            status="reused",
            title=title,
            detail=f"Reused existing open ticket {existing_key}.",
        )

    try:
        created = create_ticket(
            settings,
            project=project,
            title=title,
            description=_format_ticket_description(finding, project),
            ticket_type="bug",
        )
        if overnight:
            _try_mark_ticket_overnight(settings, created.ticket_key)
        existing_tickets[dup_key] = created.ticket_key
        existing_tickets[title_key] = created.ticket_key
        finding.ticket_id = created.ticket_key
        suffix = " (Overnight)" if overnight else ""
        return CveTicketResultItem(
            finding_id=finding.id,
            project=project,
            package=finding.package,
            ticket_id=created.ticket_key,
            status="created",
            title=title,
            detail=f"Created ticket {created.ticket_key}{suffix}",
        )
    except TicketsServiceError as exc:
        return CveTicketResultItem(
            finding_id=finding.id,
            project=project,
            package=finding.package,
            ticket_id="",
            status="error",
            title=title,
            detail=exc.detail,
        )


def create_cve_upgrade_tickets(
    settings: DashboardSettings,
    findings: list[CveFinding],
    *,
    finding_ids: list[str] | None = None,
    project_filter: str | None = None,
    overnight: bool = False,
) -> CveTicketCreateResponse:
    """Create deduplicated [Security][CVE] upgrade tickets for matching CVE findings."""
    wanted_ids = {fid.strip() for fid in (finding_ids or []) if fid and fid.strip()}
    selected = [f for f in findings if not wanted_ids or f.id in wanted_ids]
    if not selected:
        return CveTicketCreateResponse()

    existing_tickets = _index_existing_cve_tickets(settings, selected)
    items: list[CveTicketResultItem] = []

    for finding in selected:
        target_projects = (
            [p for p in finding.projects if p == project_filter]
            if project_filter
            else list(finding.projects)
        )
        if not target_projects:
            continue
        title = _format_ticket_title(finding)
        for project in target_projects:
            items.append(
                _create_or_reuse_cve_finding_ticket(
                    settings,
                    finding,
                    project,
                    title,
                    overnight=overnight,
                    existing_tickets=existing_tickets,
                )
            )

    return CveTicketCreateResponse(
        created_count=sum(1 for it in items if it.status == "created"),
        reused_count=sum(1 for it in items if it.status == "reused"),
        error_count=sum(1 for it in items if it.status == "error"),
        items=items,
    )


_VER_PART_RE = re.compile(r"(\d+|[A-Za-z]+)")
_SAFE_PKG_NAME_RE = re.compile(r"^[A-Za-z0-9@._:/+-]+$")
_SAFE_VER_RE = re.compile(r"^[A-Za-z0-9._:+~-]+$")


def _version_sort_key(version: str) -> tuple[tuple[int, int | str], ...]:
    """Build a natural numeric/lexicographic tuple key to pick the highest fleet version."""
    cleaned = version.strip().lstrip("vV")
    parts: list[tuple[int, int | str]] = []
    for token in _VER_PART_RE.findall(cleaned):
        if token.isdigit():
            parts.append((1, int(token)))
        else:
            parts.append((0, token.lower()))
    return tuple(parts)


def _validate_drift_request(
    req: DriftRemediateRequest,
) -> tuple[str, set[str] | None, str | None]:
    """Validate and normalize package, optional project filter, and optional target version."""
    raw_pkg = req.package.strip()
    if not raw_pkg or not _SAFE_PKG_NAME_RE.match(raw_pkg):
        raise DependenciesError(400, "Invalid package name.")

    requested_projects: set[str] | None = None
    if req.projects:
        cleaned_projects: set[str] = set()
        for proj in req.projects:
            p = proj.strip()
            if not p or not _PROJECT_NAME_RE.match(p):
                raise DependenciesError(400, f"Invalid project name: {proj!r}")
            cleaned_projects.add(p)
        requested_projects = cleaned_projects

    cleaned_target: str | None = None
    if req.target_version is not None:
        cleaned_target = req.target_version.strip()
        if not cleaned_target or not _SAFE_VER_RE.match(cleaned_target):
            raise DependenciesError(400, "Invalid target version.")
    return raw_pkg, requested_projects, cleaned_target


def _index_existing_drift_tickets(
    settings: DashboardSettings,
    norm_pkg: str,
    target_version: str,
) -> dict[tuple[str, str], str]:
    """Index open/in-progress tickets for drift ticket deduplication."""
    existing_tickets: dict[tuple[str, str], str] = {}
    overview = collect_tickets_overview(settings)
    if overview.status != "ok":
        return existing_tickets
    low_target = target_version.lower()
    for tkt in overview.tickets:
        if tkt.status == "done":
            continue
        low_title = (tkt.title or "").lower()
        existing_tickets[(tkt.project, low_title)] = tkt.ticket_key
        if (
            "[dependencies][drift]" in low_title
            and norm_pkg in low_title
            and low_target in low_title
        ):
            existing_tickets[(tkt.project, f"drift:{norm_pkg}:{low_target}")] = tkt.ticket_key
    return existing_tickets


@dataclass(frozen=True, slots=True)
class DriftTicketContext:
    """Shared context for creating or reusing version-drift alignment tickets."""

    pkg_name: str
    ecosystem: str
    norm_pkg: str
    target_version: str
    title: str
    fleet_summary: str
    overnight: bool
    existing_tickets: dict[tuple[str, str], str]


def _create_or_reuse_drift_ticket(
    settings: DashboardSettings,
    project: str,
    occ_entries: list[tuple[str, str]],
    ctx: DriftTicketContext,
) -> DriftRemediateItem:
    """Reuse an open drift ticket for project or create a new alignment ticket."""
    current_display = ", ".join(sorted({v for v, _m in occ_entries}))
    manifest_display = ", ".join(sorted({m for _v, m in occ_entries if m}))
    dup_key = (project, f"drift:{ctx.norm_pkg}:{ctx.target_version.lower()}")
    title_key = (project, ctx.title.lower())
    existing_key = ctx.existing_tickets.get(dup_key) or ctx.existing_tickets.get(title_key)
    if existing_key:
        return DriftRemediateItem(
            project=project,
            current_version=current_display,
            target_version=ctx.target_version,
            manifest=manifest_display,
            ticket_id=existing_key,
            status="reused",
            title=ctx.title,
            detail=f"Reused existing ticket {existing_key}.",
        )

    manifest_lines = "\n".join(f"- `{m}` (currently `{v}`)" for v, m in sorted(set(occ_entries)))
    description = "\n".join(
        [
            (
                f"Align `{ctx.ecosystem}:{ctx.pkg_name}` in `{project}` "
                f"from `{current_display}` to `{ctx.target_version}` to eliminate version drift."
            ),
            "",
            "### Drift Details",
            f"- **Package:** `{ctx.pkg_name}` (`{ctx.ecosystem}`)",
            f"- **Current Version(s):** `{current_display}`",
            f"- **Target Fleet Version:** `{ctx.target_version}`",
            f"- **Versions Observed Across Fleet:** `{ctx.fleet_summary}`",
            "",
            "### Manifests to Update",
            manifest_lines or "- Inspect project lockfile/manifest.",
            "",
            "### Verification",
            f"- Update `{ctx.pkg_name}` to `{ctx.target_version}` and refresh lockfile.",
            "- Re-run project test suite and confirm drift clears in HQ External Libraries.",
        ]
    )
    try:
        created = create_ticket(
            settings,
            project=project,
            title=ctx.title,
            description=description,
            ticket_type="task",
        )
        if ctx.overnight:
            _try_mark_ticket_overnight(settings, created.ticket_key)
        ctx.existing_tickets[dup_key] = created.ticket_key
        ctx.existing_tickets[title_key] = created.ticket_key
        suffix = " (Overnight)" if ctx.overnight else ""
        return DriftRemediateItem(
            project=project,
            current_version=current_display,
            target_version=ctx.target_version,
            manifest=manifest_display,
            ticket_id=created.ticket_key,
            status="created",
            title=ctx.title,
            detail=f"Created ticket {created.ticket_key}{suffix}",
        )
    except TicketsServiceError as exc:
        return DriftRemediateItem(
            project=project,
            current_version=current_display,
            target_version=ctx.target_version,
            manifest=manifest_display,
            ticket_id="",
            status="error",
            title=ctx.title,
            detail=exc.detail,
        )


def remediate_version_drift(
    settings: DashboardSettings,
    req: DriftRemediateRequest,
) -> DriftRemediateResponse:
    """Create deduplicated [Dependencies][Drift] alignment tickets for lagging projects."""
    raw_pkg, requested_projects, cleaned_target = _validate_drift_request(req)
    deps = collect_dependencies(settings)
    if deps.status != "ok":
        raise DependenciesError(503, deps.error or "Unable to inspect workspace dependencies.")

    eco = req.ecosystem
    norm_pkg = normalize_package_name(eco, raw_pkg)
    matched_pkg = next(
        (p for p in deps.packages if p.ecosystem == eco and p.normalized_name == norm_pkg),
        None,
    )
    if matched_pkg is None:
        msg = f"Package '{raw_pkg}' ({req.ecosystem}) was not found in active workspaces."
        raise DependenciesError(404, msg)

    concrete_versions = sorted(
        {v for v in matched_pkg.versions if is_concrete_version(v)}, key=_version_sort_key
    )
    if not concrete_versions:
        msg = f"Package '{matched_pkg.name}' has no concrete pinned versions to align."
        raise DependenciesError(400, msg)

    target_version = cleaned_target or concrete_versions[-1]
    if not matched_pkg.has_version_drift and cleaned_target is None:
        msg = f"Package '{matched_pkg.name}' has no version drift across projects."
        raise DependenciesError(400, msg)

    lagging_by_project: dict[str, list[tuple[str, str]]] = {}
    for occ in matched_pkg.project_versions:
        if requested_projects is not None and occ.project not in requested_projects:
            continue
        if occ.version == target_version or not is_concrete_version(occ.version):
            continue
        lagging_by_project.setdefault(occ.project, []).append((occ.version, occ.manifest))

    if not lagging_by_project:
        return DriftRemediateResponse(
            package=matched_pkg.name,
            ecosystem=matched_pkg.ecosystem,
            target_version=target_version,
        )

    drift_ctx = DriftTicketContext(
        pkg_name=matched_pkg.name,
        ecosystem=matched_pkg.ecosystem,
        norm_pkg=norm_pkg,
        target_version=target_version,
        title=f"[Dependencies][Drift] Align {matched_pkg.name} to {target_version}",
        fleet_summary=", ".join(concrete_versions),
        overnight=req.overnight,
        existing_tickets=_index_existing_drift_tickets(settings, norm_pkg, target_version),
    )
    items = [
        _create_or_reuse_drift_ticket(settings, project, lagging_by_project[project], drift_ctx)
        for project in sorted(lagging_by_project.keys())
    ]

    return DriftRemediateResponse(
        package=matched_pkg.name,
        ecosystem=matched_pkg.ecosystem,
        target_version=target_version,
        created_count=sum(1 for it in items if it.status == "created"),
        reused_count=sum(1 for it in items if it.status == "reused"),
        error_count=sum(1 for it in items if it.status == "error"),
        items=items,
    )
