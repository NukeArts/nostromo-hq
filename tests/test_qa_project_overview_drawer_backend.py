"""QA GÖDEL Check adversarial & edge-case regression tests for TKT-0053."""

from __future__ import annotations

import io
import socket
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import workspaces as ws_mod
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import CrewRunInfo, CrewRunsPayload, TicketsOverviewPayload, TicketSummary


def _make_client(tmp_path: Path, workspace_dir: Path | None = None) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace_dir or tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
                allow_insecure_bind=True,
            )
        )
    )


# ---------------------------------------------------------------------------
# GÖDEL Probe 1: Symlinks, Loops, Double-Encoding, Option Injection & Allowlist
# ---------------------------------------------------------------------------


def test_qa_symlink_and_encoding_adversarial_probes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL 1: Symlinked metadata/dirs, symlink loops, double-encoding, and boundary names."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_secret = outside_dir / "secret.txt"
    outside_secret.write_text("SECRET_SHOULD_NEVER_LEAK", encoding="utf-8")
    outside_pyproject = outside_dir / "pyproject.toml"
    outside_pyproject.write_text('[project]\ndescription = "LEAKED_TOML"\n', encoding="utf-8")
    outside_dist = outside_dir / "dist"
    outside_dist.mkdir()
    (outside_dist / "loot.zip").write_bytes(b"LOOT")
    outside_ext = outside_dir / "extension"
    outside_ext.mkdir()
    (outside_ext / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")

    # Repo 1: Symlinked pyproject.toml, README.md, dist/, releases/, and extension/
    symlink_repo = ws_dir / "symlink-trap"
    symlink_repo.mkdir()
    (symlink_repo / "pyproject.toml").symlink_to(outside_pyproject)
    (symlink_repo / "README.md").symlink_to(outside_secret)
    (symlink_repo / "dist").symlink_to(outside_dist)
    (symlink_repo / "releases").symlink_to(outside_dist)
    (symlink_repo / "extension").symlink_to(outside_ext)

    # Repo 2: Real extension/ directory but manifest.json is a symlink (or missing)
    manifest_trap = ws_dir / "manifest-trap"
    (manifest_trap / "extension").mkdir(parents=True)
    (manifest_trap / "extension" / "manifest.json").symlink_to(outside_secret)
    (manifest_trap / "extension" / "bg.js").write_text("console.log(1);", encoding="utf-8")

    no_manifest = ws_dir / "no-manifest"
    (no_manifest / "extension").mkdir(parents=True)
    (no_manifest / "extension" / "bg.js").write_text("console.log(1);", encoding="utf-8")

    # Symlink loop, self-link to workspace root, and regular file inside workspace_dir
    (ws_dir / "loop-a").symlink_to(ws_dir / "loop-b")
    (ws_dir / "loop-b").symlink_to(ws_dir / "loop-a")
    (ws_dir / "self-ws").symlink_to(ws_dir)
    (ws_dir / "not-a-dir").write_text("plain file", encoding="utf-8")

    # Repo 3: Legitimate edge-case release names (mixed case, double-dash, spaces)
    edge_repo = ws_dir / "edge-releases"
    (edge_repo / "dist").mkdir(parents=True)
    (edge_repo / "releases").mkdir(parents=True)
    (edge_repo / "dist" / "App.ZIP").write_bytes(b"UPPER_ZIP")
    (edge_repo / "dist" / "my--app 1.0.zip").write_bytes(b"DASH_SPACE_ZIP")
    (edge_repo / "releases" / "Tool.TAR.GZ").write_bytes(b"UPPER_TGZ")

    monkeypatch.setattr(
        ws_mod.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout="", stderr=""),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="mock", total=0, tickets=[]),
    )
    client = _make_client(tmp_path, workspace_dir=ws_dir)

    # Symlinked metadata & dirs must never leak descriptions or downloads
    r_trap = client.get("/api/projects/symlink-trap")
    assert r_trap.status_code == 200
    trap_data = r_trap.json()
    assert trap_data["description"] == ""
    assert trap_data["downloads"] == []

    # Symlinked dist/releases/extension downloads must return 404
    for blocked_url in (
        "/api/projects/symlink-trap/download/dist--loot.zip",
        "/api/projects/symlink-trap/download/releases--loot.zip",
        "/api/projects/symlink-trap/download/extension-zip",
        "/api/projects/manifest-trap/download/extension-zip",
        "/api/projects/no-manifest/download/extension-zip",
    ):
        resp = client.get(blocked_url)
        assert resp.status_code == 404, f"Expected 404 for {blocked_url}, got {resp.status_code}"

    # Symlink loops, self-link, regular file, option-injection, double-encoding, null/backslash
    for bad_url in (
        "/api/projects/loop-a",
        "/api/projects/self-ws",
        "/api/projects/not-a-dir",
        "/api/projects/--help",
        "/api/projects/-a",
        "/api/projects/edge-releases/download/dist--%252e%252e%252fsecret.zip",
        "/api/projects/edge-releases/download/dist--foo%5cbar.zip",
        "/api/projects/edge-releases/download/dist--foo%00.zip",
        "/api/projects/edge-releases/download/dist--..zip",
        "/api/projects/edge-releases/download/dist-App.ZIP",
    ):
        resp = client.get(bad_url)
        assert resp.status_code in {400, 404}, (
            f"Expected 400/404 for {bad_url}, got {resp.status_code}"
        )

    # Legitimate mixed-case, double-dash, and space release names work cleanly
    r_edge = client.get("/api/projects/edge-releases")
    assert r_edge.status_code == 200
    dl_map = {item["filename"]: item for item in r_edge.json()["downloads"]}
    assert set(dl_map.keys()) == {"App.ZIP", "my--app 1.0.zip", "Tool.TAR.GZ"}

    r_dash_space = client.get(dl_map["my--app 1.0.zip"]["download_url"])
    assert r_dash_space.status_code == 200
    assert r_dash_space.content == b"DASH_SPACE_ZIP"
    assert r_dash_space.headers["x-content-type-options"] == "nosniff"
    assert r_dash_space.headers["cache-control"] == "no-store"

    r_tgz = client.get(dl_map["Tool.TAR.GZ"]["download_url"])
    assert r_tgz.status_code == 200
    assert r_tgz.content == b"UPPER_TGZ"
    assert r_tgz.headers["content-type"] == "application/gzip"


