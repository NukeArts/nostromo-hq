"""Supply-Chain CVE & Security Advisory Researcher engine (TKT-0143)."""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from nostromo_hq.collectors.cve_http import (
    HTTP_TIMEOUT_SECONDS,
    MAX_CACHE_BYTES,
    MAX_REPORT_BYTES,
    MAX_RESPONSE_BYTES,
    MAX_RUN_DOWNLOAD_BYTES,
    CveHttpError,
    DiskCveCache,
    DownloadBudgetError,
    HttpOpener,
    OversizedResponseError,
    RunDownloadBudget,
    bounded_http_json_detailed,
    sanitize_https_url_no_query,
)
from nostromo_hq.collectors.cve_osv import (
    SEVERITY_RANK,
    VULN_ID_SAFE_RE,
    build_finding_citations,  # noqa: F401
    build_osv_query,
    count_severities,
    extract_fixed_version,  # noqa: F401
    extract_severity,  # noqa: F401
)
from nostromo_hq.collectors.cve_watchdog import (
    collect_watchdog_schedule,
    create_cve_upgrade_tickets,
    load_alerted_cve_ids,
    load_persisted_cve_report,
    persist_cve_report,
    save_alerted_cve_ids,
    update_watchdog_schedule,
)
from nostromo_hq.collectors.dependencies import collect_dependencies
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.agents import StandaloneAgentRun
from nostromo_hq.models.cve_researcher import (
    CveFinding,
    CveResearcherStatusPayload,
    CveScanTrigger,
    CveSeverityCounts,
    CveTicketCreateResponse,
    CveVisitedSource,
    CveWatchdogSchedule,
    CveWatchdogUpdateRequest,
)
from nostromo_hq.models.dependencies import DependencyEcosystem, DependencyPackage

logger = logging.getLogger(__name__)

OSV_QUERYBATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL_TEMPLATE = "https://api.osv.dev/v1/vulns/{vuln_id}"
OSV_WEB_URL_TEMPLATE = "https://osv.dev/vulnerability/{vuln_id}"
OSV_BATCH_SIZE = 100
MAX_VULN_DETAIL_LOOKUPS = 150
MAX_VISITED_SOURCES = 40


