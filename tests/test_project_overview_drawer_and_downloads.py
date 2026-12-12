"""Deterministic backend, security, JS DOM, CSS, and WCAG tests for TKT-0053."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import workspaces as ws_mod
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CrewRunInfo,
    CrewRunsPayload,
    TicketsOverviewPayload,
    TicketSummary,
)


def _make_client(tmp_path: Path, workspace_dir: Path | None = None) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=workspace_dir or tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
            )
        )
    )


def _init_git_repo(repo_dir: Path, subject: str = "Initial commit") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "dev@nostromo.local"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Nostromo Dev"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text("# Demo\n\nInitial file.\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", subject],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


def _find_node_binary() -> str:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    match = pattern.search(css)
    assert match is not None, f"CSS rule {selector!r} not found"
    return match.group(1)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(hex_fg: str, hex_bg: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(hex_fg))
    l2 = _relative_luminance(_hex_to_rgb(hex_bg))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _AssetHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attr_tags: list[str] = []
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "title" in attr_map:
            self.title_attr_tags.append(tag)
        if attr_map.get("id"):
            self.ids.add(str(attr_map["id"]))
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


# ---------------------------------------------------------------------------
# AC-1: Backend Project Overview, Safe Downloads & Security Probes
# ---------------------------------------------------------------------------


def test_project_overview_full_payload_and_safe_filtering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1: GET /api/projects/{name} returns description, service, git, tickets, downloads."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    sibling_dir = ws_dir / "sibling-secret"
    sibling_dir.mkdir()
    secret_file = sibling_dir / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    repo = ws_dir / "yt-debloat"
    _init_git_repo(repo, subject="Add extension manifest")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "yt-debloat"\n'
        'description = "Local-first anti-bubble YouTube discovery engine."\n',
        encoding="utf-8",
    )
    # Create dirty untracked file
    (repo / "scratch.txt").write_text("dirty\n", encoding="utf-8")

    # Extension directory with valid files + dotfiles + symlinks
    ext_dir = repo / "extension"
    (ext_dir / "popup").mkdir(parents=True)
    (ext_dir / "manifest.json").write_text(
        '{"manifest_version": 3, "name": "YT"}', encoding="utf-8"
    )
    (ext_dir / "popup" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (ext_dir / ".env").write_text("API_KEY=nope", encoding="utf-8")
    (ext_dir / ".hidden_dir").mkdir()
    (ext_dir / ".hidden_dir" / "leak.js").write_text("leak", encoding="utf-8")
    (ext_dir / "escape.txt").symlink_to(secret_file)
    (ext_dir / "escape_dir").symlink_to(sibling_dir)

    # dist/ and releases/ with allowlisted + blocked + dotfile + symlink entries
    dist_dir = repo / "dist"
    dist_dir.mkdir()
    (dist_dir / "yt_debloat-0.1.0-py3-none-any.whl").write_bytes(b"wheel-bytes")
    (dist_dir / "yt-debloat-0.1.0.tar.gz").write_bytes(b"tar-bytes")
    (dist_dir / "yt-debloat.AppImage").write_bytes(b"appimage-bytes")
    (dist_dir / ".hidden.zip").write_bytes(b"hidden-zip")
    (dist_dir / "script.py").write_text("print(1)", encoding="utf-8")
    (dist_dir / "install.sh").write_text("#!/bin/sh", encoding="utf-8")
    (dist_dir / "state.db").write_bytes(b"sqlite")
    (dist_dir / "symlink-escape.zip").symlink_to(secret_file)

    releases_dir = repo / "releases"
    releases_dir.mkdir()
    (releases_dir / "yt-debloat-setup.exe").write_bytes(b"exe-bytes")
    (releases_dir / "yt-debloat.xpi").write_bytes(b"xpi-bytes")

    real_subprocess_run = subprocess.run

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["systemctl", "--user", "show"]:
            stdout = (
                "LoadState=loaded\n"
                "ActiveState=active\n"
                "SubState=running\n"
                "ExecStart={ path=/usr/bin/uv ; "
                "argv[]=/usr/bin/uv run yt-debloat --host 0.0.0.0 --port 8787 ; }\n"
                "Environment=PATH=/usr/bin\n"
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
        if cmd[:2] == ["hostname", "-I"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="192.168.1.101 10.0.0.5\n", stderr="")
        return real_subprocess_run(cmd, *args, **kwargs)

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_run)

    fake_tickets = TicketsOverviewPayload(
        status="ok",
        source="mock",
        total=4,
        by_status={"open": 1, "in_progress": 1, "done": 2},
        projects=["yt-debloat", "other"],
        tickets=[
            TicketSummary(
                id=1,
                ticket_key="TKT-0101",
                project="yt-debloat",
                type="feature",
                title="Feature A",
                status="open",
                created_at="2026-12-12T10:00:00+01:00",
                updated_at="2026-12-12T10:00:00+01:00",
            ),
            TicketSummary(
                id=2,
                ticket_key="TKT-0102",
                project="yt-debloat",
                type="feature",
                title="Feature B",
                status="in_progress",
                created_at="2026-12-12T10:00:00+01:00",
                updated_at="2026-12-12T10:00:00+01:00",
            ),
            TicketSummary(
                id=3,
                ticket_key="TKT-0103",
                project="yt-debloat",
                type="bug",
                title="Bug C",
                status="done",
                created_at="2026-12-12T10:00:00+01:00",
                updated_at="2026-12-12T10:00:00+01:00",
            ),
            TicketSummary(
                id=4,
                ticket_key="TKT-0104",
                project="other",
                type="bug",
                title="Other proj",
                status="done",
                created_at="2026-12-12T10:00:00+01:00",
                updated_at="2026-12-12T10:00:00+01:00",
            ),
        ],
    )
    fake_crew = CrewRunsPayload(
        status="ok",
        active_projects=["yt-debloat"],
        runs=[
            CrewRunInfo(
                ticket_id=2,
                ticket_key="TKT-0102",
                project="yt-debloat",
                status="running",
                started_at="2026-12-12T17:00:00+01:00",
                crew_id="Crew 1",
                current_stage="DEV-C1",
                title="Feature B",
            )
        ],
    )

    monkeypatch.setattr("nostromo_hq.app.collect_tickets_overview", lambda _s: fake_tickets)
    client = _make_client(tmp_path, workspace_dir=ws_dir)
    monkeypatch.setattr(client.app.state.crew_manager, "list_runs", lambda: fake_crew)

    resp = client.get("/api/projects/yt-debloat")
    assert resp.status_code == 200
    data = resp.json()

    assert data["name"] == "yt-debloat"
    assert data["description"] == "Local-first anti-bubble YouTube discovery engine."
    assert data["service"] == {
        "service_name": "yt-debloat.service",
        "active": True,
        "port": 8787,
        "lan_url": "http://192.168.1.101:8787/",
        "local_url": "http://127.0.0.1:8787/",
    }
    assert data["git"]["is_git_repo"] is True
    assert data["git"]["branch"] == "main"
    assert data["git"]["dirty"] is True
    assert data["git"]["dirty_files_count"] >= 1
    assert len(data["git"]["last_commit"]["short_sha"]) == 7
    assert data["git"]["last_commit"]["subject"] == "Add extension manifest"
    assert data["git"]["last_commit"]["committed_at"]

    assert data["tickets"]["open"] == 1
    assert data["tickets"]["in_progress"] == 1
    assert data["tickets"]["in_review"] == 0
    assert data["tickets"]["blocked"] == 0
    assert data["tickets"]["done"] == 1
    assert data["tickets"]["total"] == 3
    assert data["tickets"]["active_crew"] == {
        "crew_id": "Crew 1",
        "ticket_key": "TKT-0102",
        "stage": "DEV-C1",
        "title": "Feature B",
    }

    dl_ids = [item["id"] for item in data["downloads"]]
    assert dl_ids[0] == "extension-zip"
    assert data["downloads"][0]["label"] == "Chrome/Browser Extension (.zip)"
    assert data["downloads"][0]["filename"] == "yt-debloat-extension.zip"
    assert "dist--yt_debloat-0.1.0-py3-none-any.whl" in dl_ids
    assert "dist--yt-debloat-0.1.0.tar.gz" in dl_ids
    assert "dist--yt-debloat.AppImage" in dl_ids
    assert "releases--yt-debloat-setup.exe" in dl_ids
    assert "releases--yt-debloat.xpi" in dl_ids
    # Dotfiles, symlinks, and non-allowlisted extensions excluded
    assert not any(
        ".hidden" in i or "script.py" in i or "install.sh" in i or "state.db" in i for i in dl_ids
    )
    assert not any("symlink-escape" in i for i in dl_ids)


def test_extension_zip_download_excludes_dotfiles_and_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1 & GÖDEL: Extension zip excludes dotfiles (.env, .git) and symlinks."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    outside_secret = tmp_path / "outside.txt"
    outside_secret.write_text("DO_NOT_LEAK", encoding="utf-8")

    repo = ws_dir / "yt-debloat"
    ext = repo / "extension"
    (ext / "popup").mkdir(parents=True)
    (ext / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")
    (ext / "popup" / "popup.js").write_text("console.log('hi');", encoding="utf-8")
    (ext / ".env").write_text("SECRET=1", encoding="utf-8")
    (ext / ".git").mkdir()
    (ext / ".git" / "config").write_text("[core]", encoding="utf-8")
    (ext / "link_to_secret.txt").symlink_to(outside_secret)
    (ext / "link_to_dir").symlink_to(tmp_path)

    client = _make_client(tmp_path, workspace_dir=ws_dir)
    resp = client.get("/api/projects/yt-debloat/download/extension-zip")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert resp.headers["content-disposition"] == 'attachment; filename="yt-debloat-extension.zip"'
    assert resp.headers["x-content-type-options"] == "nosniff"

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        names = set(zf.namelist())
        assert names == {"manifest.json", "popup/popup.js"}
        assert zf.read("manifest.json") == b'{"manifest_version": 3}'

    # Symlink alias pointing to a sibling directory with special chars uses validated safe_name
    special_target = ws_dir / "real repo (v2)"
    (special_target / "extension").mkdir(parents=True)
    (special_target / "extension" / "manifest.json").write_text(
        '{"manifest_version": 3}', encoding="utf-8"
    )
    (ws_dir / "safe-alias").symlink_to(special_target)

    alias_resp = client.get("/api/projects/safe-alias/download/extension-zip")
    assert alias_resp.status_code == 200
    assert (
        alias_resp.headers["content-disposition"]
        == 'attachment; filename="safe-alias-extension.zip"'
    )


def test_release_downloads_and_security_traversal_probes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1 & GÖDEL: Allowlisted downloads succeed; traversal, symlinks, bad exts -> 400/404."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    outside = tmp_path / "etc_passwd_mock"
    outside.write_text("root:x:0:0", encoding="utf-8")

    repo = ws_dir / "demo-app"
    (repo / "dist").mkdir(parents=True)
    (repo / "releases").mkdir(parents=True)
    (repo / "dist" / "demo-1.0.whl").write_bytes(b"VALID_WHEEL")
    (repo / "releases" / "demo.AppImage").write_bytes(b"VALID_APPIMAGE")
    (repo / "dist" / "bad.py").write_text("print('no')", encoding="utf-8")
    (repo / "dist" / "bad.sh").write_text("echo no", encoding="utf-8")
    (repo / "dist" / "bad.db").write_bytes(b"db")
    (repo / "dist" / ".secret.zip").write_bytes(b"zip")
    (repo / "dist" / "escape.zip").symlink_to(outside)
    # Symlinked repo escaping workspace_dir
    (ws_dir / "escaped-repo").symlink_to(tmp_path)

    client = _make_client(tmp_path, workspace_dir=ws_dir)

    # Valid downloads succeed with nosniff + attachment header
    ok_whl = client.get("/api/projects/demo-app/download/dist--demo-1.0.whl")
    assert ok_whl.status_code == 200
    assert ok_whl.content == b"VALID_WHEEL"
    assert ok_whl.headers["content-disposition"] == 'attachment; filename="demo-1.0.whl"'
    assert ok_whl.headers["x-content-type-options"] == "nosniff"

    ok_appimg = client.get("/api/projects/demo-app/download/releases--demo.AppImage")
    assert ok_appimg.status_code == 200
    assert ok_appimg.content == b"VALID_APPIMAGE"
    assert ok_appimg.headers["x-content-type-options"] == "nosniff"

    # Security probes must all return 400 or 404
    bad_urls = [
        "/api/projects/%2e%2e",
        "/api/projects/.hidden",
        "/api/projects/nonexistent",
        "/api/projects/escaped-repo",
        "/api/projects/demo-app/download/%2e%2e",
        "/api/projects/demo-app/download/dist--..%2f..%2fetc%2fpasswd",
        "/api/projects/demo-app/download/nested/path/file.zip",
        "/api/projects/demo-app/download/dist--bad.py",
        "/api/projects/demo-app/download/dist--bad.sh",
        "/api/projects/demo-app/download/dist--bad.db",
        "/api/projects/demo-app/download/dist--.secret.zip",
        "/api/projects/demo-app/download/dist--escape.zip",
        "/api/projects/demo-app/download/src--file.zip",
        "/api/projects/demo-app/download/extension-zip",  # no extension dir
    ]
    for url in bad_urls:
        resp = client.get(url)
        assert resp.status_code in {400, 404}, f"Expected 400/404 for {url}, got {resp.status_code}"


def test_project_overview_degraded_and_edge_case_repos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-1 & GÖDEL: CLI-only, stopped service, non-git, malformed pyproject, README & dist caps."""
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()

    # 1. Non-git CLI repo with malformed pyproject.toml, long README, and 25 dist zips
    cli_repo = ws_dir / "host-pulse"
    (cli_repo / "dist").mkdir(parents=True)
    (cli_repo / "pyproject.toml").write_text("[project\n broken toml !!!", encoding="utf-8")
    long_sentence = (
        "Host Pulse collects " + ("structured telemetry metrics " * 15) + "for operators."
    )
    (cli_repo / "README.md").write_text(
        f"# host-pulse\n\n[![CI](https://example.com/ci.svg)](https://example.com)\n\n"
        f"<!-- html comment -->\n\n{long_sentence} Second sentence ignored.\n",
        encoding="utf-8",
    )
    for idx in range(25):
        (cli_repo / "dist" / f"pkg-{idx:02d}.zip").write_bytes(b"zip")

    # 2. Stopped service repo (with port)
    stopped_repo = ws_dir / "stopped-svc"
    stopped_repo.mkdir()
    (stopped_repo / "README.md").write_text(
        "Stopped Service\n===============\n\nA concise stopped daemon description. Extra text.\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="mock", total=0, tickets=[]),
    )

    # Case A: systemctl binary missing -> service is None
    def raise_missing_systemctl(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if cmd and cmd[0] == "systemctl":
            raise FileNotFoundError("systemctl not found")
        raise AssertionError(f"Unexpected subprocess call: {cmd}")

    monkeypatch.setattr(ws_mod.subprocess, "run", raise_missing_systemctl)
    client = _make_client(tmp_path, workspace_dir=ws_dir)

    resp_cli = client.get("/api/projects/host-pulse")
    assert resp_cli.status_code == 200
    cli_data = resp_cli.json()
    assert cli_data["service"] is None
    assert cli_data["git"]["is_git_repo"] is False
    assert cli_data["git"]["last_commit"] is None
    assert cli_data["description"].startswith("Host Pulse collects")
    assert len(cli_data["description"]) <= 220
    assert "CI" not in cli_data["description"]
    assert "Second sentence" not in cli_data["description"]
    assert len(cli_data["downloads"]) == 20  # Capped cleanly at max 20

    # Case B: Stopped service with port -> active=False, port=9100, lan_url=None, local_url=None
    def fake_stopped_systemctl(
        cmd: list[str], *args: Any, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["systemctl", "--user", "show"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "LoadState=loaded\n"
                    "ActiveState=inactive\n"
                    "SubState=dead\n"
                    "ExecStart=argv[]=/usr/bin/uv run stopped-svc --port 9100\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(ws_mod.subprocess, "run", fake_stopped_systemctl)
    resp_stopped = client.get("/api/projects/stopped-svc")
    assert resp_stopped.status_code == 200
    stopped_data = resp_stopped.json()
    assert stopped_data["description"] == "A concise stopped daemon description."
    assert stopped_data["service"] == {
        "service_name": "stopped-svc.service",
        "active": False,
        "port": 9100,
        "lan_url": None,
        "local_url": None,
    }


# ---------------------------------------------------------------------------
# AC-2 & AC-3: Frontend JS DOM Behavior (Cards, Board Chips, Modal, Boss Filter)
# ---------------------------------------------------------------------------


def _run_app_js_vm(js: str, test_body_js: str) -> dict[str, Any]:
    node_bin = _find_node_binary()
    preamble = (
        r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
let activeElementRef = null;
const docListeners = new Map();

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const node = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    type: "",
    href: "",
    target: "",
    rel: "",
    scrollTop: 0,
    scrollHeight: 0,
    isContentEditable: false,
    isConnected: true,
    dataset: {},
    style: {},
    children: [],
    parentNode: null,
    parentElement: null,
    _text: "",
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(val) {
      this._text = String(val ?? "");
      this.children = [];
    },
    get innerHTML() {
      return this.textContent;
    },
    set innerHTML(_val) {
      innerHtmlAssignments += 1;
    },
    get childNodes() {
      return this.children;
    },
    get firstChild() {
      return this.children[0] || null;
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(val) {
      classes.clear();
      String(val || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add(...items) { items.forEach((i) => classes.add(i)); },
      remove(...items) { items.forEach((i) => classes.delete(i)); },
      toggle(item, force) {
        if (force === undefined) {
          if (classes.has(item)) { classes.delete(item); return false; }
          classes.add(item); return true;
        }
        if (force) classes.add(item); else classes.delete(item);
        return Boolean(force);
      },
      contains(item) { return classes.has(item); },
    },
    setAttribute(name, value) {
      const strVal = String(value);
      attrs.set(name, strVal);
      if (name === "id") this.id = strVal;
      if (name === "href") this.href = strVal;
      if (name === "target") this.target = strVal;
      if (name === "rel") this.rel = strVal;
      if (name === "tabindex") this.tabIndex = Number(strVal);
      if (name.startsWith("data-")) {
        const camel = name.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = strVal;
      }
    },
    getAttribute(name) {
      return attrs.has(name) ? attrs.get(name) : null;
    },
    hasAttribute(name) {
      return attrs.has(name);
    },
    removeAttribute(name) {
      attrs.delete(name);
    },
    appendChild(child) {
      if (!child) return child;
      if (child.nodeType === 11 && Array.isArray(child.children)) {
        for (const grand of child.children) this.appendChild(grand);
        child.children = [];
        return child;
      }
      child.parentNode = this;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
        child.parentElement = null;
        markDisconnected(child);
      }
      return child;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(evt) {
      const e = evt || {};
      if (!e.target) e.target = this;
      let stopped = false;
      e.stopPropagation = () => { stopped = true; };
      e.preventDefault = () => { e.defaultPrevented = true; };
      let cur = this;
      while (cur) {
        const fns = cur._listeners ? cur._listeners.get(e.type) || [] : [];
        for (const fn of fns) fn(e);
        if (stopped) break;
        cur = cur.parentNode;
      }
    },
    click() {
      this.dispatchEvent({ type: "click", target: this });
    },
    focus() {
      activeElementRef = this;
    },
    scrollIntoView() {},
    getBoundingClientRect() {
      return { left: 10, top: 10, right: 120, bottom: 40, width: 110, height: 30 };
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (c.nodeType === 1) {
            if (matchesSelector(c, sel)) out.push(c);
            walk(c);
          }
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (cur.nodeType === 1 && matchesSelector(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    _listeners: listeners,
    _attrs: attrs,
  };
  return node;
}

function markDisconnected(node) {
  if (!node) return;
  node.isConnected = false;
  for (const c of node.children || []) markDisconnected(c);
}

function matchesSelector(node, sel) {
  return sel.split(",").some((part) => {
    const s = part.trim();
    if (s.startsWith(".")) return node.classList.contains(s.slice(1));
    if (s.startsWith("#")) return node.id === s.slice(1);
    return node.tagName.toLowerCase() === s.toLowerCase();
  });
}

const byId = new Map();
const body = createElementMock("body");
function registerEl(tag, id, cls = "") {
  const node = createElementMock(tag, id);
  if (cls) node.className = cls;
  if (id) byId.set(id, node);
  body.appendChild(node);
  return node;
}

const tabIds = ["overview", "boss", "ui-designer", "dev", "qa", "ui-grader"];
const tabButtons = tabIds.map((t) => {
  const b = registerEl("button", `tab-${t}`, "tab-btn");
  b.setAttribute("data-tab", t);
  registerEl("div", `panel-tab-${t}`, "tab-panel");
  registerEl("span", `tab-status-${t}`, "badge");
  return b;
});

[
  ["span", "overall-health-badge"], ["time", "last-updated"],
  ["div", "live-refresh-pill"], ["button", "live-refresh-toggle"], ["span", "live-refresh-label"],
  ["select", "refresh-interval"], ["button", "refresh-btn"], ["div", "global-error-banner"],
  ["div", "boss-agent-core"], ["details", "boss-agent-details"],
  ["span", "boss-agent-details-meta"],
  ["div", "boss-tickets-panel"], ["span", "boss-tickets-summary"],
  ["span", "boss-tickets-status-badge"],
  ["div", "boss-tickets-notice"], ["div", "boss-tickets-status-bar"], ["div", "boss-ticket-list"],
  ["div", "boss-ticket-list-disclosure"], ["div", "boss-dialogue-empty"],
  ["div", "boss-dialogue-detail"],
  ["span", "boss-ticket-key"], ["span", "boss-ticket-project"], ["span", "boss-ticket-type"],
  ["span", "boss-ticket-status"], ["h3", "boss-ticket-title"], ["div", "boss-ticket-branch-row"],
  ["div", "boss-dialogue-thread"], ["span", "boss-dialogue-count"], ["div", "boss-dialogue-error"],
  ["div", "boss-ticket-description"], ["div", "boss-ticket-description-actions"],
  ["span", "workspaces-summary"], ["span", "workspaces-status-badge"], ["div", "workspaces-notice"],
  ["div", "workspaces-body"],
  ["span", "metrics-source"], ["span", "metrics-status-badge"],
  ["div", "metrics-notice"], ["div", "metrics-body"],
  ["span", "telemetry-summary"], ["span", "telemetry-status-badge"], ["div", "telemetry-notice"],
  ["select", "filter-project"], ["select", "filter-role"],
  ["select", "filter-crew"], ["select", "filter-status"],
  ["button", "filter-reset-btn"], ["tbody", "telemetry-table-body"],
  ["div", "telemetry-disclosure-bar"],
  ["span", "workloads-user"], ["span", "workloads-status-badge"], ["div", "workloads-notice"],
  ["span", "count-pytest"], ["span", "count-chromium"],
  ["span", "count-podman"], ["div", "workloads-list"],
  ["span", "footer-git-commit"], ["span", "footer-host-uptime"],
  ["div", "nostromo-tooltip", "nostromo-tooltip hidden"],
  ["div", "project-overview-backdrop", "project-modal-backdrop hidden"],
  ["div", "project-overview-modal", "project-modal"],
  ["h2", "project-modal-title"],
  ["span", "project-modal-service-badge", "badge badge-neutral"],
  ["a", "project-modal-open-app", "btn-primary project-modal-open-app hidden"],
  ["button", "project-modal-close", "btn-icon-ghost project-modal-close-btn"],
  ["div", "project-modal-error", "alert-banner alert-danger project-modal-error hidden"],
  ["div", "project-modal-body"],
  ["p", "project-modal-description"],
  ["div", "project-modal-git-body"],
  ["div", "project-modal-tickets-body"],
  ["button", "project-modal-view-boss"],
  ["div", "project-modal-crew-strip", "project-modal-crew-strip hidden"],
  ["div", "project-modal-downloads-body"],
].forEach(([tag, id, cls]) => registerEl(tag, id, cls || ""));

const documentMock = {
  body,
  get activeElement() { return activeElementRef; },
  getElementById(id) { return byId.get(id) || null; },
  createElement(tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? ""), children: [] }; },
  createDocumentFragment() {
    return {
      nodeType: 11,
      children: [],
      appendChild(c) { this.children.push(c); return c; },
    };
  },
  querySelectorAll(sel) {
    if (sel === ".tab-btn[data-tab]") return tabButtons;
    return body.querySelectorAll(sel);
  },
  querySelector(sel) {
    return body.querySelector(sel);
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchDocumentKeydown(evt) {
    const e = Object.assign(
      {
        type: "keydown",
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; },
      },
      evt
    );
    for (const fn of docListeners.get("keydown") || []) fn(e);
    return e;
  },
};

const fetchCalls = [];
let fetchMockImpl = async () => ({
  ok: false,
  status: 500,
  json: async () => ({ detail: "stub" }),
});

const windowMock = {
  document: documentMock,
  location: { hash: "#overview" },
  history: { replaceState(_s, _t, h) { windowMock.location.hash = String(h || ""); } },
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  matchMedia: () => ({ matches: false }),
  addEventListener() {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout(fn) { return 1; },
  clearTimeout() {},
  scrollTo() {},
  navigator: { userAgent: "node-test" },
};

const context = {
  window: windowMock,
  document: documentMock,
  console,
  URLSearchParams,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
  fetch: async (url, opts) => {
    fetchCalls.push(String(url));
    return fetchMockImpl(String(url), opts);
  },
};

const instrumentedJs = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, renderBossTicketList, renderBossTicketsOverview,
    openProjectOverviewModal, closeProjectOverviewModal, navigateToBossProjectFilter,
    handleGlobalKeydown,
  };
})();`
);

vm.runInNewContext(instrumentedJs, context);
const hq = windowMock.__hq;

(async () => {
"""
        + test_body_js
        + r"""
})().then((res) => {
  process.stdout.write(JSON.stringify({ ...res, innerHtmlAssignments }));
}).catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    proc = subprocess.run(
        [node_bin, "-e", preamble],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node VM failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    return json.loads(proc.stdout)


def test_workspace_cards_board_chips_ticket_counts_and_event_isolation(tmp_path: Path) -> None:
    """AC-2, DES-1..3, DES-6: Board chips, ticket counts, Boss filter chip, event isolation."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body = r"""
const pngs = Array.from({ length: 52 }, (_, i) => `screenshots/desktop-${i}.png`);
const ts = "2026-12-12T10:00:00Z";
const ticketsPayload = {
  status: "ok",
  source: "mock",
  total: 5,
  by_status: { open: 2, in_progress: 1, in_review: 0, blocked: 1, done: 1 },
  projects: ["nostromo-hq", "host-pulse"],
  tickets: [
    { id: 1, ticket_key: "TKT-0001", project: "nostromo-hq", type: "feature",
      title: "HQ Open 1", status: "open", created_at: ts, updated_at: ts },
    { id: 2, ticket_key: "TKT-0002", project: "nostromo-hq", type: "bug",
      title: "HQ Open 2", status: "open", created_at: ts, updated_at: ts },
    { id: 3, ticket_key: "TKT-0003", project: "nostromo-hq", type: "feature",
      title: "HQ Active", status: "in_progress", created_at: ts, updated_at: ts },
    { id: 4, ticket_key: "TKT-0004", project: "nostromo-hq", type: "bug",
      title: "HQ Blocked", status: "blocked", created_at: ts, updated_at: ts },
    { id: 5, ticket_key: "TKT-0005", project: "host-pulse", type: "feature",
      title: "HP Done", status: "done", created_at: ts, updated_at: ts },
  ],
};
hq.state.latestTickets = ticketsPayload;

hq.renderWorkspaces({
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 1,
  projects: [
    {
      name: "nostromo-hq",
      path: "/workspace/nostromo-hq",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 2,
      dirty_files: [{ status: "M", path: "app.js" }, { status: "??", path: "new.py" }],
      last_commit: {
        sha: "6259ec5abcdef",
        subject: "Latest change",
        timestamp: "2026-12-12T12:00:00Z",
        author: "Dev",
      },
      agent_board_files: [
        "SPEC.md",
        "DESIGN.md",
        "QA_REPORT.md",
        ".gitkeep",
        "screenshots/.gitkeep",
        ...pngs,
      ],
    },
    {
      name: "host-pulse",
      path: "/workspace/host-pulse",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      dirty_files: [],
      last_commit: null,
      agent_board_files: [".gitkeep", "SPEC.md"],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const hqCard = cards[0];
const hpCard = cards[1];

const hqCardText = hqCard.textContent;
const hasPngDump = hqCardText.includes(".png");
const hasGitkeep = hqCardText.includes(".gitkeep");
const docChips = hqCard.querySelectorAll(".board-doc-chip").map((n) => n.textContent);
const screenshotsCountText = hqCard.querySelector(".board-screenshots-count")?.textContent || "";

// Event isolation: clicking Dirty (2) must NOT open modal
const dirtyBtn = hqCard.querySelector(".dirty-pill-btn");
dirtyBtn.click();
const modalOpenAfterDirty = hq.state.projectModalOpen;
const dirtyExpanded = dirtyBtn.getAttribute("aria-expanded") === "true";

// Event isolation: clicking .agent-board summary and doc chip must NOT open modal
const boardSummary = hqCard.querySelector(".board-files-summary");
boardSummary.click();
const modalOpenAfterBoardSummary = hq.state.projectModalOpen;

const designChip = hqCard
  .querySelectorAll(".board-doc-chip")
  .find((b) => b.textContent === "DESIGN.md");
designChip.click();
const modalOpenAfterDocChip = hq.state.projectModalOpen;
const tabAfterDocChip = hq.state.activeTab;

// Inline ticket stats row
const hqTicketLinks = hqCard.querySelectorAll(".workspace-ticket-link").map((b) => b.textContent);
const hpTicketLinks = hpCard.querySelectorAll(".workspace-ticket-link").map((b) => b.textContent);

// Click "2 open" -> switches to #boss with project + open filter and never opens modal
hqCard.querySelector(".workspace-ticket-open").click();
const modalOpenAfterTicketClick = hq.state.projectModalOpen;
const tabAfterTicketClick = hq.state.activeTab;
const bossProjectFilter = hq.state.bossTicketProjectFilter;
const bossStatusFilter = hq.state.bossTicketStatusFilter;
const filterChipEl = hq.els.bossTicketsStatusBar.querySelector(".boss-project-filter-chip");
const filterChipText = filterChipEl ? filterChipEl.textContent : "";
const filteredBossCardsCount = hq.els.bossTicketList.querySelectorAll(".boss-ticket-card").length;

// Clicking clear project filter chip resets project filter
hq.els.bossTicketsStatusBar.querySelector(".boss-project-filter-chip").click();
const bossProjectFilterAfterClear = hq.state.bossTicketProjectFilter;
const chipAfterClear = hq.els.bossTicketsStatusBar.querySelector(".boss-project-filter-chip");

// Clicking empty whitespace on .workspace-ticket-stats and .board-files-row MUST open modal
const hpTicketStatsRow = hpCard.querySelector(".workspace-ticket-stats");
hpTicketStatsRow.click();
const modalOpenAfterTicketRowWhitespace = hq.state.projectModalOpen;
const modalProjectAfterTicketRowWhitespace = hq.state.projectModalProject;
hq.closeProjectOverviewModal({ restoreFocus: false });

const hpBoardRow = hpCard.querySelector(".board-files-row");
hpBoardRow.click();
const modalOpenAfterBoardRowWhitespace = hq.state.projectModalOpen;
const modalProjectAfterBoardRowWhitespace = hq.state.projectModalProject;
hq.closeProjectOverviewModal({ restoreFocus: false });

return {
  hasPngDump,
  hasGitkeep,
  docChips,
  screenshotsCountText,
  modalOpenAfterDirty,
  dirtyExpanded,
  modalOpenAfterBoardSummary,
  modalOpenAfterDocChip,
  tabAfterDocChip,
  hqTicketLinks,
  hpTicketLinks,
  modalOpenAfterTicketClick,
  tabAfterTicketClick,
  bossProjectFilter,
  bossStatusFilter,
  filterChipText,
  filteredBossCardsCount,
  bossProjectFilterAfterClear,
  hasChipAfterClear: Boolean(chipAfterClear),
  modalOpenAfterTicketRowWhitespace,
  modalProjectAfterTicketRowWhitespace,
  modalOpenAfterBoardRowWhitespace,
  modalProjectAfterBoardRowWhitespace,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["hasPngDump"] is False
    assert res["hasGitkeep"] is False
    assert res["docChips"] == ["SPEC.md", "DESIGN.md", "QA_REPORT.md"]
    assert res["screenshotsCountText"] == "52 screenshots"
    assert res["modalOpenAfterDirty"] is False
    assert res["dirtyExpanded"] is True
    assert res["modalOpenAfterBoardSummary"] is False
    assert res["modalOpenAfterDocChip"] is False
    assert res["tabAfterDocChip"] == "ui-designer"
    assert res["hqTicketLinks"] == ["2 open", "1 active", "1 blocked"]
    assert res["hpTicketLinks"] == ["0 open"]
    assert res["modalOpenAfterTicketClick"] is False
    assert res["tabAfterTicketClick"] == "boss"
    assert res["bossProjectFilter"] == "nostromo-hq"
    assert res["bossStatusFilter"] == "open"
    assert "Project: nostromo-hq" in res["filterChipText"]
    assert res["filteredBossCardsCount"] == 2
    assert res["bossProjectFilterAfterClear"] == ""
    assert res["hasChipAfterClear"] is False
    assert res["modalOpenAfterTicketRowWhitespace"] is True
    assert res["modalProjectAfterTicketRowWhitespace"] == "host-pulse"
    assert res["modalOpenAfterBoardRowWhitespace"] is True
    assert res["modalProjectAfterBoardRowWhitespace"] == "host-pulse"


def test_project_overview_modal_states_polling_and_keyboard(tmp_path: Path) -> None:
    """AC-3, AC-4, DES-4..7: Modal states, polling stability, Esc/backdrop/focus, R suppression."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    body = r"""
let refreshClicks = 0;
hq.els.refreshBtn.addEventListener("click", () => { refreshClicks += 1; });

const projectsPayload = {
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 0,
  projects: [
    {
      name: "yt-debloat", path: "/w/yt-debloat", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
    {
      name: "host-pulse", path: "/w/host-pulse", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
  ],
};
hq.renderWorkspaces(projectsPayload);

const runningOverview = {
  name: "yt-debloat",
  description: "Anti-bubble YouTube discovery engine.",
  service: {
    service_name: "yt-debloat.service",
    active: true,
    port: 8787,
    lan_url: "http://192.168.1.101:8787/",
    local_url: "http://127.0.0.1:8787/",
  },
  git: {
    is_git_repo: true,
    branch: "main",
    dirty: false,
    dirty_files_count: 0,
    last_commit: {
      short_sha: "abc1234",
      subject: "Ship v1",
      committed_at: "2026-12-12T17:00:00Z",
    },
  },
  tickets: {
    total: 5, open: 2, in_progress: 1, in_review: 0, blocked: 0, done: 2,
    active_crew: {
      crew_id: "Crew 1", ticket_key: "TKT-0099", stage: "DEV-C1", title: "Build drawer",
    },
  },
  downloads: [
    {
      id: "extension-zip",
      label: "Chrome/Browser Extension (.zip)",
      kind: "extension_zip",
      filename: "yt-debloat-extension.zip",
      size_bytes: 20480,
      download_url: "/api/projects/yt-debloat/download/extension-zip",
    },
  ],
};

fetchMockImpl = async (url) => {
  if (url === "/api/projects/yt-debloat") {
    return { ok: true, status: 200, json: async () => runningOverview };
  }
  if (url === "/api/projects/host-pulse") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "host-pulse",
        description: "CLI metrics probe.",
        service: null,
        git: {
          is_git_repo: true, branch: "main", dirty: false,
          dirty_files_count: 0, last_commit: null,
        },
        tickets: {
          total: 0, open: 0, in_progress: 0, in_review: 0,
          blocked: 0, done: 0, active_crew: null,
        },
        downloads: [],
      }),
    };
  }
  return { ok: false, status: 500, json: async () => ({ detail: "Server error" }) };
};

// 1. Click card to open Running project modal
const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
};
const ytCard = hq.els.workspacesBody.querySelectorAll(".workspace-card")[0];
ytCard.click();
await flush();

const runningBadge = hq.els.projectModalServiceBadge.textContent;
const openAppHidden = hq.els.projectModalOpenApp.classList.contains("hidden");
const openAppHref = hq.els.projectModalOpenApp.href;
const openAppRel = hq.els.projectModalOpenApp.rel;
const downloadLink = hq.els.projectModalDownloadsBody.querySelector(".project-download-link");
const downloadHref = downloadLink ? downloadLink.href : "";
const downloadAttr = downloadLink ? downloadLink.getAttribute("download") : "";
const crewStripVisible = !hq.els.projectModalCrewStrip.classList.contains("hidden");
const crewStripText = hq.els.projectModalCrewStrip.textContent;

// 2. Press 'r' while modal is open -> must be suppressed
documentMock.dispatchDocumentKeydown({ key: "r", target: documentMock.body });
const refreshClicksWhileOpen = refreshClicks;

// 3. Background polling re-renders workspaces -> modal must remain open!
hq.renderWorkspaces(projectsPayload);
const backdropEl = hq.els.projectOverviewBackdrop;
const stillOpenAfterPoll = hq.state.projectModalOpen && !backdropEl.classList.contains("hidden");

// 4. Press Escape -> closes modal and restores focus to replacement card
documentMock.dispatchDocumentKeydown({ key: "Escape", target: documentMock.body });
const closedAfterEsc = !hq.state.projectModalOpen && backdropEl.classList.contains("hidden");
const focusedEl = documentMock.activeElement;
const focusedProjectAfterEsc = focusedEl ? focusedEl.getAttribute("data-project") : "";

// 5. Press 'r' after closing -> works again
documentMock.dispatchDocumentKeydown({ key: "r", target: documentMock.body });
const refreshClicksAfterClose = refreshClicks;

// 6. Open CLI-only project via keyboard Enter -> CLI badge, Open App hidden, empty downloads
const hpCard = hq.els.workspacesBody.querySelectorAll(".workspace-card")[1];
hpCard.dispatchEvent({ type: "keydown", key: "Enter", target: hpCard });
await flush();

const cliBadge = hq.els.projectModalServiceBadge.textContent;
const cliOpenAppHidden = hq.els.projectModalOpenApp.classList.contains("hidden");
const cliDownloadsText = hq.els.projectModalDownloadsBody.textContent;

// 7. Click backdrop closes modal
backdropEl.dispatchEvent({ type: "click", target: backdropEl });
const closedAfterBackdrop = !hq.state.projectModalOpen;

// 8. Error state + Retry button
let attempt = 0;
fetchMockImpl = async () => {
  attempt += 1;
  if (attempt === 1) {
    return { ok: false, status: 500, json: async () => ({ detail: "Boom" }) };
  }
  return { ok: true, status: 200, json: async () => runningOverview };
};
hq.openProjectOverviewModal("yt-debloat", ytCard);
await flush();
const errorVisible = !hq.els.projectModalError.classList.contains("hidden");
const modalBodyHiddenOnError = hq.els.projectModalBody.classList.contains("hidden");
const modalBodyTextOnError =
  hq.els.projectModalGitBody.textContent +
  hq.els.projectModalTicketsBody.textContent +
  hq.els.projectModalDownloadsBody.textContent;
const retryBtn = hq.els.projectModalError.querySelector(".project-modal-retry-btn");
retryBtn.click();
await flush();
const errorClearedAfterRetry = hq.els.projectModalError.classList.contains("hidden");
const modalBodyVisibleAfterRetry = !hq.els.projectModalBody.classList.contains("hidden");

// 9. Click View in Boss -> closes modal and activates Boss tab with project filter
hq.els.projectModalViewBoss.click();
const modalClosedAfterViewBoss = !hq.state.projectModalOpen;
const tabAfterViewBoss = hq.state.activeTab;
const projectFilterAfterViewBoss = hq.state.bossTicketProjectFilter;

return {
  runningBadge,
  openAppHidden,
  openAppHref,
  openAppRel,
  downloadHref,
  downloadAttr,
  crewStripVisible,
  crewStripText,
  refreshClicksWhileOpen,
  stillOpenAfterPoll,
  closedAfterEsc,
  focusedProjectAfterEsc,
  refreshClicksAfterClose,
  cliBadge,
  cliOpenAppHidden,
  cliDownloadsText,
  closedAfterBackdrop,
  errorVisible,
  modalBodyHiddenOnError,
  modalBodyTextOnError,
  errorClearedAfterRetry,
  modalBodyVisibleAfterRetry,
  modalClosedAfterViewBoss,
  tabAfterViewBoss,
  projectFilterAfterViewBoss,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["runningBadge"] == "Running :8787"
    assert res["openAppHidden"] is False
    assert res["openAppHref"] == "http://192.168.1.101:8787/"
    assert res["openAppRel"] == "noopener noreferrer"
    assert res["downloadHref"] == "/api/projects/yt-debloat/download/extension-zip"
    assert res["downloadAttr"] == "yt-debloat-extension.zip"
    assert res["crewStripVisible"] is True
    assert "Crew 1 · TKT-0099" in res["crewStripText"]
    assert "Dev C1" in res["crewStripText"]
    assert res["refreshClicksWhileOpen"] == 0
    assert res["stillOpenAfterPoll"] is True
    assert res["closedAfterEsc"] is True
    assert res["focusedProjectAfterEsc"] == "yt-debloat"
    assert res["refreshClicksAfterClose"] == 1
    assert res["cliBadge"] == "CLI"
    assert res["cliOpenAppHidden"] is True
    assert res["cliDownloadsText"] == "No downloadable packages"
    assert res["closedAfterBackdrop"] is True
    assert res["errorVisible"] is True
    assert res["modalBodyHiddenOnError"] is True
    assert "Checking" not in res["modalBodyTextOnError"]
    assert res["errorClearedAfterRetry"] is True
    assert res["modalBodyVisibleAfterRetry"] is True
    assert res["modalClosedAfterViewBoss"] is True
    assert res["tabAfterViewBoss"] == "boss"
    assert res["projectFilterAfterViewBoss"] == "yt-debloat"


# ---------------------------------------------------------------------------
# AC-4: Static Asset Content-Hash Versioning, CSS Structure & WCAG AA Contrast
# ---------------------------------------------------------------------------


def test_static_assets_v27_modal_css_and_wcag_contrast(tmp_path: Path) -> None:
    """AC-4 & DES-4/7/8: hash parity, no-cache, zero title/innerHTML, CSS & WCAG AA >= 4.5:1."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"

    parser = _AssetHtmlParser()
    parser.feed(index_resp.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attr_tags == []
    for required_id in (
        "project-overview-backdrop",
        "project-overview-modal",
        "project-modal-title",
        "project-modal-service-badge",
        "project-modal-open-app",
        "project-modal-close",
        "project-modal-description",
        "project-modal-git-body",
        "project-modal-tickets-body",
        "project-modal-view-boss",
        "project-modal-crew-strip",
        "project-modal-downloads-body",
    ):
        assert required_id in parser.ids

    for versioned, unversioned in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_raw = client.get(unversioned)
        assert r_ver.status_code == 200
        assert r_raw.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_raw.headers.get("cache-control") == "no-cache"
        assert r_ver.content == r_raw.content
        assert versioned == f"{unversioned}?v={hashlib.sha256(r_raw.content).hexdigest()[:8]}"

    js = client.get("/static/app.js").text
    assert ".innerHTML" not in js
    assert 'setAttribute("title"' not in js

    css = client.get("/static/styles.css").text
    assert css.count("{") == css.count("}")

    modal_block = _extract_css_rule_block(css, ".project-modal")
    assert "max-width: 620px;" in modal_block
    assert "max-height: calc(100dvh - 32px);" in modal_block

    grid_block = _extract_css_rule_block(css, ".project-modal-status-grid")
    assert "repeat(2, minmax(0, 1fr))" in grid_block

    body_hidden_block = _extract_css_rule_block(css, ".project-modal-body.hidden")
    assert "display: none;" in body_hidden_block

    crew_mobile_match = re.search(
        r"@media\s*\(max-width:\s*640px\)\s*\{.*?"
        r"\.project-modal-crew-btn\s*\{[^}]*min-height:\s*(\d+)px;",
        css,
        re.DOTALL,
    )
    assert crew_mobile_match is not None
    assert int(crew_mobile_match.group(1)) >= 36

    # WCAG AA >= 4.5:1 checks on modal/card/chip palette pairs
    assert _contrast_ratio("#eef3f9", "#121a24") >= 4.5  # text-primary on bg-panel
    assert _contrast_ratio("#aec0d6", "#121a24") >= 4.5  # text-secondary on bg-panel
    assert _contrast_ratio("#93a7bf", "#182231") >= 4.5  # text-muted on bg-card
    assert _contrast_ratio("#ffffff", "#1763b0") >= 4.5  # Open App primary CTA
    assert (
        _contrast_ratio("#7dd3fc", "#122943") >= 4.5
    )  # Boss project filter chip & active crew strip
    assert _contrast_ratio("#5cb8ff", "#182231") >= 4.5  # View in Boss link on bg-card
