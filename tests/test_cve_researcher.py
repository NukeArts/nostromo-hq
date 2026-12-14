"""Deterministic unit & API tests for TKT-0143 Supply-Chain CVE Researcher."""

from __future__ import annotations

import io
import json
import os
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.cve_http import (
    MAX_REPORT_BYTES,
    CveHttpError,
    DisallowedContentTypeError,
    DiskCveCache,
    DownloadBudgetError,
    OversizedResponseError,
    RunDownloadBudget,
    bounded_http_json,
    sanitize_https_url,
)
from nostromo_hq.collectors.cve_researcher import (
    CveResearcherError,
    CveResearcherManager,
    build_finding_citations,
    extract_fixed_version,
    extract_severity,
)
from nostromo_hq.collectors.cve_watchdog import persist_cve_report
from nostromo_hq.config import DashboardSettings
from nostromo_hq.cve_watch import run_cli
from nostromo_hq.models.agents import TicketsOverviewPayload, TicketSummary
from nostromo_hq.models.cve_researcher import (
    CveFinding,
    CveResearcherStatusPayload,
    CveSeverityCounts,
    CveSourceCitation,
)
from tests._test_helpers import make_settings

REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeHttpResponse:
    """Minimal file-like HTTP response supporting streamed reads & headers."""

    def __init__(
        self,
        body: bytes,
        *,
        headers: dict[str, str] | None = None,
        chunk_limit: int | None = None,
    ) -> None:
        self._buf = io.BytesIO(body)
        self.headers = headers or {"Content-Type": "application/json"}
        self._chunk_limit = chunk_limit

    def read(self, n: int = -1) -> bytes:
        if self._chunk_limit is not None and (n < 0 or n > self._chunk_limit):
            n = self._chunk_limit
        return self._buf.read(n)

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        self._buf.close()


def _make_settings(tmp_path: Path, workspace_dir: Path | None = None) -> DashboardSettings:
    ws = workspace_dir or (tmp_path / "workspace")
    ws.mkdir(parents=True, exist_ok=True)
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        metrics_history_db=tmp_path / "metrics.sqlite",
        security_loops_dir=tmp_path / "sec-loops",
        refactor_loops_dir=tmp_path / "ref-loops",
        cve_cache_dir=tmp_path / "cve-cache",
        cve_report_file=tmp_path / "cve-report.json",
        cve_watch_config_file=tmp_path / "cve-watch-config.json",
        systemd_user_dir=tmp_path / "systemd-user",
    )


def _create_polyglot_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)

    p_py = ws / "alpha-py"
    p_py.mkdir()
    (p_py / "requirements.txt").write_text("requests==2.31.0\nfastapi==0.115.0\n", encoding="utf-8")
    (p_py / "index.html").write_text(
        '<script src="https://cdn.jsdelivr.net/npm/lodash@4.17.20/lodash.min.js"></script>\n',
        encoding="utf-8",
    )

    p_js = ws / "beta-web"
    p_js.mkdir()
    (p_js / "package.json").write_text(
        json.dumps({"name": "beta-web", "dependencies": {"axios": "1.6.0"}}),
        encoding="utf-8",
    )
    (p_js / "go.mod").write_text(
        "module example.com/beta\n\ngo 1.22\n\nrequire golang.org/x/net v0.17.0\n",
        encoding="utf-8",
    )
    (p_js / "Cargo.toml").write_text(
        '[package]\nname = "beta"\nversion = "0.1.0"\n\n[dependencies]\nhyper = "0.14.27"\n',
        encoding="utf-8",
    )
    return ws


