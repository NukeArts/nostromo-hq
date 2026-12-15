"""Regression tests for TKT-0291: 4 LOW-priority security findings in nostromo-hq."""

from __future__ import annotations

import os
import socket
import threading
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request

import pytest
from pydantic import ValidationError

from nostromo_hq.collectors._file_io import (
    atomic_write_bytes,
    read_bounded_bytes,
    read_bounded_text,
    read_tail_text,
)
from nostromo_hq.collectors.agents import (
    MAX_PREVIEW_CHARS,
    MAX_PREVIEW_READ_BYTES,
    _read_board_artifact,
)
from nostromo_hq.collectors.crew_parsing import (
    MAX_LOG_TAIL_CHARS,
    MAX_LOG_TAIL_LINES,
    _read_log_tail,
)
from nostromo_hq.collectors.cve_http import (
    CveHttpError,
    DiskCveCache,
    SafeHttpsRedirectHandler,
    bounded_http_json_detailed,
    validate_public_https_url,
)
from nostromo_hq.collectors.cve_watchdog import (
    persist_cve_report,
    save_alerted_cve_ids,
    save_watchdog_config,
)
from nostromo_hq.collectors.design_studio import get_project_design
from nostromo_hq.collectors.design_studio_common import MAX_BRAND_FILE_BYTES
from nostromo_hq.collectors.overnight_pool import (
    _write_raw_config,
    record_overnight_user_activity,
    update_overnight_pool_state,
)
from nostromo_hq.collectors.project_archive import (
    ProjectArchiveError,
    _ensure_contained,
    archive_project,
    list_archived_projects,
    restore_project,
)
from nostromo_hq.collectors.security_audit import _MAX_REPORT_BYTES, SecurityAuditManager
from nostromo_hq.collectors.security_audit_loop import SecurityAuditLoopManager
from nostromo_hq.config import DashboardSettings
from nostromo_hq.cve_watch import send_ntfy_cve_alert
from nostromo_hq.models import (
    CveFinding,
    CveResearcherStatusPayload,
    CveScanRequest,
    CveTicketCreateRequest,
    DriftRemediateRequest,
    OvernightPoolUpdate,
    TicketDialogueMessageCreate,
)

# ---------------------------------------------------------------------------
# L1: project_archive.py symlink & protected-target hardening
# ---------------------------------------------------------------------------


def _make_archive_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    archive_dir = tmp_path / "archive"
    data_root = tmp_path / "share"
    wt_root = tmp_path / "worktrees"
    systemd_dir = tmp_path / "systemd"
    for d in (ws, archive_dir, data_root, wt_root, systemd_dir):
        d.mkdir(parents=True, exist_ok=True)
    return DashboardSettings(
        workspace_dir=ws,
        archive_dir=archive_dir,
        data_root=data_root,
        worktree_root=wt_root,
        systemd_user_dir=systemd_dir,
    )


def test_l1_ensure_contained_rejects_symlinks_and_broken_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    inside = root / "real-child"
    inside.mkdir()

    (root / "escape-link").symlink_to(outside)
    (root / "internal-link").symlink_to(inside)
    (root / "broken-link").symlink_to(tmp_path / "does-not-exist")

    for name in ("escape-link", "internal-link", "broken-link"):
        with pytest.raises(ProjectArchiveError) as exc_info:
            _ensure_contained(root, name)
        assert exc_info.value.status_code == 400
        assert "symlink" in exc_info.value.detail.lower()

    # Symlinked root itself is also rejected
    sym_root = tmp_path / "sym-root"
    sym_root.symlink_to(root)
    with pytest.raises(ProjectArchiveError) as exc_info:
        _ensure_contained(sym_root, "real-child")
    assert exc_info.value.status_code == 400


def test_l1_archive_rejects_symlink_alias_to_protected_project(tmp_path: Path) -> None:
    settings = _make_archive_settings(tmp_path)
    protected = settings.workspace_dir / "nostromo-hq"
    protected.mkdir()
    (settings.workspace_dir / "alias-app").symlink_to(protected)

    with pytest.raises(ProjectArchiveError) as exc_info:
        archive_project(settings, "alias-app")
    assert exc_info.value.status_code == 400
    assert protected.is_dir()