# ---------------------------------------------------------------------------
# GÖDEL Probe 2: Deep Nested Extension Zip, Unicode Filenames & Determinism
# ---------------------------------------------------------------------------


def test_qa_extension_zip_deep_nesting_unicode_and_determinism(
    tmp_path: Path,
) -> None:
    """GÖDEL 2: Deep nested dotfiles/symlinks excluded, Unicode included, entries sorted."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    outside_secret = outside / "pw.txt"
    outside_secret.write_text("SECRET", encoding="utf-8")

    repo = ws_dir / "ext-deep"
    ext = repo / "extension"
    (ext / "sub" / ".hidden").mkdir(parents=True)
    (ext / "icons").mkdir(parents=True)
    (ext / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")
    (ext / "sub" / "worker.js").write_text("self.ok = true;", encoding="utf-8")
    (ext / "sub" / ".env").write_text("TOKEN=secret", encoding="utf-8")
    (ext / "sub" / ".hidden" / "leak.js").write_text("leak", encoding="utf-8")
    (ext / "sub" / "link.js").symlink_to(outside_secret)
    (ext / "sub" / "link_dir").symlink_to(outside)
    (ext / "icons" / "café.png").write_bytes(b"\x89PNG\r\n")

    client = _make_client(tmp_path, workspace_dir=ws_dir)
    resp = client.get("/api/projects/ext-deep/download/extension-zip")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-content-type-options"] == "nosniff"

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        names = zf.namelist()
        assert names == sorted(names)
        assert names == ["icons/café.png", "manifest.json", "sub/worker.js"]
        assert zf.read("icons/café.png") == b"\x89PNG\r\n"


# ---------------------------------------------------------------------------
# GÖDEL Probe 3: Service Port Boundaries, LAN Fallback, README & Offline Tickets
# ---------------------------------------------------------------------------


def test_qa_degraded_service_ports_lan_fallback_and_readme_edge_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL 3: Out-of-range ports, Environment port, LAN-less fallback, README/TOML edge cases."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()

    # 1. Invalid pyproject description type -> falls back to README with code fence & HTML comment
    repo_a = ws_dir / "proj-a"
    repo_a.mkdir()
    (repo_a / "pyproject.toml").write_text(
        '[project]\nname = "proj-a"\ndescription = 42\n', encoding="utf-8"
    )
    (repo_a / "README.md").write_text(
        "# Proj A\n\n"
        "<!--\nmulti-line\ncomment\n-->\n\n"
        "```bash\necho ignored\n```\n\n"
        "- bullet ignored\n\n"
        "A **clean** `local` [summary](https://example.com) sentence. Ignored second sentence.\n",
        encoding="utf-8",
    )

    # 2. README with headings/badges/lists only (no prose) -> empty description
    repo_b = ws_dir / "proj-b"
    repo_b.mkdir()
    (repo_b / "pyproject.toml").write_text(
        '[project]\nname = "proj-b"\ndescription = "   "\n', encoding="utf-8"
    )
    (repo_b / "README.md").write_text(
        "# Only Heading\n\n![badge](https://example.com/b.svg)\n\n- item 1\n- item 2\n",
        encoding="utf-8",
    )

    # 3. Oversized pyproject.toml description -> capped <= 220 with ellipsis
    repo_c = ws_dir / "proj-c"
    repo_c.mkdir()
    huge_desc = "Oversized description " + ("word " * 80)
    (repo_c / "pyproject.toml").write_text(
        f'[project]\nname = "proj-c"\ndescription = "{huge_desc}"\n',
        encoding="utf-8",
    )

    # Tickets offline & empty crew -> must still return 200
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(
            status="unavailable",
            source="mock",
            error="offline",
            total=0,
            tickets=[],
        ),
    )

    client = _make_client(tmp_path, workspace_dir=ws_dir)
    monkeypatch.setattr(
        client.app.state.crew_manager,
        "list_runs",
        lambda: CrewRunsPayload(status="ok", active_projects=[], runs=[]),
    )

    # Case 1: Out-of-range port (99999) in ExecStart -> port=None, lan_url=None, local_url=None
    def fake_bad_port(cmd: list[str], *a: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["systemctl", "--user", "show"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "LoadState=loaded\nActiveState=active\n"
                    "ExecStart=argv[]=/usr/bin/app --port 99999\n"
                    "Environment=PORT=0\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_bad_port)
    r_a = client.get("/api/projects/proj-a")
    assert r_a.status_code == 200
    data_a = r_a.json()
    assert data_a["description"] == "A clean local summary sentence."
    assert data_a["service"] == {
        "service_name": "proj-a.service",
        "active": True,
        "port": None,
        "lan_url": None,
        "local_url": None,
    }
    assert data_a["tickets"]["total"] == 0

    # Case 2: Environment APP_PORT=8899 + hostname -I has only loopback/IPv6 + socket fails
    def fake_env_port(cmd: list[str], *a: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["systemctl", "--user", "show"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "LoadState=loaded\nActiveState=active\n"
                    "ExecStart=argv[]=/usr/bin/app\n"
                    "Environment=FOO=1 APP_PORT=8899\n"
                ),
                stderr="",
            )
        if cmd[:2] == ["hostname", "-I"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="127.0.0.1 169.254.1.2 fe80::1\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    real_socket = socket.socket

    def fail_inet_dgram(*args: Any, **kwargs: Any) -> Any:
        if len(args) >= 2 and args[0] == socket.AF_INET and args[1] == socket.SOCK_DGRAM:
            raise OSError("no route")
        return real_socket(*args, **kwargs)

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_env_port)
    monkeypatch.setattr(ws_mod.socket, "socket", fail_inet_dgram)
    r_b = client.get("/api/projects/proj-b")
    assert r_b.status_code == 200
    data_b = r_b.json()
    assert data_b["description"] == ""
    assert data_b["service"] == {
        "service_name": "proj-b.service",
        "active": True,
        "port": 8899,
        "lan_url": None,
        "local_url": "http://127.0.0.1:8899/",
    }
    monkeypatch.setattr(ws_mod.socket, "socket", real_socket)

    # Case 3: systemctl TimeoutExpired -> service=None, plus oversized pyproject capped <= 220
    def fake_timeout(cmd: list[str], *a: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=1.0)

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_timeout)
    r_c = client.get("/api/projects/proj-c")
    assert r_c.status_code == 200
    data_c = r_c.json()
    assert data_c["service"] is None
    assert len(data_c["description"]) <= 220
    assert data_c["description"].endswith("…")


# ---------------------------------------------------------------------------
# GÖDEL Probe 7 (Cycle 2): Symlink-Alias safe_name Consistency & Budget Bounds
# ---------------------------------------------------------------------------


def test_qa_cycle2_symlink_alias_consistency_header_and_extension_budget_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GÖDEL 7: Symlink alias uses safe_name end-to-end, rejects CRLF/quotes, enforces zip cap."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()

    # Symlink alias pointing to sibling directory with spaces/parens in its real name
    target_dir = ws_dir / "real repo (v2)"
    (target_dir / "extension").mkdir(parents=True)
    (target_dir / "extension" / "manifest.json").write_text(
        '{"manifest_version": 3, "name": "AliasExt"}', encoding="utf-8"
    )
    (target_dir / "extension" / "oversized.bin").write_bytes(b"X" * 128)
    (target_dir / "dist").mkdir()
    (target_dir / "dist" / "dist--bundle.tar.gz").write_bytes(b"TARGZ_PAYLOAD")
    (ws_dir / "safe-alias").symlink_to(target_dir)

    queried_units: list[str] = []

    def fake_systemctl(cmd: list[str], *a: Any, **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["systemctl", "--user", "show"]:
            queried_units.append(cmd[3])
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "LoadState=loaded\nActiveState=active\n"
                    "ExecStart=argv[]=/usr/bin/app --port 8123\n"
                    "Environment=\n"
                ),
                stderr="",
            )
        if cmd[:2] == ["hostname", "-I"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="192.168.1.101\n", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_systemctl)
    # Enforce tight extension total-byte budget so oversized.bin is skipped while manifest stays
    monkeypatch.setattr(ws_mod, "MAX_EXTENSION_TOTAL_BYTES", 64)

    ts = "2026-12-12T12:00:00Z"
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(
            status="ok",
            source="mock",
            total=2,
            tickets=[
                TicketSummary(
                    id=1,
                    ticket_key="TKT-0501",
                    project="safe-alias",
                    type="feature",
                    title="Alias ticket",
                    status="open",
                    created_at=ts,
                    updated_at=ts,
                ),
                TicketSummary(
                    id=2,
                    ticket_key="TKT-0502",
                    project="real repo (v2)",
                    type="bug",
                    title="Target dir ticket should not match alias",
                    status="blocked",
                    created_at=ts,
                    updated_at=ts,
                ),
            ],
        ),
    )

    client = _make_client(tmp_path, workspace_dir=ws_dir)
    monkeypatch.setattr(
        client.app.state.crew_manager,
        "list_runs",
        lambda: CrewRunsPayload(
            status="ok",
            active_projects=["safe-alias"],
            runs=[
                CrewRunInfo(
                    ticket_id=1,
                    ticket_key="TKT-0501",
                    project="safe-alias",
                    status="running",
                    started_at=ts,
                    crew_id="Crew 1",
                    current_stage="qa_review",
                    title="Alias ticket",
                ),
                CrewRunInfo(
                    ticket_id=2,
                    ticket_key="TKT-0502",
                    project="real repo (v2)",
                    status="running",
                    started_at=ts,
                    crew_id="Crew 2",
                    current_stage="dev",
                    title="Wrong project",
                ),
            ],
        ),
    )

    ov_resp = client.get("/api/projects/safe-alias")
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    assert ov["name"] == "safe-alias"
    assert queried_units == ["safe-alias.service"]
    assert ov["service"]["service_name"] == "safe-alias.service"
    assert ov["tickets"]["open"] == 1
    assert ov["tickets"]["blocked"] == 0
    assert ov["tickets"]["active_crew"]["ticket_key"] == "TKT-0501"

    dl_by_id = {d["id"]: d for d in ov["downloads"]}
    assert dl_by_id["extension-zip"]["filename"] == "safe-alias-extension.zip"
    assert dl_by_id["extension-zip"]["download_url"] == (
        "/api/projects/safe-alias/download/extension-zip"
    )
    assert "dist--dist--bundle.tar.gz" in dl_by_id

    # Extension zip skips oversized.bin (128 > 64) cleanly while archiving manifest.json
    zip_resp = client.get(dl_by_id["extension-zip"]["download_url"])
    assert zip_resp.status_code == 200
    assert (
        zip_resp.headers["content-disposition"] == 'attachment; filename="safe-alias-extension.zip"'
    )
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        assert zf.namelist() == ["manifest.json"]

    # Double-prefixed release filename (dist/dist--bundle.tar.gz) downloads cleanly
    tar_resp = client.get(dl_by_id["dist--dist--bundle.tar.gz"]["download_url"])
    assert tar_resp.status_code == 200
    assert tar_resp.content == b"TARGZ_PAYLOAD"
    assert tar_resp.headers["content-disposition"] == 'attachment; filename="dist--bundle.tar.gz"'

    # Adversarial header-injection, newline, quote, semicolon, empty-file & length probes
    for bad_path in (
        "/api/projects/safe-alias%0A",
        "/api/projects/safe-alias%0D%0A",
        f"/api/projects/{'a' * 129}",
        "/api/projects/safe-alias/download/dist--",
        "/api/projects/safe-alias/download/dist--.hidden.zip",
        "/api/projects/safe-alias/download/dist--a..zip",
        "/api/projects/safe-alias/download/dist--bad;semi.zip",
        '/api/projects/safe-alias/download/dist--bad"quote.zip',
        "/api/projects/safe-alias/download/dist--dist--bundle.tar.gz%0Aextra",
        "/api/projects/safe-alias/download/dist--dist--bundle.tar.gz%0D%0A",
    ):
        resp = client.get(bad_path)
        assert resp.status_code in (400, 404), (
            f"Expected 400/404 for {bad_path}, got {resp.status_code}"
        )

    # Direct resolver rejects embedded/trailing newlines in artifact_id with 400,
    # and HTTP trailing-%0A on {artifact_id:path} never leaks CR/LF into Content-Disposition.
    with pytest.raises(ws_mod.ProjectOverviewError) as exc_info:
        ws_mod.resolve_project_download(
            DashboardSettings(workspace_dir=ws_dir, allow_insecure_bind=True),
            "safe-alias",
            "dist--dist--bundle.tar.gz\n",
        )
    assert exc_info.value.status_code == 400
    lf_resp = client.get("/api/projects/safe-alias/download/dist--dist--bundle.tar.gz%0A")
    if lf_resp.status_code == 200:
        cd = lf_resp.headers.get("content-disposition", "")
        assert "\n" not in cd and "\r" not in cd
        assert cd == 'attachment; filename="dist--bundle.tar.gz"'
