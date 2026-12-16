"""Adversarial QA GÖDEL Check regression tests for TKT-0131 (CWE-59 symlink boundaries)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.agents import _read_board_artifact, collect_agents
from nostromo_hq.collectors.workspaces import _list_agent_board_files, collect_workspaces
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    ContainersSnapshot,
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
)


def _sample_metrics() -> MetricsPayload:
    return MetricsPayload(
        status="ok",
        source="/usr/bin/host-pulse",
        cpu=CpuMetrics(
            load_1m=0.1,
            load_5m=0.2,
            load_15m=0.3,
            running_tasks=1,
            total_tasks=100,
            cpu_count=4,
        ),
        memory=MemoryMetrics(
            total_bytes=8_000_000_000,
            used_bytes=2_000_000_000,
            available_bytes=6_000_000_000,
            free_bytes=4_000_000_000,
            used_percent=25.0,
        ),
        disk=DiskMetrics(
            mount="/",
            total_bytes=100_000_000_000,
            used_bytes=20_000_000_000,
            free_bytes=80_000_000_000,
            used_percent=20.0,
        ),
        cgroup=CgroupMetrics(available=True, memory_current_bytes=512_000_000),
        uptime_seconds=3600.0,
        uptime_source="host-pulse",
    )


def test_godel_probe1_root_and_sibling_board_symlinks_never_traverse_or_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe .agent-board -> '/', sibling board/project, '.', '..', and regular file."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # Legitimate sibling project with full board artifacts
    sibling = workspace / "alpha-legit"
    (sibling / ".agent-board" / "screenshots").mkdir(parents=True)
    (sibling / ".agent-board" / "SPEC.md").write_text("# Sibling Spec\nSIBLING_SPEC_OK", "utf-8")
    (sibling / ".agent-board" / "QA_REPORT.md").write_text("# Sibling QA\nPASS", "utf-8")
    (sibling / ".agent-board" / "UI_GRADE.md").write_text("# Sibling UI\nPASS", "utf-8")
    (sibling / ".agent-board" / "screenshots" / "desktop.png").write_bytes(b"\x89PNG")
    # Also place a matching SPEC.md directly in sibling root to test dir-level symlink
    (sibling / "SPEC.md").write_text("SIBLING_ROOT_SPEC_SECRET", encoding="utf-8")

    # 1. .agent-board -> '/' (filesystem root — must never traverse or time out)
    proj_root_link = workspace / "proj-root-link"
    proj_root_link.mkdir()
    (proj_root_link / ".agent-board").symlink_to(Path("/"), target_is_directory=True)

    # 2. .agent-board -> sibling/.agent-board (cross-project board theft)
    proj_sib_board = workspace / "proj-sib-board"
    proj_sib_board.mkdir()
    (proj_sib_board / ".agent-board").symlink_to(sibling / ".agent-board", target_is_directory=True)

    # 3. .agent-board -> sibling project root (contains matching SPEC.md)
    proj_sib_dir = workspace / "proj-sib-dir"
    proj_sib_dir.mkdir()
    (proj_sib_dir / ".agent-board").symlink_to(sibling, target_is_directory=True)

    # 4. .agent-board -> '.' (self-reference) and '..' (workspace root)
    proj_dot = workspace / "proj-dot"
    proj_dot.mkdir()
    (proj_dot / "SPEC.md").write_text("SELF_DIR_SPEC", encoding="utf-8")
    (proj_dot / ".agent-board").symlink_to(".", target_is_directory=True)

    proj_dotdot = workspace / "proj-dotdot"
    proj_dotdot.mkdir()
    (proj_dotdot / ".agent-board").symlink_to("..", target_is_directory=True)

    # 5. .agent-board is a regular file (not a directory) and symlink-to-file
    proj_regfile = workspace / "proj-regfile"
    proj_regfile.mkdir()
    (proj_regfile / ".agent-board").write_text("not a dir", encoding="utf-8")

    proj_filelink = workspace / "proj-filelink"
    proj_filelink.mkdir()
    (proj_filelink / ".agent-board").symlink_to(sibling / "SPEC.md")

    for bad_proj in (
        proj_root_link,
        proj_sib_board,
        proj_sib_dir,
        proj_dot,
        proj_dotdot,
        proj_regfile,
        proj_filelink,
    ):
        assert _list_agent_board_files(bad_proj) == []
        for fname in ("SPEC.md", "QA_REPORT.md", "UI_GRADE.md"):
            assert _read_board_artifact(bad_proj, bad_proj.name, fname, []) is None

    # End-to-end collector verification: sibling stays healthy; no cross-project leaks
    settings = DashboardSettings(
        workspace_dir=workspace,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    (tmp_path / "runs.jsonl").write_text("", encoding="utf-8")

    ws = collect_workspaces(settings)
    assert ws.status == "ok"
    by_name = {p.name: p for p in ws.projects}
    assert by_name["alpha-legit"].agent_board_files == [
        "QA_REPORT.md",
        "SPEC.md",
        "UI_GRADE.md",
        "screenshots/desktop.png",
    ]
    for bad_name in (
        "proj-root-link",
        "proj-sib-board",
        "proj-sib-dir",
        "proj-dot",
        "proj-dotdot",
        "proj-regfile",
        "proj-filelink",
    ):
        assert by_name[bad_name].agent_board_files == []

    agents = collect_agents(
        settings,
        workspaces=ws,
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )
    # Symlinked .agent-board dirs return None (cleanly ignored, no false degradation)
    assert agents.status == "ok"
    dumped = agents.model_dump_json()
    assert "SIBLING_ROOT_SPEC_SECRET" not in dumped
    assert "SELF_DIR_SPEC" not in dumped

    by_role = {a.role: a for a in agents.agents}
    assert [art.project for art in by_role["boss"].artifacts] == ["alpha-legit"]
    assert "SIBLING_SPEC_OK" in by_role["boss"].artifacts[0].preview
    assert [art.project for art in by_role["qa"].artifacts] == ["alpha-legit"]
    assert [art.project for art in by_role["ui-grader"].artifacts] == ["alpha-legit"]
    assert by_role["ui-grader"].artifacts[0].related_files == ["screenshots/desktop.png"]


def test_godel_probe2_mutual_cycles_multihop_chains_and_fifo_special_files(
    tmp_path: Path,
) -> None:
    """Probe mutual symlink cycles, self-loop files, multi-hop chains, and POSIX FIFOs."""
    outside_secret = tmp_path / "outside-secret.md"
    outside_secret.write_text("MULTIHOP_SECRET_DO_NOT_LEAK", encoding="utf-8")

    proj = tmp_path / "proj-traps"
    board = proj / ".agent-board"
    (board / "dir-a").mkdir(parents=True)
    (board / "dir-b").mkdir(parents=True)
    (board / "nested").mkdir(parents=True)

    # Real files that MUST remain visible and readable
    (board / "UI_GRADE.md").write_text("# Real UI Grade\nPASS\n", encoding="utf-8")
    (board / "nested" / "valid.md").write_text("valid nested note", encoding="utf-8")

    # Mutual directory symlink cycle: dir-a/to-b -> ../dir-b, dir-b/to-a -> ../dir-a
    (board / "dir-a" / "to-b").symlink_to("../dir-b", target_is_directory=True)
    (board / "dir-b" / "to-a").symlink_to("../dir-a", target_is_directory=True)

    # Self-referencing file symlink cycle: SPEC.md -> SPEC.md
    (board / "SPEC.md").symlink_to("SPEC.md")

    # 2-node mutual file symlink cycle: QA_REPORT.md <-> hop-qa.md
    (board / "QA_REPORT.md").symlink_to("hop-qa.md")
    (board / "hop-qa.md").symlink_to("QA_REPORT.md")

    # Multi-hop chain escaping outside: DEV_HANDOFF.md -> hop1.md -> hop2.md -> outside_secret
    (board / "hop2.md").symlink_to(outside_secret)
    (board / "hop1.md").symlink_to("hop2.md")
    (board / "DEV_HANDOFF.md").symlink_to("hop1.md")

    # POSIX FIFOs (named pipes): opening for read without a writer would hang forever!
    os.mkfifo(board / "DESIGN.md")
    os.mkfifo(board / "nested" / "trap.fifo")

    # 1. Board listing must complete immediately without hanging or listing traps
    assert _list_agent_board_files(proj) == ["UI_GRADE.md", "nested/valid.md"]

    # 2. All symlinked/cyclic/multi-hop/FIFO artifact reads must be refused cleanly
    for trap_file in ("SPEC.md", "QA_REPORT.md", "DEV_HANDOFF.md", "DESIGN.md"):
        art = _read_board_artifact(proj, proj.name, trap_file, [])
        assert art is not None
        assert art.error is not None
        assert "outside .agent-board" in art.error
        assert art.preview == ""
        assert "MULTIHOP_SECRET_DO_NOT_LEAK" not in art.preview

    # 3. Legitimate regular artifact still succeeds identically
    legit = _read_board_artifact(proj, proj.name, "UI_GRADE.md", [])
    assert legit is not None
    assert legit.error is None
    assert "Real UI Grade" in legit.preview


def test_godel_probe3_symlinked_screenshots_dir_and_files_blocked_in_ui_grader_and_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify symlinked screenshots/ dirs and files never leak into ui-grader or HTTP endpoints."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "abc1234")
    monkeypatch.setattr("nostromo_hq.app.collect_metrics", lambda _s: _sample_metrics())
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_containers",
        lambda _s: ContainersSnapshot(status="ok", available=True),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="test"),
    )

    outside_imgs = tmp_path / "outside-images"
    outside_imgs.mkdir()
    (outside_imgs / "leak.png").write_bytes(b"\x89PNG-OUTSIDE-SECRET")

    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # Project A: symlinked screenshots/ directory
    proj_sym_dir = workspace / "proj-sym-shots"
    (proj_sym_dir / ".agent-board").mkdir(parents=True)
    (proj_sym_dir / ".agent-board" / "UI_GRADE.md").write_text("# Grade A\nPASS", encoding="utf-8")
    (proj_sym_dir / ".agent-board" / "screenshots").symlink_to(
        outside_imgs, target_is_directory=True
    )

    # Project B: real screenshots/ dir with 1 real PNG + external, internal, dangling symlinks
    proj_mixed = workspace / "proj-mixed-shots"
    shots_b = proj_mixed / ".agent-board" / "screenshots"
    shots_b.mkdir(parents=True)
    (proj_mixed / ".agent-board" / "UI_GRADE.md").write_text("# Grade B\nPASS", encoding="utf-8")
    (shots_b / "desktop.png").write_bytes(b"\x89PNG-LEGIT")
    (shots_b / "evil-ext.png").symlink_to(outside_imgs / "leak.png")
    (shots_b / "alias-int.png").symlink_to(shots_b / "desktop.png")
    (shots_b / "broken.png").symlink_to(tmp_path / "missing.png")

    settings = DashboardSettings(
        workspace_dir=workspace,
        archive_dir=tmp_path / "archive",
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        security_loops_dir=tmp_path / "security-loops",
        refactor_loops_dir=tmp_path / "refactor-loops",
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
        allow_insecure_bind=True,
    )
    (tmp_path / "runs.jsonl").write_text("", encoding="utf-8")

    client = TestClient(create_app(settings))

    # /api/workspaces must not list any symlinked screenshot paths
    ws_data = client.get("/api/workspaces").json()
    ws_by_name = {p["name"]: p for p in ws_data["projects"]}
    assert ws_by_name["proj-sym-shots"]["agent_board_files"] == ["UI_GRADE.md"]
    assert ws_by_name["proj-mixed-shots"]["agent_board_files"] == [
        "UI_GRADE.md",
        "screenshots/desktop.png",
    ]

    # /api/agents ui-grader related_files must only expose real screenshots
    agents_data = client.get("/api/agents").json()
    ui_grader = next(a for a in agents_data["agents"] if a["role"] == "ui-grader")
    ui_by_proj = {art["project"]: art for art in ui_grader["artifacts"]}
    assert ui_by_proj["proj-sym-shots"]["related_files"] == []
    assert ui_by_proj["proj-mixed-shots"]["related_files"] == ["screenshots/desktop.png"]

    # Screenshot HTTP endpoint consistency check
    assert client.get("/api/projects/proj-sym-shots/screenshots/leak.png").status_code == 400
    assert client.get("/api/projects/proj-mixed-shots/screenshots/evil-ext.png").status_code == 400
    assert client.get("/api/projects/proj-mixed-shots/screenshots/alias-int.png").status_code == 400
    ok_img = client.get("/api/projects/proj-mixed-shots/screenshots/desktop.png")
    assert ok_img.status_code == 200
    assert ok_img.content == b"\x89PNG-LEGIT"


def test_godel_probe4_symlinked_workspace_root_mount_vs_symlinked_children_and_loop_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Symlinked workspace_dir mount works while symlinked children and loop roots fail closed."""
    monkeypatch.setattr("nostromo_hq.collectors.crew.DEFAULT_PROC_ROOT", tmp_path / "empty-proc")

    real_workspace = tmp_path / "real-workspace"
    real_workspace.mkdir()
    outside = tmp_path / "outside-repo"
    (outside / ".agent-board").mkdir(parents=True)
    (outside / ".agent-board" / "SPEC.md").write_text("OUTSIDE_WS_SECRET", encoding="utf-8")

    # Real project inside real_workspace
    real_proj = real_workspace / "real-proj"
    (real_proj / ".agent-board").mkdir(parents=True)
    (real_proj / ".agent-board" / "SPEC.md").write_text("# Real Mounted Spec", encoding="utf-8")

    # Symlinked children inside real_workspace (external, sibling, self-loop, dangling)
    (real_workspace / "ext-link").symlink_to(outside, target_is_directory=True)
    (real_workspace / "sib-link").symlink_to(real_proj, target_is_directory=True)
    (real_workspace / "self-loop").symlink_to("self-loop")
    (real_workspace / "dangling").symlink_to(tmp_path / "does-not-exist")

    # Symlink alias pointing to the workspace directory itself (e.g. symlinked mount)
    ws_mount_alias = tmp_path / "workspace-mount"
    ws_mount_alias.symlink_to(real_workspace, target_is_directory=True)

    settings = DashboardSettings(
        workspace_dir=ws_mount_alias,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_dir=tmp_path / "crew-state",
        allow_insecure_bind=True,
    )
    (tmp_path / "runs.jsonl").write_text("", encoding="utf-8")

    ws = collect_workspaces(settings)
    assert ws.status == "ok"
    assert [p.name for p in ws.projects] == ["real-proj"]
    assert ws.projects[0].agent_board_files == ["SPEC.md"]
    assert ws.projects[0].path == str(real_proj.resolve())

    agents = collect_agents(
        settings,
        workspaces=ws,
        workloads=WorkloadsPayload(status="ok", user="agent"),
    )
    assert agents.status == "ok"
    boss = next(a for a in agents.agents if a.role == "boss")
    assert len(boss.artifacts) == 1
    assert boss.artifacts[0].project == "real-proj"
    assert "Real Mounted Spec" in boss.artifacts[0].preview

    # Symlink cycle as workspace_dir itself -> graceful unavailable, no crash
    ws_loop = tmp_path / "ws-loop"
    ws_loop.symlink_to("ws-loop")
    loop_payload = collect_workspaces(
        DashboardSettings(workspace_dir=ws_loop, allow_insecure_bind=True)
    )
    assert loop_payload.status == "unavailable"
    assert loop_payload.projects == []

    # Dangling symlink as workspace_dir -> graceful unavailable, no crash
    ws_dangling = tmp_path / "ws-dangling"
    ws_dangling.symlink_to(tmp_path / "no-such-workspace")
    dangling_payload = collect_workspaces(
        DashboardSettings(workspace_dir=ws_dangling, allow_insecure_bind=True)
    )
    assert dangling_payload.status == "unavailable"
    assert dangling_payload.projects == []