def test_l1_archive_rejects_symlinked_roots(tmp_path: Path) -> None:
    settings = _make_archive_settings(tmp_path)
    (settings.workspace_dir / "demo").mkdir()

    real_archive = tmp_path / "real-archive"
    real_archive.mkdir()
    sym_archive = tmp_path / "sym-archive"
    sym_archive.symlink_to(real_archive)

    bad_settings = DashboardSettings(
        workspace_dir=settings.workspace_dir,
        archive_dir=sym_archive,
        data_root=settings.data_root,
        worktree_root=settings.worktree_root,
        systemd_user_dir=settings.systemd_user_dir,
    )
    with pytest.raises(ProjectArchiveError) as exc_info:
        archive_project(bad_settings, "demo")
    assert exc_info.value.status_code == 400


def test_l1_restore_rejects_protected_and_inner_symlinks_atomically(tmp_path: Path) -> None:
    settings = _make_archive_settings(tmp_path)

    # Protected project cannot be restored over
    prot_arch = settings.archive_dir / "nostromo-hq" / "repo"
    prot_arch.mkdir(parents=True)
    with pytest.raises(ProjectArchiveError) as exc_info:
        restore_project(settings, "nostromo-hq")
    assert exc_info.value.status_code == 403

    # Symlinked data dir inside archive must fail BEFORE moving repo
    app_arch = settings.archive_dir / "demo"
    (app_arch / "repo").mkdir(parents=True)
    outside = tmp_path / "outside-data"
    outside.mkdir()
    (app_arch / "data").symlink_to(outside)

    with pytest.raises(ProjectArchiveError) as exc_info:
        restore_project(settings, "demo")
    assert exc_info.value.status_code == 400
    # Repo must still be untouched in archive (no partial restore)
    assert (app_arch / "repo").is_dir()
    assert not (settings.workspace_dir / "demo").exists()

    # list_archived_projects ignores symlinked archive entries
    (settings.archive_dir / "sneaky-link").symlink_to(outside)
    listed = list_archived_projects(settings)
    names = [p.name for p in listed.projects]
    assert "sneaky-link" not in names


# ---------------------------------------------------------------------------
# L2: Bounded file reads before truncation
# ---------------------------------------------------------------------------


def test_l2_file_io_bounded_reads_and_utf8_boundaries(tmp_path: Path) -> None:
    # Multi-byte UTF-8 file where the cap lands mid-codepoint (each rocket is 4 bytes)
    emoji_file = tmp_path / "emoji.txt"
    emoji_file.write_bytes("🚀".encode() * 100)  # 400 bytes

    raw, truncated = read_bounded_bytes(emoji_file, 10)  # cuts mid 3rd emoji
    assert truncated is True
    assert len(raw) == 10

    text, truncated_t = read_bounded_text(emoji_file, 10)
    assert truncated_t is True
    assert text.startswith("🚀🚀")

    # Tail seek landing mid-emoji does not raise and yields clean tail
    tail = read_tail_text(emoji_file, 10)
    assert "🚀" in tail
    assert "\ufffd" not in tail