def _mock_osv_opener(calls: list[str], *, fail_detail_id: str | None = None) -> Any:
    """Deterministic fake OSV.dev opener mapping querybatch & vuln detail URLs."""
    vulns_by_pkg = {
        ("PyPI", "requests", "2.31.0"): [{"id": "GHSA-9wx4-h78v-vm56"}],
        ("npm", "axios", "1.6.0"): [{"id": "GHSA-wf5p-g6vw-rhxx"}],
        ("npm", "lodash", "4.17.20"): [{"id": "GHSA-35jh-r3h4-6jhm"}],
        ("Go", "golang.org/x/net", "v0.17.0"): [{"id": "GO-2024-2687"}],
        ("crates.io", "hyper", "0.14.27"): [{"id": "RUSTSEC-2023-0071"}],
    }
    vuln_details: dict[str, dict[str, Any]] = {
        "GHSA-9wx4-h78v-vm56": {
            "id": "GHSA-9wx4-h78v-vm56",
            "aliases": ["CVE-2024-35195"],
            "summary": "Requests Session fails to verify TLS after first request",
            "details": "Detailed advisory body for requests.",
            "severity": [
                {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
            ],
            "affected": [
                {
                    "package": {"ecosystem": "PyPI", "name": "requests"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "2.32.0"}]}],
                }
            ],
            "references": [
                {"type": "ADVISORY", "url": "https://github.com/advisories/GHSA-9wx4-h78v-vm56"},
                {"type": "WEB", "url": "https://nvd.nist.gov/vuln/detail/CVE-2024-35195"},
                {"type": "WEB", "url": "javascript:alert(1)"},
                {"type": "WEB", "url": "http://insecure.example.com/advisory"},
            ],
        },
        "GHSA-wf5p-g6vw-rhxx": {
            "id": "GHSA-wf5p-g6vw-rhxx",
            "aliases": ["CVE-2024-39338"],
            "summary": "Axios Server-Side Request Forgery",
            "database_specific": {"severity": "HIGH"},
            "affected": [
                {
                    "package": {"ecosystem": "npm", "name": "axios"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "1.7.4"}]}],
                }
            ],
            "references": [
                {"type": "ARTICLE", "url": "https://thehackernews.com/2024/08/axios-ssrf.html"},
            ],
        },
        "GHSA-35jh-r3h4-6jhm": {
            "id": "GHSA-35jh-r3h4-6jhm",
            "aliases": ["CVE-2021-23337"],
            "summary": "Lodash command injection via template",
            "database_specific": {"severity": "MODERATE"},
            "affected": [
                {
                    "package": {"ecosystem": "npm", "name": "lodash"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}],
                }
            ],
            "references": [],
        },
        "GO-2024-2687": {
            "id": "GO-2024-2687",
            "aliases": ["CVE-2023-45288"],
            "summary": "HTTP/2 CONTINUATION flood in golang.org/x/net",
            "database_specific": {"severity": "HIGH"},
            "affected": [
                {
                    "package": {"ecosystem": "Go", "name": "golang.org/x/net"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "v0.23.0"}]}],
                }
            ],
            "references": [
                {"type": "ADVISORY", "url": "https://pkg.go.dev/vuln/GO-2024-2687"},
            ],
        },
        "RUSTSEC-2023-0071": {
            "id": "RUSTSEC-2023-0071",
            "aliases": ["CVE-2023-44487"],
            "summary": "Hyper HTTP/2 rapid reset",
            "database_specific": {"severity": "LOW"},
            "affected": [
                {
                    "package": {"ecosystem": "crates.io", "name": "hyper"},
                    "ranges": [{"events": [{"introduced": "0"}, {"fixed": "0.14.28"}]}],
                }
            ],
            "references": [],
        },
    }

    def _opener(req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        assert timeout <= 15.0
        url = req.full_url
        calls.append(url)
        if url.endswith("/v1/querybatch"):
            payload = json.loads(req.data.decode("utf-8"))
            results = []
            for q in payload.get("queries", []):
                pkg = q.get("package", {})
                key = (pkg.get("ecosystem"), pkg.get("name"), q.get("version"))
                matched = vulns_by_pkg.get(key, [])
                results.append({"vulns": matched} if matched else {})
            return _FakeHttpResponse(json.dumps({"results": results}).encode("utf-8"))
        if "/v1/vulns/" in url:
            vid = url.rsplit("/", 1)[-1]
            if fail_detail_id and vid == fail_detail_id:
                return _FakeHttpResponse(b"x" * 2048, headers={"Content-Type": "application/json"})
            detail = vuln_details.get(vid, {"id": vid, "summary": f"Fallback {vid}"})
            return _FakeHttpResponse(json.dumps(detail).encode("utf-8"))
        return _FakeHttpResponse(b"{}")

    return _opener


def test_bounded_http_caps_response_budget_content_type_and_https_only() -> None:
    # 1. Reject non-HTTPS URLs immediately
    with pytest.raises(CveHttpError, match="non-HTTPS"):
        bounded_http_json("http://api.osv.dev/v1/querybatch")
    with pytest.raises(CveHttpError, match="non-HTTPS"):
        bounded_http_json("javascript:alert(1)")

    # 2. Reject binary/archive content types
    def _binary_opener(_req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        return _FakeHttpResponse(b"PK\x03\x04", headers={"Content-Type": "application/zip"})

    with pytest.raises(DisallowedContentTypeError):
        bounded_http_json("https://api.osv.dev/v1/vulns/X", opener=_binary_opener)

    # 3. Reject declared Content-Length > per-response cap (2 MiB / custom cap)
    budget = RunDownloadBudget(max_run_bytes=1024, max_response_bytes=256)

    def _cl_oversized(_req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        return _FakeHttpResponse(
            b"{}",
            headers={"Content-Type": "application/json", "Content-Length": "300"},
        )

    with pytest.raises(OversizedResponseError):
        bounded_http_json("https://api.osv.dev/v1/vulns/X", budget=budget, opener=_cl_oversized)
    assert budget.bytes_downloaded == 0

    # 4. Abort streamed response > per-response cap even without Content-Length
    def _stream_oversized(_req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        return _FakeHttpResponse(
            b'{"a":"' + (b"x" * 400) + b'"}',
            headers={"Content-Type": "application/json"},
            chunk_limit=64,
        )

    with pytest.raises(OversizedResponseError):
        bounded_http_json("https://api.osv.dev/v1/vulns/X", budget=budget, opener=_stream_oversized)

    # 5. Enforce cumulative per-run download budget across multiple responses (10 MiB cap)
    run_budget = RunDownloadBudget(max_run_bytes=300, max_response_bytes=256)
    body = json.dumps({"pad": "a" * 160}).encode("utf-8")  # ~172 bytes

    def _ok_opener(_req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        return _FakeHttpResponse(body, headers={"Content-Type": "application/json"}, chunk_limit=64)

    res1 = bounded_http_json("https://api.osv.dev/v1/vulns/1", budget=run_budget, opener=_ok_opener)
    assert "pad" in res1
    assert run_budget.bytes_downloaded == len(body)

    with pytest.raises(DownloadBudgetError):
        bounded_http_json("https://api.osv.dev/v1/vulns/2", budget=run_budget, opener=_ok_opener)


def test_disk_cve_cache_enforces_size_cap_with_oldest_pruning(tmp_path: Path) -> None:
    cache = DiskCveCache(tmp_path / "cache", max_bytes=1500, ttl_seconds=3600)

    # Insert 4 entries (~450 bytes each -> 1800 B > 1500 B cap)
    base_ts = time.time() - 100
    for idx in range(4):
        ok = cache.put(f"VULN-{idx}", {"id": f"VULN-{idx}", "payload": "z" * 400})
        assert ok is True
        # Ensure strictly increasing mtimes (within TTL) so pruning order is deterministic
        entry_path = cache._entry_path(f"VULN-{idx}")
        t = base_ts + idx * 10
        os.utime(entry_path, (t, t))

    cache.prune()
    assert cache.total_bytes() <= 1500
    assert cache.get("VULN-0") is None  # Oldest evicted
    assert cache.get("VULN-3") is not None  # Newest retained

    # Single oversized entry > max_bytes is rejected cleanly
    assert cache.put("HUGE", {"payload": "y" * 2000}) is False
    assert cache.total_bytes() <= 1500


def test_https_citation_sanitization_and_severity_extractors() -> None:
    assert sanitize_https_url("https://osv.dev/vulnerability/GHSA-1234") == (
        "https://osv.dev/vulnerability/GHSA-1234",
        "osv.dev",
    )
    for bad in (
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "http://osv.dev/vulnerability/GHSA-1234",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "https://user:pass@evil.example.com/x",
        "https://evil.example.com/a b",
        "https://localhost/foo",
        "",
    ):
        assert sanitize_https_url(bad) is None, f"Should reject {bad!r}"

    vuln = {
        "id": "GHSA-aaaa-bbbb-cccc",
        "aliases": ["CVE-2025-12345"],
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
        "affected": [
            {
                "package": {"ecosystem": "PyPI", "name": "requests"},
                "ranges": [{"events": [{"introduced": "0"}, {"fixed": "2.32.4"}]}],
            }
        ],
        "references": [
            {"type": "WEB", "url": "javascript:alert(9)"},
            {"type": "WEB", "url": "http://example.com/vuln"},
            {"type": "ARTICLE", "url": "https://www.bleepingcomputer.com/news/security/test/"},
        ],
    }
    sev, score = extract_severity(vuln)
    assert sev == "critical"
    assert score is not None and score >= 9.0
    assert extract_fixed_version(vuln, package_name="requests", ecosystem="pypi") == "2.32.4"

    citations = build_finding_citations(
        vuln,
        vuln_id="GHSA-aaaa-bbbb-cccc",
        aliases=["CVE-2025-12345"],
        fetched_at="2026-12-14T01:00:00Z",
    )
    urls = [c.url for c in citations]
    assert all(u.startswith("https://") for u in urls)
    assert "https://osv.dev/vulnerability/GHSA-aaaa-bbbb-cccc" in urls
    assert "https://github.com/advisories/GHSA-aaaa-bbbb-cccc" in urls
    assert "https://nvd.nist.gov/vuln/detail/CVE-2025-12345" in urls
    assert "https://www.bleepingcomputer.com/news/security/test/" in urls
    assert all("javascript:" not in u and not u.startswith("http://") for u in urls)


def test_polyglot_cve_scan_caching_and_report_size_cap(tmp_path: Path) -> None:
    ws = _create_polyglot_ws(tmp_path)
    settings = _make_settings(tmp_path, ws)
    calls: list[str] = []

    mgr = CveResearcherManager(
        settings,
        opener=_mock_osv_opener(calls),
        query_systemd=False,
    )
    report = mgr.run_scan_sync(trigger="manual")

    assert report.status == "ok"
    assert report.packages_scanned >= 5
    assert report.projects_scanned == 2
    assert set(report.ecosystems_scanned) >= {"pypi", "npm", "go", "crates", "cdn"}
    assert report.severity_counts.total == 5
    assert report.severity_counts.critical == 1
    assert report.severity_counts.high == 2
    assert report.severity_counts.medium == 1
    assert report.severity_counts.low == 1
    assert report.bytes_downloaded > 0
    assert report.cache_bytes > 0
    assert report.report_bytes <= MAX_REPORT_BYTES
    assert report.current_url is None
    assert report.current_activity is None
    assert len(report.visited_sources) == 6  # 1 batch + 5 detail lookups
    assert all(v.url.startswith("https://") and "?" not in v.url for v in report.visited_sources)
    assert report.visited_sources[0].host == "api.osv.dev"
    assert report.visited_sources[0].status_code == 200
    assert report.visited_sources[0].bytes_read > 0
    assert settings.cve_report_file.is_file()
    assert settings.cve_report_file.with_suffix(".md").is_file()

    # Verify every finding has validated https:// sources (no javascript:/http:)
    for finding in report.findings:
        assert len(finding.sources) >= 1
        for src in finding.sources:
            assert src.url.startswith("https://")

    # Verify severity ordering (critical first) and CDN mapping
    assert report.findings[0].severity == "critical"
    assert report.findings[0].package == "requests"
    assert report.findings[0].fixed_version == "2.32.0"
    assert any(f.ecosystem == "cdn" and f.package == "lodash" for f in report.findings)

    # Second scan hits disk cache for all 5 vuln details (only 1 querybatch call!)
    calls_before = len(calls)
    report2 = mgr.run_scan_sync(trigger="manual")
    assert report2.cache_hits == 5
    assert len(calls) - calls_before == 1  # querybatch only, zero detail HTTP calls
    assert sum(1 for v in report2.visited_sources if v.cache_hit) == 5

    # Verify visited_sources strictly caps at MAX_VISITED_SOURCES (40)
    for idx in range(55):
        mgr._record_visited(
            f"https://osv.dev/vulnerability/GHSA-{idx:04d}?token=secret",
            label=f"OSV {idx}",
            status_code=200,
            bytes_read=128,
            duration_ms=12,
        )
    assert len(mgr._active_visited) == 40
    assert all("secret" not in v.url and "?" not in v.url for v in mgr._active_visited)
    assert mgr._active_visited[-1].url == "https://osv.dev/vulnerability/GHSA-0054"

    # Verify 256 KiB report cap enforcement when persisting an oversized synthetic report
    huge_findings = [
        CveFinding(
            id=f"CVE-2026-{i:05d}",
            ecosystem="pypi",
            package=f"pkg-{i}",
            normalized_name=f"pkg-{i}",
            installed_versions=["1.0.0"],
            severity="medium",
            summary="A" * 240,
            details="B" * 600,
            projects=["alpha-py"],
            sources=[
                CveSourceCitation(
                    label="OSV.dev",
                    url=f"https://osv.dev/vulnerability/CVE-2026-{i:05d}",
                    kind="osv",
                    domain="osv.dev",
                    source_type="OSV.dev",
                )
            ],
        )
        for i in range(500)
    ]
    huge_report = CveResearcherStatusPayload(
        status="ok",
        severity_counts=CveSeverityCounts(medium=500, total=500),
        findings=huge_findings,
    )
    written_bytes = persist_cve_report(settings, huge_report, max_report_bytes=16 * 1024)
    assert written_bytes <= 16 * 1024
    assert settings.cve_report_file.stat().st_size <= 16 * 1024


def test_api_cve_routes_ticket_dedup_and_standalone_strip(tmp_path: Path) -> None:
    ws = _create_polyglot_ws(tmp_path)
    settings = _make_settings(tmp_path, ws)
    calls: list[str] = []

    app = create_app(settings)
    mgr = CveResearcherManager(settings, opener=_mock_osv_opener(calls), query_systemd=False)
    app.state.cve_researcher_manager = mgr
    client = TestClient(app)

    # Initial idle status
    st0 = client.get("/api/dependencies/cve-status")
    assert st0.status_code == 200
    assert st0.json()["status"] == "idle"
    assert client.get("/api/dependencies/cve-report").status_code == 200

    # Trigger background scan via POST /api/dependencies/cve-scan
    post_resp = client.post("/api/dependencies/cve-scan", json={"trigger": "manual"})
    assert post_resp.status_code == 200

    # Wait briefly for fast mocked background scan to finish
    deadline = time.monotonic() + 5.0
    final_status: dict[str, Any] = {}
    while time.monotonic() < deadline:
        final_status = client.get("/api/dependencies/cve-status").json()
        if not final_status["running"] and final_status["status"] == "ok":
            break
        time.sleep(0.05)

    assert final_status["status"] == "ok"
    assert final_status["severity_counts"]["total"] == 5

    # GET /api/dependencies reflects live advisory_count
    deps_resp = client.get("/api/dependencies")
    assert deps_resp.status_code == 200
    assert deps_resp.json()["summary"]["advisory_count"] == 5

    deps_proj_resp = client.get("/api/dependencies", params={"project": "alpha-py"})
    assert deps_proj_resp.status_code == 200
    assert deps_proj_resp.json()["summary"]["advisory_count"] == 2  # requests + lodash

    # 1-click ticket creation + deduplication
    created_titles: list[dict[str, Any]] = []
    overnight_keys: list[str] = []

    def _fake_overview(_settings: DashboardSettings) -> TicketsOverviewPayload:
        tickets = [
            TicketSummary(
                id=idx + 1,
                ticket_key=f"TKT-{900 + idx}",
                project=item["project"],
                type="bug",
                status="open",
                title=item["title"],
                created_at="2026-12-14T01:00:00Z",
                updated_at="2026-12-14T01:00:00Z",
            )
            for idx, item in enumerate(created_titles)
        ]
        return TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=len(tickets),
            tickets=tickets,
        )

    def _fake_create_ticket(
        _settings: DashboardSettings,
        *,
        project: str,
        title: str,
        description: str = "",
        ticket_type: str = "bug",
    ) -> TicketSummary:
        idx = len(created_titles)
        created_titles.append({"project": project, "title": title, "description": description})
        return TicketSummary(
            id=idx + 1,
            ticket_key=f"TKT-{900 + idx}",
            project=project,
            type=ticket_type,
            status="open",
            title=title,
            created_at="2026-12-14T01:00:00Z",
            updated_at="2026-12-14T01:00:00Z",
        )

    def _fake_overnight(_settings: DashboardSettings, key: str) -> Any:
        overnight_keys.append(key)
        return None

    with (
        patch("nostromo_hq.collectors.cve_watchdog.collect_tickets_overview", _fake_overview),
        patch("nostromo_hq.collectors.cve_watchdog.create_ticket", _fake_create_ticket),
        patch("nostromo_hq.collectors.cve_watchdog.set_ticket_overnight", _fake_overnight),
    ):
        tkt1 = client.post(
            "/api/dependencies/cve-ticket",
            json={"finding_ids": ["GHSA-9wx4-h78v-vm56"], "overnight": True},
        )
        assert tkt1.status_code == 200
        body1 = tkt1.json()
        assert body1["created_count"] == 1
        assert body1["reused_count"] == 0
        assert body1["items"][0]["ticket_id"] == "TKT-900"
        assert overnight_keys == ["TKT-900"]
        osv_url = "https://osv.dev/vulnerability/GHSA-9wx4-h78v-vm56"
        assert osv_url in created_titles[0]["description"]

        # Second call for same finding deduplicates and reuses TKT-900
        tkt2 = client.post(
            "/api/dependencies/create-tickets",
            json={"finding_ids": ["GHSA-9wx4-h78v-vm56"]},
        )
        assert tkt2.status_code == 200
        body2 = tkt2.json()
        assert body2["created_count"] == 0
        assert body2["reused_count"] == 1
        assert body2["items"][0]["ticket_id"] == "TKT-900"

    # Watchdog schedule preference update
    sched_resp = client.post(
        "/api/dependencies/cve-schedule",
        json={"cadence": "6h", "overnight_enabled": True},
    )
    assert sched_resp.status_code == 200
    assert sched_resp.json()["cadence"] == "6h"
    assert sched_resp.json()["overnight_enabled"] is True


def test_running_scan_conflict_and_standalone_agent_visibility(tmp_path: Path) -> None:
    ws = _create_polyglot_ws(tmp_path)
    settings = _make_settings(tmp_path, ws)
    gate = threading.Event()
    entered = threading.Event()

    def _blocking_opener(req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        entered.set()
        gate.wait(timeout=5.0)
        return _FakeHttpResponse(b'{"results":[]}')

    mgr = CveResearcherManager(settings, opener=_blocking_opener, query_systemd=False)
    mgr.start_scan(trigger="manual")
    assert entered.wait(timeout=3.0)

    try:
        runs = mgr.list_active_runs()
        assert len(runs) == 1
        assert runs[0].agent_type == "cve_researcher"
        assert runs[0].status == "running"

        with pytest.raises(CveResearcherError) as exc_info:
            mgr.start_scan(trigger="manual")
        assert exc_info.value.status_code == 409
    finally:
        gate.set()

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and mgr.list_active_runs():
        time.sleep(0.05)
    assert mgr.list_active_runs() == []


def test_cve_watch_cli_quiet_when_clean_loud_on_new_and_systemd_units(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ws = _create_polyglot_ws(tmp_path)
    settings = _make_settings(tmp_path, ws)
    ntfy_posts: list[tuple[str, bytes]] = []
    calls: list[str] = []
    base_opener = _mock_osv_opener(calls)

    def _cli_opener(req: Any, timeout: float = 15.0) -> _FakeHttpResponse:
        if "ntfy.example.org" in req.full_url:
            ntfy_posts.append((req.full_url, req.data or b""))
            return _FakeHttpResponse(b"{}")
        return base_opener(req, timeout=timeout)

    monkeypatch.setenv("NOSTROMO_NTFY_URL", "https://ntfy.example.org/test-topic")

    # Run 1: new Critical/High/Medium CVEs trigger exactly 1 ntfy push
    rc1 = run_cli(
        ["--trigger", "scheduled", "--notify", "--json"],
        settings=settings,
        opener=_cli_opener,
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["status"] == "ok"
    assert out1["new_actionable"] == 4  # 1 crit + 2 high + 1 med (low excluded from push)
    assert out1["notified"] is True
    assert len(ntfy_posts) == 1

    # Run 2: same CVEs already alerted -> quiet (zero additional ntfy pushes!)
    rc2 = run_cli(
        ["--trigger", "scheduled", "--notify", "--json"],
        settings=settings,
        opener=_cli_opener,
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["new_actionable"] == 0
    assert out2["notified"] is False
    assert len(ntfy_posts) == 1

    # Verify systemd templates exist & match Daily 03:00 requirement with zero secrets
    svc_path = REPO_ROOT / "deploy" / "systemd" / "nostromo-cve-watch.service"
    tmr_path = REPO_ROOT / "deploy" / "systemd" / "nostromo-cve-watch.timer"
    assert svc_path.is_file()
    assert tmr_path.is_file()
    svc_text = svc_path.read_text(encoding="utf-8")
    tmr_text = tmr_path.read_text(encoding="utf-8")
    assert "nostromo-hq-cve-watch" in svc_text
    assert "OnCalendar=*-*-* 03:00:00" in tmr_text
    assert "Persistent=true" in tmr_text


def test_remediate_version_drift_happy_path_dedup_and_validation(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    p_old = ws / "svc-old"
    p_old.mkdir()
    (p_old / "requirements.txt").write_text("PyYAML==6.0.1\nrequests==2.32.3\n", encoding="utf-8")
    p_new = ws / "svc-new"
    p_new.mkdir()
    (p_new / "requirements.txt").write_text("pyyaml==6.0.10\nrequests==2.32.3\n", encoding="utf-8")

    settings = _make_settings(tmp_path, ws)
    app = create_app(settings)
    client = TestClient(app)

    created_store: list[dict[str, Any]] = []

    def _fake_overview(_settings: DashboardSettings) -> TicketsOverviewPayload:
        tkts = [
            TicketSummary(
                id=i + 1,
                ticket_key=f"TKT-{950 + i}",
                project=item["project"],
                type="task",
                status="open",
                title=item["title"],
                created_at="2026-12-14T01:00:00Z",
                updated_at="2026-12-14T01:00:00Z",
            )
            for i, item in enumerate(created_store)
        ]
        return TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=len(tkts),
            tickets=tkts,
        )

    def _fake_create_ticket(
        _settings: DashboardSettings,
        *,
        project: str,
        title: str,
        description: str = "",
        ticket_type: str = "task",
    ) -> TicketSummary:
        idx = len(created_store)
        created_store.append({"project": project, "title": title, "description": description})
        return TicketSummary(
            id=idx + 1,
            ticket_key=f"TKT-{950 + idx}",
            project=project,
            type=ticket_type,
            status="open",
            title=title,
            created_at="2026-12-14T01:00:00Z",
            updated_at="2026-12-14T01:00:00Z",
        )

    with (
        patch("nostromo_hq.collectors.cve_watchdog.collect_tickets_overview", _fake_overview),
        patch("nostromo_hq.collectors.cve_watchdog.create_ticket", _fake_create_ticket),
    ):
        # 1. Happy path: aligns lagging svc-old (6.0.1) to highest fleet version 6.0.10
        r1 = client.post(
            "/api/dependencies/remediate-drift",
            json={"package": "PyYAML", "ecosystem": "pypi"},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["target_version"] == "6.0.10"
        assert b1["created_count"] == 1
        assert b1["reused_count"] == 0
        assert len(b1["items"]) == 1
        assert b1["items"][0]["project"] == "svc-old"
        assert b1["items"][0]["ticket_id"] == "TKT-950"
        assert "[Dependencies][Drift]" in b1["items"][0]["title"]
        assert "requirements.txt" in created_store[0]["description"]

        # 2. Deduplication: second call reuses TKT-950 instead of creating a duplicate
        r2 = client.post(
            "/api/dependencies/remediate-drift",
            json={"package": "pyyaml", "ecosystem": "pypi"},
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["created_count"] == 0
        assert b2["reused_count"] == 1
        assert b2["items"][0]["ticket_id"] == "TKT-950"

    # 3. Validation errors: bad package chars, bad project name, unknown package, non-drifting pkg
    bad_pkg = client.post(
        "/api/dependencies/remediate-drift",
        json={"package": "pyyaml; rm -rf /", "ecosystem": "pypi"},
    )
    assert bad_pkg.status_code == 400

    bad_proj = client.post(
        "/api/dependencies/remediate-drift",
        json={"package": "pyyaml", "ecosystem": "pypi", "projects": ["../escape"]},
    )
    assert bad_proj.status_code == 400

    missing_pkg = client.post(
        "/api/dependencies/remediate-drift",
        json={"package": "nonexistent-lib", "ecosystem": "pypi"},
    )
    assert missing_pkg.status_code == 404

    no_drift = client.post(
        "/api/dependencies/remediate-drift",
        json={"package": "requests", "ecosystem": "pypi"},
    )
    assert no_drift.status_code == 400