def test_godel_probe5_direct_traversal_and_unreadable_subdir_resilience(
    tmp_path: Path,
) -> None:
    """Traversal/absolute filenames are refused; unreadable subdirs do not break board listing."""
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "SPEC.md").write_text("OUTSIDE_INTERMEDIATE_SECRET", encoding="utf-8")

    proj = tmp_path / "proj"
    board = proj / ".agent-board"
    (board / "nested").mkdir(parents=True)
    (proj / "project-secret.txt").write_text("PARENT_SECRET_LEAK", encoding="utf-8")
    (board / "SPEC.md").write_text("# Good Spec", encoding="utf-8")
    (board / "nested" / "ok.md").write_text("ok", encoding="utf-8")
    (board / "sym-sub").symlink_to(outside_dir, target_is_directory=True)

    # Direct traversal / absolute path / symlink-intermediate filename calls
    for evil_name in ("../project-secret.txt", "/etc/passwd", "sym-sub/SPEC.md"):
        res = _read_board_artifact(proj, "proj", evil_name, [])
        assert res is not None
        assert res.error is not None
        assert "outside .agent-board" in res.error
        assert res.preview == ""
        assert "PARENT_SECRET_LEAK" not in res.preview
        assert "OUTSIDE_INTERMEDIATE_SECRET" not in res.preview

    # Unreadable subdirectory inside .agent-board must not fail enumeration of readable siblings
    locked_dir = board / "locked-sub"
    locked_dir.mkdir()
    (locked_dir / "hidden.md").write_text("locked", encoding="utf-8")
    os.chmod(locked_dir, 0o000)
    try:
        files = _list_agent_board_files(proj)
        assert "SPEC.md" in files
        assert "nested/ok.md" in files
        if os.geteuid() != 0:
            assert "locked-sub/hidden.md" not in files
    finally:
        os.chmod(locked_dir, 0o755)