def test_l2_collectors_use_bounded_reads_on_large_files(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    proj = workspace / "demo"
    board = proj / ".agent-board"
    design = proj / ".design"
    board.mkdir(parents=True)
    design.mkdir(parents=True)

    # 1. Oversized SECURITY_AUDIT.md (> _MAX_REPORT_BYTES) with multi-byte boundary
    header = "#### [HIGH] Sample finding\n\n"
    pad = "é".encode() * (_MAX_REPORT_BYTES + 50_000)
    (board / "SECURITY_AUDIT.md").write_bytes(header.encode("utf-8") + pad)

    settings = DashboardSettings(workspace_dir=workspace)
    audit_mgr = SecurityAuditManager(settings)
    status = audit_mgr.get_status("demo")
    assert status["report_exists"] is True
    assert status["severity_counts"]["high"] == 1

    report = audit_mgr.get_report("demo")
    assert len(report["content"].encode("utf-8")) <= _MAX_REPORT_BYTES + 4

    loop_mgr = SecurityAuditLoopManager(settings)
    loop_text = loop_mgr._read_audit_report(proj)
    assert "Sample finding" in loop_text
    assert len(loop_text.encode("utf-8")) <= _MAX_REPORT_BYTES + 4

    # 2. Oversized BRAND.md (> MAX_BRAND_FILE_BYTES)
    brand_head = "---\nmode: custom\ndefault_theme: light\n---\n# Brand\n"
    (design / "BRAND.md").write_bytes(
        brand_head.encode("utf-8") + ("🔥".encode() * (MAX_BRAND_FILE_BYTES // 2))
    )
    cfg = get_project_design(settings, "demo")
    assert cfg.has_brand_file is True
    assert cfg.mode == "custom"
    assert cfg.default_theme == "light"
    assert len(cfg.brand_markdown.encode("utf-8")) <= MAX_BRAND_FILE_BYTES + 4

    # 3. Oversized board artifact (> MAX_PREVIEW_READ_BYTES) with multi-byte boundary
    (board / "SPEC.md").write_bytes("🚀".encode() * (MAX_PREVIEW_READ_BYTES // 2 + 100))
    art = _read_board_artifact(proj, "demo", "SPEC.md", [])
    assert art is not None
    assert art.error is None
    assert art.truncated is True
    assert len(art.preview) <= MAX_PREVIEW_CHARS

    # 4. Oversized crew log file (2 MiB) via bounded EOF seek
    log_path = tmp_path / "crew.log"
    chunk = ("01:02:03 [info] " + ("a" * 200) + "\n").encode("utf-8")
    with log_path.open("wb") as fh:
        for _ in range(10_000):
            fh.write(chunk)
        for idx in range(5):
            fh.write(f"01:02:09 [tail] final-line-{idx} 🚀\n".encode())

    tail = _read_log_tail(log_path)
    assert "final-line-4 🚀" in tail
    assert len(tail.splitlines()) <= MAX_LOG_TAIL_LINES
    assert len(tail) <= MAX_LOG_TAIL_CHARS


# ---------------------------------------------------------------------------
# L3: Unique temp files, config write lock, and Pydantic max_length bounds
# ---------------------------------------------------------------------------


def test_l3_atomic_write_cleans_temp_file_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"

    def _fail_replace(_src: Any, _dst: Any) -> None:
        raise OSError("simulated disk full")

    monkeypatch.setattr(os, "replace", _fail_replace)
    with pytest.raises(OSError, match="simulated disk full"):
        atomic_write_bytes(target, b'{"ok":true}')

    # No leaked .tmp files remain in tmp_path
    assert list(tmp_path.iterdir()) == []


def test_l3_concurrent_cve_and_overnight_writes_leave_no_tmp_files(tmp_path: Path) -> None:
    settings = DashboardSettings(
        cve_cache_dir=tmp_path / "cve-cache",
        cve_report_file=tmp_path / "cve-state" / "cve-report.json",
        cve_watch_config_file=tmp_path / "cve-state" / "cve-watch.json",
        crew_state_dir=tmp_path / "crew" / "state",
    )
    cache = DiskCveCache(settings.cve_cache_dir)
    report = CveResearcherStatusPayload(status="ok", phase="done")
    overnight_cfg_path = settings.crew_state_dir.parent / "overnight-pool.json"

    errors: list[Exception] = []

    def _worker(idx: int) -> None:
        try:
            cache.put("CVE-2026-0001", {"id": "CVE-2026-0001", "rev": idx})
            save_alerted_cve_ids(settings, {f"CVE-2026-{idx:04d}"})
            persist_cve_report(settings, report)
            save_watchdog_config(settings, {"cadence": "daily_03", "overnight_enabled": True})
            _write_raw_config(
                overnight_cfg_path,
                {
                    "enabled": True,
                    "start_time": "01:00",
                    "end_time": "10:00",
                    "force_active": False,
                    "defer_on_activity": True,
                    "queue_low_to_overnight_pool": False,
                    "activity_defer_minutes": 15,
                    "last_activity_at": None,
                },
            )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    # Also verify update_overnight_pool_state & record_overnight_user_activity don't deadlock
    st = update_overnight_pool_state(settings, OvernightPoolUpdate(enabled=True))
    assert st.enabled is True
    st2 = record_overnight_user_activity(settings)
    assert st2.last_activity_at is not None

    # No leftover .tmp files anywhere under tmp_path
    leftover_tmps = list(tmp_path.rglob("*.tmp"))
    assert leftover_tmps == []


def test_l3_pydantic_max_length_bounds() -> None:
    # Valid payloads continue to work
    valid_msg = TicketDialogueMessageCreate(role="boss", content="Short update")
    assert valid_msg.content == "Short update"
    valid_scan = CveScanRequest(project="nostromo-hq")
    assert valid_scan.project == "nostromo-hq"
    valid_tkt = CveTicketCreateRequest(finding_ids=["GHSA-1234"], project="nostromo-hq")
    assert valid_tkt.finding_ids == ["GHSA-1234"]
    valid_drift = DriftRemediateRequest(
        package="fastapi",
        ecosystem="pypi",
        projects=["nostromo-hq"],
    )
    assert valid_drift.projects == ["nostromo-hq"]

    # Oversized payloads are rejected
    with pytest.raises(ValidationError):
        TicketDialogueMessageCreate(role="boss", content="x" * 20_001)

    with pytest.raises(ValidationError):
        CveScanRequest(project="p" * 129)

    with pytest.raises(ValidationError):
        CveTicketCreateRequest(finding_ids=[f"CVE-2026-{i:04d}" for i in range(201)])

    with pytest.raises(ValidationError):
        CveTicketCreateRequest(finding_ids=["x" * 129])

    with pytest.raises(ValidationError):
        CveTicketCreateRequest(project="p" * 129)

    with pytest.raises(ValidationError):
        DriftRemediateRequest(
            package="fastapi",
            ecosystem="pypi",
            projects=[f"proj-{i}" for i in range(201)],
        )

    with pytest.raises(ValidationError):
        DriftRemediateRequest(
            package="fastapi",
            ecosystem="pypi",
            projects=["p" * 129],
        )


# ---------------------------------------------------------------------------
# L4: HTTPS redirect validation in cve_http.py and cve_watch.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://api.osv.dev/v1/query",
        "file:///etc/passwd",
        "https://127.0.0.1/secret",
        "https://[::1]/secret",
        "https://[::ffff:127.0.0.1]/secret",
        "https://0.0.0.0/secret",
        "https://10.0.0.1/secret",
        "https://172.16.0.1/secret",
        "https://192.168.1.1/secret",
        "https://169.254.169.254/latest/meta-data/",
        "https://localhost/secret",
        "https://evil.localhost/secret",
        "https://metadata.internal/secret",
    ],
)
def test_l4_safe_redirect_handler_rejects_unsafe_targets(bad_url: str) -> None:
    handler = SafeHttpsRedirectHandler()
    req = Request("https://api.osv.dev/v1/vulns/GHSA-1")
    with pytest.raises(URLError):
        handler.redirect_request(req, None, 302, "Found", {}, bad_url)


def test_l4_safe_redirect_handler_rejects_dns_to_private_ip_and_allows_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = SafeHttpsRedirectHandler()
    req = Request("https://api.osv.dev/v1/vulns/GHSA-1")

    # Hostname resolving to loopback must be rejected
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ],
    )
    with pytest.raises(URLError, match="non-public IP"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://rebind.example.com/p")

    # Hostname resolving to IPv6 loopback must be rejected
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0))
        ],
    )
    with pytest.raises(URLError, match="non-public IP"):
        validate_public_https_url("https://rebind6.example.com/p")

    # Hostname resolving to public IP is allowed
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    redirected = handler.redirect_request(
        req, None, 302, "Found", {}, "https://advisories.example.com/v2"
    )
    assert redirected is not None
    assert redirected.full_url == "https://advisories.example.com/v2"


def test_l4_default_openers_use_safe_https_urlopen(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []

    def _fake_safe_open(req: Request, *, timeout: float = 15.0) -> Any:
        called.append(req.full_url)
        raise URLError("Refusing redirect to non-public IP address")

    monkeypatch.setattr("nostromo_hq.collectors.cve_http.safe_https_urlopen", _fake_safe_open)
    monkeypatch.setattr("nostromo_hq.cve_watch.safe_https_urlopen", _fake_safe_open)

    with pytest.raises(CveHttpError, match="non-public IP"):
        bounded_http_json_detailed("https://api.osv.dev/v1/vulns/X")
    assert called[-1] == "https://api.osv.dev/v1/vulns/X"

    finding = CveFinding(
        id="CVE-2026-9999",
        ecosystem="pypi",
        package="demo",
        normalized_name="demo",
        severity="high",
        projects=["nostromo-hq"],
    )
    report = CveResearcherStatusPayload(status="ok", findings=[finding])
    ok = send_ntfy_cve_alert(report, [finding], ntfy_url="https://ntfy.sh/demo-topic")
    assert ok is False
    assert called[-1] == "https://ntfy.sh/demo-topic"