class CveResearcherError(Exception):
    """Structured error for CVE researcher API routes."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class _QuerySlot:
    pkg: DependencyPackage
    version: str
    query: dict[str, Any]


@dataclass
class _RunCounters:
    queries_sent: int = 0
    cache_hits: int = 0


class CveResearcherManager:
    """Thread-safe Supply-Chain CVE Researcher runner, cache manager, and status store."""

    def __init__(
        self,
        settings: DashboardSettings,
        *,
        opener: HttpOpener | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_run_download_bytes: int = MAX_RUN_DOWNLOAD_BYTES,
        max_cache_bytes: int = MAX_CACHE_BYTES,
        max_report_bytes: int = MAX_REPORT_BYTES,
        http_timeout: float = HTTP_TIMEOUT_SECONDS,
        query_systemd: bool = True,
    ) -> None:
        self._settings = settings
        self._opener = opener
        self._max_response_bytes = max_response_bytes
        self._max_run_download_bytes = max_run_download_bytes
        self._max_cache_bytes = max_cache_bytes
        self._max_report_bytes = max_report_bytes
        self._http_timeout = min(http_timeout, HTTP_TIMEOUT_SECONDS)
        self._query_systemd = query_systemd
        self._cache = DiskCveCache(settings.cve_cache_dir, max_bytes=max_cache_bytes)
        self._lock = threading.Lock()
        self._running = False
        self._started_at: str | None = None
        self._started_mono: float | None = None
        self._phase = "Idle"
        self._current_url: str | None = None
        self._current_activity: str | None = None
        self._active_visited: list[CveVisitedSource] = []
        self._trigger: CveScanTrigger = "manual"
        self._active_bytes = 0
        self._active_queries = 0
        self._active_ecosystems: list[str] = []
        self._active_packages = 0
        self._active_projects = 0
        self._last_report: CveResearcherStatusPayload | None = load_persisted_cve_report(
            settings, max_report_bytes=max_report_bytes
        )

    def get_advisory_count(self) -> int:
        """Return latest cached advisory count quickly without running a scan."""
        with self._lock:
            report = self._last_report
        if report is None:
            report = load_persisted_cve_report(
                self._settings, max_report_bytes=self._max_report_bytes
            )
            if report is not None:
                with self._lock:
                    self._last_report = report
        return report.severity_counts.total if report is not None else 0

    def list_active_runs(self) -> list[StandaloneAgentRun]:
        """Expose any live CVE researcher scan in HQ Overview's Standalone Agents strip."""
        with self._lock:
            if not self._running:
                return []
            started_at = self._started_at
            phase = self._phase
            pkgs = self._active_packages
            projs = self._active_projects
            trigger = self._trigger
        return [
            StandaloneAgentRun(
                run_id="cve-researcher:fleet",
                agent_type="cve_researcher",
                agent_label="CVE Researcher",
                project=f"fleet ({projs} projects)" if projs else "workspace",
                status="running",
                pid=None,
                started_at=started_at,
                source="cli" if trigger == "scheduled" else "ui",
                summary=f"{phase} · {pkgs} packages" if pkgs else phase,
            )
        ]

    def get_status(self) -> CveResearcherStatusPayload:
        """Return live running status or latest persisted CVE report with watchdog schedule."""
        schedule = collect_watchdog_schedule(self._settings, query_systemd=self._query_systemd)
        cache_bytes = self._cache.total_bytes()

        with self._lock:
            if self._running:
                elapsed = (
                    round(max(0.0, time.monotonic() - self._started_mono), 1)
                    if self._started_mono is not None
                    else 0.0
                )
                prev = self._last_report
                return CveResearcherStatusPayload(
                    status="running",
                    running=True,
                    trigger=self._trigger,
                    started_at=self._started_at,
                    finished_at=None,
                    last_scanned_at=prev.last_scanned_at if prev else None,
                    duration_seconds=elapsed,
                    phase=self._phase,
                    current_url=self._current_url,
                    current_activity=self._current_activity,
                    visited_sources=list(self._active_visited),
                    ecosystems_scanned=list(self._active_ecosystems),
                    packages_scanned=self._active_packages,
                    projects_scanned=self._active_projects,
                    queries_sent=self._active_queries,
                    bytes_downloaded=self._active_bytes,
                    max_run_download_bytes=self._max_run_download_bytes,
                    max_response_bytes=self._max_response_bytes,
                    cache_bytes=cache_bytes,
                    max_cache_bytes=self._max_cache_bytes,
                    report_bytes=prev.report_bytes if prev else 0,
                    max_report_bytes=self._max_report_bytes,
                    severity_counts=(
                        prev.severity_counts.model_copy() if prev else CveSeverityCounts()
                    ),
                    findings=list(prev.findings) if prev else [],
                    warnings=list(prev.warnings) if prev else [],
                    error=None,
                    schedule=schedule,
                    report_path=str(self._settings.cve_report_file.expanduser()),
                )

            report = self._last_report

        if report is None:
            loaded = load_persisted_cve_report(
                self._settings, max_report_bytes=self._max_report_bytes
            )
            if loaded is not None:
                with self._lock:
                    self._last_report = loaded
                report = loaded

        if report is None:
            return CveResearcherStatusPayload(
                status="idle",
                running=False,
                phase="Not scanned yet",
                max_run_download_bytes=self._max_run_download_bytes,
                max_response_bytes=self._max_response_bytes,
                cache_bytes=cache_bytes,
                max_cache_bytes=self._max_cache_bytes,
                max_report_bytes=self._max_report_bytes,
                schedule=schedule,
                report_path=str(self._settings.cve_report_file.expanduser()),
            )

        out = report.model_copy(deep=True)
        out.running = False
        out.cache_bytes = cache_bytes
        out.max_cache_bytes = self._max_cache_bytes
        out.max_run_download_bytes = self._max_run_download_bytes
        out.max_response_bytes = self._max_response_bytes
        out.max_report_bytes = self._max_report_bytes
        out.schedule = schedule
        return out

    def _begin_run_locked(self, trigger: CveScanTrigger) -> None:
        if self._running:
            raise CveResearcherError(409, "A supply-chain CVE scan is already running.")
        self._running = True
        self._started_at = _utc_iso()
        self._started_mono = time.monotonic()
        self._phase = "Inventorying workspace packages…"
        self._current_url = None
        self._current_activity = "Inventorying workspace manifests & lockfiles…"
        self._active_visited = []
        self._trigger = trigger
        self._active_bytes = 0
        self._active_queries = 0
        self._active_ecosystems = []
        self._active_packages = 0
        self._active_projects = 0

    def start_scan(
        self,
        *,
        trigger: CveScanTrigger = "manual",
        project: str | None = None,
        force_refresh: bool = False,
    ) -> CveResearcherStatusPayload:
        """Start a non-blocking background CVE scan (409 if one is already running)."""
        with self._lock:
            self._begin_run_locked(trigger)

        worker = threading.Thread(
            target=self._run_worker,
            kwargs={"trigger": trigger, "project": project, "force_refresh": force_refresh},
            daemon=True,
            name="nostromo-cve-researcher",
        )
        worker.start()
        return self.get_status()

    def run_scan_sync(
        self,
        *,
        trigger: CveScanTrigger = "manual",
        project: str | None = None,
        force_refresh: bool = False,
    ) -> CveResearcherStatusPayload:
        """Execute a complete CVE scan synchronously (for CLI watchdog & deterministic tests)."""
        with self._lock:
            self._begin_run_locked(trigger)
        return self._run_worker(trigger=trigger, project=project, force_refresh=force_refresh)

    def _update_phase(
        self,
        phase: str,
        *,
        current_url: str | None = None,
        current_activity: str | None = None,
        bytes_downloaded: int | None = None,
        queries_sent: int | None = None,
    ) -> None:
        safe_url = None
        if current_url is not None:
            sanitized = sanitize_https_url_no_query(current_url)
            safe_url = sanitized[0] if sanitized else None
        with self._lock:
            self._phase = phase
            self._current_url = safe_url
            self._current_activity = current_activity or phase
            if bytes_downloaded is not None:
                self._active_bytes = bytes_downloaded
            if queries_sent is not None:
                self._active_queries = queries_sent

    def _record_visited(
        self,
        raw_url: str,
        *,
        label: str,
        status_code: int | None = None,
        bytes_read: int = 0,
        duration_ms: int = 0,
        cache_hit: bool = False,
    ) -> None:
        sanitized = sanitize_https_url_no_query(raw_url)
        if sanitized is None:
            return
        clean_url, host = sanitized
        entry = CveVisitedSource(
            url=clean_url,
            label=label[:120],
            host=host,
            status_code=status_code,
            bytes_read=max(0, int(bytes_read)),
            duration_ms=max(0, int(duration_ms)),
            cache_hit=cache_hit,
            checked_at=_now_iso(),
        )
        with self._lock:
            self._active_visited.append(entry)
            if len(self._active_visited) > MAX_VISITED_SOURCES:
                self._active_visited = self._active_visited[-MAX_VISITED_SOURCES:]

    def _fetch_vuln_detail(
        self,
        vid: str,
        *,
        budget: RunDownloadBudget,
        force_refresh: bool,
        warnings: list[str],
    ) -> tuple[dict[str, Any], bool]:
        """Fetch vulnerability detail from disk cache or bounded HTTPS lookup."""
        web_url = OSV_WEB_URL_TEMPLATE.format(vuln_id=quote(vid, safe="._-"))
        if not force_refresh:
            cached = self._cache.get(vid)
            if cached is not None:
                self._record_visited(
                    web_url,
                    label=f"OSV.dev · {vid}",
                    status_code=200,
                    bytes_read=0,
                    duration_ms=0,
                    cache_hit=True,
                )
                return cached, True

        detail_url = OSV_VULN_URL_TEMPLATE.format(vuln_id=quote(vid, safe="._-"))
        try:
            fetched, status_code, bytes_read, duration_ms = bounded_http_json_detailed(
                detail_url,
                method="GET",
                budget=budget,
                timeout=self._http_timeout,
                opener=self._opener,
            )
            self._record_visited(
                web_url,
                label=f"OSV.dev · {vid}",
                status_code=status_code,
                bytes_read=bytes_read,
                duration_ms=duration_ms,
                cache_hit=False,
            )
            if isinstance(fetched, dict):
                self._cache.put(vid, fetched)
                return fetched, False
        except (OversizedResponseError, DownloadBudgetError) as cap_exc:
            warnings.append(f"Stopped enriching {vid}: {cap_exc}")
            self._record_visited(
                web_url,
                label=f"OSV.dev · {vid} (cap)",
                status_code=None,
                bytes_read=0,
                duration_ms=0,
                cache_hit=False,
            )
            return {"id": vid, "summary": f"Advisory {vid} (details truncated by cap)"}, False
        except CveHttpError as http_exc:
            warnings.append(f"Could not enrich {vid}: {http_exc}")
            self._record_visited(
                web_url,
                label=f"OSV.dev · {vid} (err)",
                status_code=None,
                bytes_read=0,
                duration_ms=0,
                cache_hit=False,
            )
            return {"id": vid, "summary": f"Advisory {vid}"}, False

        return {"id": vid}, False

    def _build_query_slots(self, deps: Any) -> list[_QuerySlot]:
        slots: list[_QuerySlot] = []
        seen_keys: set[tuple[str, str, str]] = set()
        for pkg in deps.packages:
            for ver in pkg.versions:
                q = build_osv_query(pkg, ver)
                if q is None:
                    continue
                dedup_key = (pkg.ecosystem, pkg.normalized_name, ver)
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                slots.append(_QuerySlot(pkg=pkg, version=ver, query=q))
        return slots

    def _query_osv_batches(
        self,
        slots: list[_QuerySlot],
        *,
        budget: RunDownloadBudget,
        counters: _RunCounters,
    ) -> dict[str, list[_QuerySlot]]:
        matched_vulns: dict[str, list[_QuerySlot]] = defaultdict(list)
        for idx in range(0, len(slots), OSV_BATCH_SIZE):
            batch = slots[idx : idx + OSV_BATCH_SIZE]
            batch_ecos = sorted({s.pkg.ecosystem for s in batch})
            eco_tag = ", ".join(batch_ecos[:3]) + ("…" if len(batch_ecos) > 3 else "")
            activity = f"Querying OSV.dev batch API ({eco_tag} · {len(batch)} pkgs)"
            self._update_phase(
                f"Querying OSV.dev ({idx + len(batch)}/{len(slots)} package versions)…",
                current_url=OSV_QUERYBATCH_URL,
                current_activity=activity,
                bytes_downloaded=budget.bytes_downloaded,
                queries_sent=counters.queries_sent,
            )
            resp, status_code, bytes_read, duration_ms = bounded_http_json_detailed(
                OSV_QUERYBATCH_URL,
                method="POST",
                body={"queries": [s.query for s in batch]},
                budget=budget,
                timeout=self._http_timeout,
                opener=self._opener,
            )
            self._record_visited(
                OSV_QUERYBATCH_URL,
                label=f"OSV.dev Batch ({eco_tag} · {len(batch)} pkgs)",
                status_code=status_code,
                bytes_read=bytes_read,
                duration_ms=duration_ms,
                cache_hit=False,
            )
            counters.queries_sent += len(batch)
            results = resp.get("results") if isinstance(resp, dict) else []
            if not isinstance(results, list):
                continue
            for slot, entry in zip(batch, results, strict=False):
                if not isinstance(entry, dict):
                    continue
                for v in entry.get("vulns") or []:
                    if isinstance(v, dict) and v.get("id"):
                        vid = str(v["id"]).strip()
                        if vid and VULN_ID_SAFE_RE.match(vid):
                            matched_vulns[vid].append(slot)
        return matched_vulns

    def _enrich_advisories(
        self,
        vuln_ids: list[str],
        matched_vulns: dict[str, list[_QuerySlot]],
        *,
        budget: RunDownloadBudget,
        counters: _RunCounters,
        force_refresh: bool,
        warnings: list[str],
        prior_alerted: set[str],
        fetched_at: str,
    ) -> list[CveFinding]:
        findings: list[CveFinding] = []
        for pos, vid in enumerate(vuln_ids, start=1):
            web_url = OSV_WEB_URL_TEMPLATE.format(vuln_id=quote(vid, safe="._-"))
            self._update_phase(
                f"Enriching advisories ({pos}/{len(vuln_ids)})…",
                current_url=web_url,
                current_activity=f"Reading advisory details for {vid} ({pos}/{len(vuln_ids)})",
                bytes_downloaded=budget.bytes_downloaded,
                queries_sent=counters.queries_sent,
            )
            detail, was_hit = self._fetch_vuln_detail(
                vid,
                budget=budget,
                force_refresh=force_refresh,
                warnings=warnings,
            )
            if was_hit:
                counters.cache_hits += 1

            aliases = [
                str(a).strip()
                for a in (detail.get("aliases") or [])
                if isinstance(a, str) and a.strip()
            ]
            severity, cvss_score = extract_severity(detail)
            citations = build_finding_citations(
                detail, vuln_id=vid, aliases=aliases, fetched_at=fetched_at
            )

            by_pkg: dict[tuple[DependencyEcosystem, str], list[_QuerySlot]] = defaultdict(list)
            for slot in matched_vulns[vid]:
                by_pkg[(slot.pkg.ecosystem, slot.pkg.normalized_name)].append(slot)

            for (eco, norm_name), pkg_slots in by_pkg.items():
                display_pkg = pkg_slots[0].pkg.name
                installed_vers = sorted({s.version for s in pkg_slots})
                proj_set: set[str] = set()
                manifest_set: set[str] = set()
                for s in pkg_slots:
                    for occ in s.pkg.project_versions:
                        if occ.version == s.version:
                            proj_set.add(occ.project)
                            manifest_set.add(occ.manifest)
                    if not proj_set:
                        proj_set.update(s.pkg.projects)
                        manifest_set.update(s.pkg.manifests)

                fixed_ver = extract_fixed_version(detail, package_name=display_pkg, ecosystem=eco)
                summary_text = str(detail.get("summary") or "").strip()
                details_text = str(detail.get("details") or "").strip()
                if not summary_text and details_text:
                    summary_text = details_text.splitlines()[0][:200]
                if not summary_text:
                    summary_text = f"Security advisory {vid} affecting {display_pkg}"

                findings.append(
                    CveFinding(
                        id=vid,
                        aliases=aliases,
                        ecosystem=eco,
                        package=display_pkg,
                        normalized_name=norm_name,
                        installed_versions=installed_vers,
                        fixed_version=fixed_ver,
                        severity=severity,
                        cvss_score=cvss_score,
                        summary=summary_text[:240],
                        details=details_text[:600],
                        projects=sorted(proj_set),
                        manifests=sorted(manifest_set),
                        sources=citations,
                        published_at=(
                            str(detail["published"]) if detail.get("published") else None
                        ),
                        modified_at=(str(detail["modified"]) if detail.get("modified") else None),
                        is_new=vid not in prior_alerted,
                    )
                )
        return findings

    def _run_worker(
        self,
        *,
        trigger: CveScanTrigger,
        project: str | None,
        force_refresh: bool,
    ) -> CveResearcherStatusPayload:
        started_iso = _now_iso()
        started_mono = time.monotonic()
        budget = RunDownloadBudget(
            max_run_bytes=self._max_run_download_bytes,
            max_response_bytes=self._max_response_bytes,
        )
        warnings: list[str] = []
        counters = _RunCounters()
        ecosystems_scanned: list[str] = []
        packages_scanned = 0
        projects_scanned = 0

        try:
            deps = collect_dependencies(self._settings, project=project)
            if deps.status != "ok":
                raise CveResearcherError(503, deps.error or "Unable to collect workspace SBOM.")

            projects_scanned = deps.summary.projects_scanned
            ecosystems_scanned = [eco for eco, cnt in deps.summary.ecosystems.items() if cnt > 0]
            slots = self._build_query_slots(deps)
            packages_scanned = len(deps.packages)
            with self._lock:
                self._active_ecosystems = list(ecosystems_scanned)
                self._active_packages = packages_scanned
                self._active_projects = projects_scanned

            matched_vulns = self._query_osv_batches(slots, budget=budget, counters=counters)

            vuln_ids = sorted(matched_vulns.keys())
            if len(vuln_ids) > MAX_VULN_DETAIL_LOOKUPS:
                warnings.append(
                    f"Capped advisory lookups to {MAX_VULN_DETAIL_LOOKUPS} of {len(vuln_ids)} IDs."
                )
                vuln_ids = vuln_ids[:MAX_VULN_DETAIL_LOOKUPS]

            fetched_at = _now_iso()
            prior_alerted = load_alerted_cve_ids(self._settings)
            findings = self._enrich_advisories(
                vuln_ids,
                matched_vulns,
                budget=budget,
                counters=counters,
                force_refresh=force_refresh,
                warnings=warnings,
                prior_alerted=prior_alerted,
                fetched_at=fetched_at,
            )

            findings.sort(
                key=lambda item: (
                    SEVERITY_RANK.get(item.severity, 9),
                    item.package.lower(),
                    item.id,
                )
            )
            if findings:
                save_alerted_cve_ids(self._settings, prior_alerted | {f.id for f in findings})

            finished_iso = _now_iso()
            duration = round(max(0.0, time.monotonic() - started_mono), 2)
            sev_counts = count_severities(findings)
            schedule = collect_watchdog_schedule(self._settings, query_systemd=self._query_systemd)
            with self._lock:
                visited_snapshot = list(self._active_visited[-MAX_VISITED_SOURCES:])
            report = CveResearcherStatusPayload(
                status="ok",
                running=False,
                trigger=trigger,
                started_at=started_iso,
                finished_at=finished_iso,
                last_scanned_at=finished_iso,
                duration_seconds=duration,
                phase=(
                    f"Completed · {sev_counts.total} advisories"
                    if sev_counts.total > 0
                    else "Clean · 0 advisories"
                ),
                current_url=None,
                current_activity=None,
                visited_sources=visited_snapshot,
                ecosystems_scanned=ecosystems_scanned,
                packages_scanned=packages_scanned,
                projects_scanned=projects_scanned,
                queries_sent=counters.queries_sent,
                cache_hits=counters.cache_hits,
                bytes_downloaded=budget.bytes_downloaded,
                max_run_download_bytes=self._max_run_download_bytes,
                max_response_bytes=self._max_response_bytes,
                cache_bytes=self._cache.total_bytes(),
                max_cache_bytes=self._max_cache_bytes,
                max_report_bytes=self._max_report_bytes,
                severity_counts=sev_counts,
                findings=findings,
                warnings=warnings[:30],
                error=None,
                schedule=schedule,
                report_path=str(self._settings.cve_report_file.expanduser()),
            )
            report.report_bytes = persist_cve_report(
                self._settings, report, max_report_bytes=self._max_report_bytes
            )
            with self._lock:
                self._last_report = report
                self._running = False
                self._phase = report.phase
                self._current_url = None
                self._current_activity = None
            return report
        except Exception as exc:
            err_msg = exc.detail if isinstance(exc, CveResearcherError) else str(exc)
            logger.warning("CVE Researcher scan failed: %s", err_msg)
            finished_iso = _now_iso()
            duration = round(max(0.0, time.monotonic() - started_mono), 2)
            schedule = collect_watchdog_schedule(self._settings, query_systemd=self._query_systemd)
            prev = self._last_report
            with self._lock:
                visited_snapshot = list(self._active_visited[-MAX_VISITED_SOURCES:])
            err_report = CveResearcherStatusPayload(
                status="error",
                running=False,
                trigger=trigger,
                started_at=started_iso,
                finished_at=finished_iso,
                last_scanned_at=prev.last_scanned_at if prev else None,
                duration_seconds=duration,
                phase="Scan failed",
                current_url=None,
                current_activity=None,
                visited_sources=visited_snapshot,
                ecosystems_scanned=ecosystems_scanned,
                packages_scanned=packages_scanned,
                projects_scanned=projects_scanned,
                queries_sent=counters.queries_sent,
                cache_hits=counters.cache_hits,
                bytes_downloaded=budget.bytes_downloaded,
                max_run_download_bytes=self._max_run_download_bytes,
                max_response_bytes=self._max_response_bytes,
                cache_bytes=self._cache.total_bytes(),
                max_cache_bytes=self._max_cache_bytes,
                report_bytes=prev.report_bytes if prev else 0,
                max_report_bytes=self._max_report_bytes,
                severity_counts=prev.severity_counts.model_copy() if prev else CveSeverityCounts(),
                findings=list(prev.findings) if prev else [],
                warnings=warnings[:30],
                error=err_msg[:300],
                schedule=schedule,
                report_path=str(self._settings.cve_report_file.expanduser()),
            )
            with self._lock:
                self._last_report = err_report
                self._running = False
                self._phase = "Scan failed"
                self._current_url = None
                self._current_activity = None
            return err_report

    def create_tickets(
        self,
        *,
        finding_ids: list[str] | None = None,
        project: str | None = None,
        overnight: bool = False,
    ) -> CveTicketCreateResponse:
        """Create deduplicated [Security][CVE] upgrade tickets from latest findings."""
        status = self.get_status()
        if not status.findings:
            return CveTicketCreateResponse()
        result = create_cve_upgrade_tickets(
            self._settings,
            status.findings,
            finding_ids=finding_ids,
            project_filter=project,
            overnight=overnight,
        )
        with self._lock:
            if self._last_report is not None:
                ticket_by_finding = {
                    it.finding_id: it.ticket_id for it in result.items if it.ticket_id
                }
                for finding in self._last_report.findings:
                    if finding.id in ticket_by_finding:
                        finding.ticket_id = ticket_by_finding[finding.id]
                persist_cve_report(
                    self._settings,
                    self._last_report,
                    max_report_bytes=self._max_report_bytes,
                )
        return result

    def update_schedule(self, update: CveWatchdogUpdateRequest) -> CveWatchdogSchedule:
        """Update watchdog cadence/overnight/enabled state."""
        return update_watchdog_schedule(self._settings, update, query_systemd=self._query_systemd)
