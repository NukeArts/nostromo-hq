"""CLI entrypoint for scheduled & on-demand Supply-Chain CVE Watchdog (TKT-0143)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Any
from urllib.error import URLError
from urllib.request import Request

from nostromo_hq.collectors.cve_http import (
    HTTP_TIMEOUT_SECONDS,
    safe_https_urlopen,
    sanitize_https_url,
)
from nostromo_hq.collectors.cve_researcher import CveResearcherManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.cve_researcher import CveFinding, CveResearcherStatusPayload

logger = logging.getLogger(__name__)

_ACTIONABLE_SEVERITIES = frozenset({"critical", "high", "medium"})


def _resolve_ntfy_url() -> str | None:
    """Resolve optional HTTPS ntfy endpoint from environment (never hard-coded)."""
    explicit = (os.environ.get("NOSTROMO_NTFY_URL") or "").strip()
    if explicit:
        sanitized = sanitize_https_url(explicit)
        return sanitized[0] if sanitized else None
    topic = (os.environ.get("NOSTROMO_NTFY_TOPIC") or os.environ.get("NTFY_TOPIC") or "").strip()
    server = (os.environ.get("NOSTROMO_NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    if topic:
        sanitized = sanitize_https_url(f"{server}/{topic}")
        return sanitized[0] if sanitized else None
    return None


def send_ntfy_cve_alert(
    report: CveResearcherStatusPayload,
    new_actionable: list[CveFinding],
    *,
    ntfy_url: str | None = None,
    opener: Any = None,
) -> bool:
    """Push a concise ntfy alert when new Critical/High/Medium CVEs affect pinned deps."""
    if not new_actionable:
        return False
    target = ntfy_url if ntfy_url is not None else _resolve_ntfy_url()
    if not target or sanitize_https_url(target) is None:
        logger.info(
            "Skipping ntfy alert (%d new CVEs): NOSTROMO_NTFY_URL/NTFY_TOPIC not configured.",
            len(new_actionable),
        )
        return False

    crit = sum(1 for f in new_actionable if f.severity == "critical")
    high = sum(1 for f in new_actionable if f.severity == "high")
    med = sum(1 for f in new_actionable if f.severity == "medium")
    priority = "urgent" if crit > 0 else ("high" if high > 0 else "default")

    lines = [
        f"New supply-chain advisories: {len(new_actionable)} "
        f"(Critical {crit}, High {high}, Medium {med})",
    ]
    for f in new_actionable[:6]:
        fix = f" -> {f.fixed_version}" if f.fixed_version else ""
        projs = ", ".join(f.projects[:3])
        lines.append(f"- [{f.severity.upper()}] {f.id}: {f.package}{fix} ({projs})")
    if len(new_actionable) > 6:
        lines.append(f"... +{len(new_actionable) - 6} more in HQ External Libraries")

    body = "\n".join(lines).encode("utf-8")
    req = Request(
        target,
        data=body,
        headers={
            "Title": "Nostromo Supply-Chain CVE Alert",
            "Priority": priority,
            "Tags": "shield,warning",
            "Content-Type": "text/plain; charset=utf-8",
        },
        method="POST",
    )
    open_fn = opener or safe_https_urlopen
    try:
        with open_fn(req, timeout=min(HTTP_TIMEOUT_SECONDS, 10.0)):
            return True
    except (URLError, TimeoutError, OSError) as exc:
        logger.warning("Failed to send ntfy CVE alert: %s", exc)
        return False


def run_cli(
    argv: list[str] | None = None,
    *,
    settings: DashboardSettings | None = None,
    opener: Any = None,
) -> int:
    """Run one bounded supply-chain CVE watchdog pass and exit cleanly."""
    parser = argparse.ArgumentParser(
        prog="nostromo-hq-cve-watch",
        description="Run a bounded polyglot supply-chain CVE & advisory scan for workspaces.",
    )
    parser.add_argument(
        "--trigger",
        choices=("scheduled", "manual", "chain"),
        default="scheduled",
        help="Scan trigger tag recorded in cve-report.json",
    )
    parser.add_argument(
        "--project",
        default=None,
        help="Optional single workspace project name to scan",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Bypass disk CVE detail cache for this run",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        help="Send ntfy push notification only when NEW Critical/High/Medium CVEs are found",
    )
    parser.add_argument(
        "--auto-ticket",
        action="store_true",
        help="Auto-create deduplicated Overnight upgrade tickets for NEW Critical/High CVEs",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Print compact scan summary JSON to stdout",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    resolved = settings or DashboardSettings.from_env()
    manager = CveResearcherManager(resolved, opener=opener)
    report = manager.run_scan_sync(
        trigger=args.trigger,
        project=args.project,
        force_refresh=args.force_refresh,
    )

    new_actionable = [
        f for f in report.findings if f.is_new and f.severity in _ACTIONABLE_SEVERITIES
    ]
    notified = False
    tickets_created = 0

    if report.status == "ok":
        if args.auto_ticket:
            high_crit_ids = [f.id for f in new_actionable if f.severity in {"critical", "high"}]
            if high_crit_ids:
                tkt_res = manager.create_tickets(
                    finding_ids=high_crit_ids,
                    project=args.project,
                    overnight=True,
                )
                tickets_created = tkt_res.created_count
        if args.notify and new_actionable:
            notified = send_ntfy_cve_alert(report, new_actionable, opener=opener)

    if args.emit_json:
        summary = {
            "status": report.status,
            "packages_scanned": report.packages_scanned,
            "projects_scanned": report.projects_scanned,
            "ecosystems_scanned": report.ecosystems_scanned,
            "total_findings": report.severity_counts.total,
            "new_actionable": len(new_actionable),
            "bytes_downloaded": report.bytes_downloaded,
            "cache_bytes": report.cache_bytes,
            "report_path": report.report_path,
            "notified": notified,
            "tickets_created": tickets_created,
            "error": report.error,
        }
        print(json.dumps(summary))
    else:
        logger.info(
            "CVE watch finished (%s): %d pkgs / %d projects, %d findings (%d new), %d B.",
            report.status,
            report.packages_scanned,
            report.projects_scanned,
            report.severity_counts.total,
            len(new_actionable),
            report.bytes_downloaded,
        )

    return 0 if report.status == "ok" else 1


def main() -> None:
    sys.exit(run_cli())


if __name__ == "__main__":
    main()
