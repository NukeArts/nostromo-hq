"""Unit tests for Batch 2: TKT-0056 Hardware/Cgroup/Per-Core Metrics & TKT-0065 Project Archive."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.metrics import (
    _enrich_cgroup_memory_stat,
    collect_hardware_health,
)
from nostromo_hq.collectors.project_archive import (
    ProjectArchiveError,
    archive_project,
    list_archived_projects,
    permanently_delete_archived_project,
    restore_project,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CgroupMetrics, CrewRunInfo, CrewRunsPayload


def test_hardware_health_thermals_psi_swap_nic_and_per_core_deltas(tmp_path: Path) -> None:
    sysfs = tmp_path / "sys"
    procfs = tmp_path / "proc"

    # Mock hwmon sensors
    for idx, (name, label, temp_mc) in enumerate(
        [
            ("coretemp", "Package id 0", "46500"),
            ("nvme", "Composite", "37200"),
            ("pch_cannonlake", "", "40000"),
        ]
    ):
        d = sysfs / "class" / "hwmon" / f"hwmon{idx}"
        d.mkdir(parents=True)
        (d / "name").write_text(f"{name}\n", encoding="utf-8")
        if label:
            (d / "temp1_label").write_text(f"{label}\n", encoding="utf-8")
        (d / "temp1_input").write_text(f"{temp_mc}\n", encoding="utf-8")

    # Mock PSI pressure
    pdir = procfs / "pressure"
    pdir.mkdir(parents=True)
    (pdir / "cpu").write_text("some avg10=1.25 avg60=0.80 avg300=0.50 total=10\n", encoding="utf-8")
    (pdir / "memory").write_text(
        "some avg10=0.00 avg60=0.05 avg300=0.02 total=5\n", encoding="utf-8"
    )
    (pdir / "io").write_text("some avg10=12.40 avg60=4.10 avg300=1.00 total=99\n", encoding="utf-8")

    # Mock meminfo swap
    (procfs / "meminfo").write_text(
        "MemTotal: 16000000 kB\nSwapTotal: 15728640 kB\nSwapFree: 15204352 kB\n",
        encoding="utf-8",
    )

    # Mock /proc/net/dev (sample 1 -> sample 2)
    net_dir = procfs / "net"
    net_dir.mkdir(parents=True)
    header = "Inter-|   Receive | Transmit\n face |bytes packets\n"
    (net_dir / "dev").write_text(
        header
        + "  lo: 9999999 0 0 0 0 0 0 0 9999999 0 0 0 0 0 0 0\n"
        + "  eno1: 102400 10 0 0 0 0 0 0 51200 10 0 0 0 0 0 0\n",
        encoding="utf-8",
    )

    # Mock /proc/stat (sample 1 -> sample 2)
    (procfs / "stat").write_text(
        "cpu  100 0 50 850 0 0 0 0\ncpu0 100 0 20 880 0 0 0 0\ncpu1 200 10 30 760 10 0 0 0\n",
        encoding="utf-8",
    )

    settings = DashboardSettings(sysfs_root=sysfs, procfs_root=procfs, allow_insecure_bind=True)
    snap1 = collect_hardware_health(settings, now_mono=100.0)
    assert snap1 is not None
    assert snap1.cpu_temp_c == pytest.approx(46.5)
    assert snap1.nvme_temp_c == pytest.approx(37.2)
    assert snap1.chipset_temp_c == pytest.approx(40.0)
    assert snap1.psi_cpu is not None and snap1.psi_cpu.avg10 == pytest.approx(1.25)
    assert snap1.psi_io is not None and snap1.psi_io.avg10 == pytest.approx(12.4)
    assert snap1.swap_total_mib == pytest.approx(15360.0)
    assert snap1.swap_used_mib == pytest.approx(512.0)
    assert snap1.nic is not None and snap1.nic.interface == "eno1"
    assert snap1.nic.rx_kbps is None  # first sample
    assert len(snap1.per_core_cpu) == 2

    # Second sample 2.0s later: +204800 B RX (100 KB/s), +102400 B TX (50 KB/s)
    # cpu0: +40 user, +10 sys, +40 idle, +10 iowait -> 40% user, 10% sys, 10% io, 60% total
    (net_dir / "dev").write_text(
        header
        + "  lo: 9999999 0 0 0 0 0 0 0 9999999 0 0 0 0 0 0 0\n"
        + "  eno1: 307200 20 0 0 0 0 0 0 153600 20 0 0 0 0 0 0\n",
        encoding="utf-8",
    )
    (procfs / "stat").write_text(
        "cpu  140 0 60 890 10 0 0 0\ncpu0 140 0 30 920 10 0 0 0\ncpu1 200 10 30 760 10 0 0 0\n",
        encoding="utf-8",
    )
    snap2 = collect_hardware_health(settings, now_mono=102.0)
    assert snap2 is not None
    assert snap2.nic is not None
    assert snap2.nic.rx_kbps == pytest.approx(100.0)
    assert snap2.nic.tx_kbps == pytest.approx(50.0)
    assert snap2.per_core_cpu[0].user_pct == pytest.approx(40.0)
    assert snap2.per_core_cpu[0].system_pct == pytest.approx(10.0)
    assert snap2.per_core_cpu[0].iowait_pct == pytest.approx(10.0)
    assert snap2.per_core_cpu[0].total_pct == pytest.approx(60.0)
    # Idle/zero-delta core1 stays cleanly at 0.0
    assert snap2.per_core_cpu[1].total_pct == pytest.approx(0.0)

    # Counter rollover degrades cleanly to None rate
    (net_dir / "dev").write_text(
        header + "  eno1: 1000 1 0 0 0 0 0 0 1000 1 0 0 0 0 0 0\n",
        encoding="utf-8",
    )
    snap3 = collect_hardware_health(settings, now_mono=104.0)
    assert snap3 is not None and snap3.nic is not None
    assert snap3.nic.rx_kbps is None


def test_cgroup_memory_stat_anon_vs_reclaimable_cache_split(tmp_path: Path) -> None:
    sysfs = tmp_path / "sys"
    cg_dir = sysfs / "fs" / "cgroup" / "user.slice" / "user-1001.slice"
    cg_dir.mkdir(parents=True)
    anon = 2 * 1024**3
    file_cache = 6 * 1024**3
    slab = 1 * 1024**3
    (cg_dir / "memory.stat").write_text(
        f"anon {anon}\nfile {file_cache}\nslab_reclaimable {slab}\n",
        encoding="utf-8",
    )
    cg = CgroupMetrics(
        available=True,
        path="/user.slice/user-1001.slice",
        memory_current_bytes=9 * 1024**3,
        memory_max_bytes=12 * 1024**3,
        memory_used_percent=75.0,
    )
    _enrich_cgroup_memory_stat(cg, sysfs)
    assert cg.memory_anon_bytes == anon
    assert cg.memory_cache_bytes == file_cache + slab
    assert cg.memory_working_bytes == 2 * 1024**3
    assert cg.memory_working_percent == pytest.approx(16.7, abs=0.1)


def test_project_archive_lifecycle_and_safety_guards(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    archive_dir = tmp_path / "archive"
    data_root = tmp_path / "share"
    wt_root = tmp_path / "worktrees"
    systemd_dir = tmp_path / "systemd"
    for d in (ws, archive_dir, data_root, wt_root, systemd_dir):
        d.mkdir(parents=True)

    # Create sample project with repo, data dir, worktree, and systemd unit
    proj = ws / "demo-app"
    proj.mkdir()
    (proj / "README.md").write_text("# Demo App\n", encoding="utf-8")
    (data_root / "demo-app").mkdir()
    (data_root / "demo-app" / "app.db").write_text("db", encoding="utf-8")
    (wt_root / "demo-app").mkdir()
    (systemd_dir / "demo-app.service").write_text("[Unit]\nDescription=Demo\n", encoding="utf-8")

    # Also create a protected project
    (ws / "nostromo-hq").mkdir()

    settings = DashboardSettings(
        workspace_dir=ws,
        archive_dir=archive_dir,
        data_root=data_root,
        worktree_root=wt_root,
        systemd_user_dir=systemd_dir,
        allow_insecure_bind=True,
    )

    # 1. Protected core project rejected (403)
    with pytest.raises(ProjectArchiveError) as exc_prot:
        archive_project(settings, "nostromo-hq")
    assert exc_prot.value.status_code == 403

    # 2. Path traversal rejected (400)
    with pytest.raises(ProjectArchiveError) as exc_trav:
        archive_project(settings, "../escape")
    assert exc_trav.value.status_code == 400

    # 3. Active crew guard rejected (409)
    running_crew = CrewRunsPayload(
        status="ok",
        runs=[
            CrewRunInfo(
                ticket_key="TKT-0099",
                project="demo-app",
                status="running",
                started_at="2026-12-12T22:00:00Z",
                crew_id="Crew 1",
            )
        ],
    )
    with pytest.raises(ProjectArchiveError) as exc_crew:
        archive_project(settings, "demo-app", crew_loader=lambda: running_crew)
    assert exc_crew.value.status_code == 409

    # 4. Direct deletion of active project rejected (404)
    with pytest.raises(ProjectArchiveError) as exc_active_del:
        permanently_delete_archived_project(settings, "demo-app", "demo-app")
    assert exc_active_del.value.status_code == 404
    assert proj.is_dir()

    # 5. Archive Active -> Archived
    systemctl_calls: list[list[str]] = []

    def fake_systemctl(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        systemctl_calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    res_arch = archive_project(
        settings,
        "demo-app",
        crew_loader=lambda: CrewRunsPayload(status="ok", runs=[]),
        systemctl_runner=fake_systemctl,
    )
    assert res_arch.status == "archived"
    assert not proj.exists()
    assert not (data_root / "demo-app").exists()
    assert not (wt_root / "demo-app").exists()
    assert not (systemd_dir / "demo-app.service").exists()
    assert (archive_dir / "demo-app" / "archive.json").is_file()
    assert any("disable" in c for c in systemctl_calls)

    listed = list_archived_projects(settings)
    assert listed.total == 1
    assert listed.projects[0].name == "demo-app"
    assert listed.projects[0].had_service is True
    assert listed.projects[0].had_data_dir is True

    # 6. Restore Archived -> Active
    res_rest = restore_project(
        settings,
        "demo-app",
        restart_service=True,
        systemctl_runner=fake_systemctl,
    )
    assert res_rest.status == "restored"
    assert (proj / "README.md").is_file()
    assert (data_root / "demo-app" / "app.db").is_file()
    assert (systemd_dir / "demo-app.service").is_file()
    assert not (archive_dir / "demo-app").exists()
    assert any("enable" in c for c in systemctl_calls)

    # 7. Archive again -> Wrong confirm_name rejected (400) -> Exact confirm_name deletes (200)
    archive_project(settings, "demo-app", systemctl_runner=fake_systemctl)
    with pytest.raises(ProjectArchiveError) as exc_bad_confirm:
        permanently_delete_archived_project(settings, "demo-app", "wrong-name")
    assert exc_bad_confirm.value.status_code == 400
    assert (archive_dir / "demo-app").is_dir()

    res_del = permanently_delete_archived_project(settings, "demo-app", "demo-app")
    assert res_del.status == "deleted"
    assert not (archive_dir / "demo-app").exists()
    assert list_archived_projects(settings).total == 0


def test_project_archive_http_routes(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    (ws / "sandbox-proj").mkdir(parents=True)
    (ws / "sandbox-proj" / "README.md").write_text("# Sandbox\n", encoding="utf-8")
    settings = DashboardSettings(
        workspace_dir=ws,
        archive_dir=tmp_path / "archive",
        data_root=tmp_path / "share",
        worktree_root=tmp_path / "wt",
        systemd_user_dir=tmp_path / "systemd",
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    client = TestClient(create_app(settings))
    assert client.get("/api/projects/archived").json()["total"] == 0

    r_arch = client.post("/api/projects/sandbox-proj/archive")
    assert r_arch.status_code == 200
    assert client.get("/api/projects/archived").json()["total"] == 1

    r_bad = client.request(
        "DELETE",
        "/api/projects/sandbox-proj/archive",
        json={"confirm_name": "nope"},
    )
    assert r_bad.status_code == 400

    r_ok = client.request(
        "DELETE",
        "/api/projects/sandbox-proj/archive",
        json={"confirm_name": "sandbox-proj"},
    )
    assert r_ok.status_code == 200
    assert client.get("/api/projects/archived").json()["total"] == 0
