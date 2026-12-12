"""QA GÖDEL Check adversarial & edge-case regression tests for TKT-0053."""

from __future__ import annotations

import io
import json
import shutil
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
            )
        )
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
      if (name === "href") this.href = "";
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
};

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
  setTimeout() { return 1; },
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
  fetch: async (url, opts) => fetchMockImpl(String(url), opts),
};

const instrumentedJs = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, renderBossTicketList, renderBossTicketsOverview,
    openProjectOverviewModal, closeProjectOverviewModal, navigateToBossProjectFilter,
    renderProjectModalData,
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
# GÖDEL Probe 4: Async Race Conditions, XSS URL Rejection & Keyboard Isolation
# ---------------------------------------------------------------------------


def test_qa_modal_async_race_unsafe_urls_keyboard_and_boss_filter_edge_cases(
    tmp_path: Path,
) -> None:
    """GÖDEL 4: Stale fetch drop, unsafe URL rejection, child keydown isolation, crew jump."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=27").text

    body = r"""
const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
};

const ts = "2026-12-12T10:00:00Z";
hq.state.latestTickets = {
  status: "ok",
  source: "mock",
  total: 3,
  by_status: { open: 0, in_progress: 1, in_review: 1, blocked: 0, done: 1 },
  projects: ["dual-proj", "yt-debloat"],
  tickets: [
    { id: 1, ticket_key: "TKT-0201", project: "dual-proj", type: "feature",
      title: "In progress", status: "in_progress", created_at: ts, updated_at: ts },
    { id: 2, ticket_key: "TKT-0202", project: "dual-proj", type: "feature",
      title: "In review", status: "in_review", created_at: ts, updated_at: ts },
    { id: 3, ticket_key: "TKT-0203", project: "yt-debloat", type: "bug",
      title: "Running crew ticket", status: "done", created_at: ts, updated_at: ts },
  ],
};

hq.renderWorkspaces({
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 1,
  projects: [
    {
      name: "dual-proj", path: "/w/dual-proj", is_git_repo: true, branch: "main",
      dirty: true, dirty_files_count: 1, dirty_files: [{ status: "M", path: "a.py" }],
      last_commit: null,
      agent_board_files: [".gitkeep", "DESIGN_CHECKUP.md", "SPEC.md"],
    },
    {
      name: "empty-proj", path: "/w/empty-proj", is_git_repo: false, branch: null,
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const dualCard = cards[0];
const emptyCard = cards[1];

// 1. Unrecognized doc (DESIGN_CHECKUP.md) & root .gitkeep must not appear as chips
const dualDocChips = dualCard.querySelectorAll(".board-doc-chip").map((n) => n.textContent);
const hasDesignCheckup = dualCard.textContent.includes("DESIGN_CHECKUP.md");

// 2. Keyboard isolation: Enter/Space on child controls must NOT open modal
const dirtyBtn = dualCard.querySelector(".dirty-pill-btn");
dirtyBtn.dispatchEvent({ type: "keydown", key: "Enter", target: dirtyBtn });
const specChip = dualCard.querySelector(".board-doc-chip");
specChip.dispatchEvent({ type: "keydown", key: " ", target: specChip });
const openLink = dualCard.querySelector(".workspace-ticket-open");
openLink.dispatchEvent({ type: "keydown", key: "Enter", target: openLink });
const modalOpenAfterChildKeys = hq.state.projectModalOpen;

// 3. Dual-active (in_progress + in_review) click sets project filter & keeps status=""
dualCard.querySelector(".workspace-ticket-active").click();
const dualBossProject = hq.state.bossTicketProjectFilter;
const dualBossStatus = hq.state.bossTicketStatusFilter;
const dualVisibleCount = hq.els.bossTicketList.querySelectorAll(".boss-ticket-card").length;

// 4. Zero-ticket project filter renders empty state AND retains clearable project chip
emptyCard.querySelector(".workspace-ticket-open").click();
const emptyChipPresent = Boolean(
  hq.els.bossTicketsStatusBar.querySelector(".boss-project-filter-chip")
);
const emptyListText = hq.els.bossTicketList.textContent;

// 5. Stale async fetch race condition: slow Project A must NOT overwrite fast Project B
let resolveSlowA;
let resolveSlowClosed;
fetchMockImpl = async (url) => {
  if (url === "/api/projects/slow-a") {
    return new Promise((resolve) => {
      resolveSlowA = () => resolve({
        ok: true,
        status: 200,
        json: async () => ({
          name: "slow-a", description: "Stale A", service: null,
          git: { is_git_repo: false }, tickets: { total: 0 }, downloads: [],
        }),
      });
    });
  }
  if (url === "/api/projects/fast-b") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "fast-b", description: "Fresh B", service: null,
        git: { is_git_repo: false }, tickets: { total: 0 }, downloads: [],
      }),
    };
  }
  if (url === "/api/projects/slow-closed") {
    return new Promise((resolve) => {
      resolveSlowClosed = () => resolve({
        ok: false,
        status: 500,
        json: async () => ({ detail: "Late failure" }),
      });
    });
  }
  return { ok: true, status: 200, json: async () => ({
    id: 3, ticket_key: "TKT-0203", project: "yt-debloat", type: "bug",
    title: "Running crew ticket", status: "done", description: "",
    created_at: ts, updated_at: ts, context_entries: [],
  }) };
};

hq.openProjectOverviewModal("slow-a", dualCard);
hq.openProjectOverviewModal("fast-b", emptyCard);
await flush();
resolveSlowA();
await flush();
const titleAfterRace = hq.els.projectModalTitle.textContent;
const descAfterRace = hq.els.projectModalDescription.textContent;

// Close before late failure resolves -> modal must stay closed & error stays hidden
hq.openProjectOverviewModal("slow-closed", dualCard);
hq.closeProjectOverviewModal({ restoreFocus: false });
resolveSlowClosed();
await flush();
const openAfterLateFail = hq.state.projectModalOpen;
const errorHiddenAfterLateFail = hq.els.projectModalError.classList.contains("hidden");

// 6. Unsafe URL injection in payload -> rejected (Open App hidden, unsafe downloads skipped)
hq.renderProjectModalData({
  name: "evil-test",
  description: "Testing URL guards",
  service: {
    service_name: "evil-test.service",
    active: true,
    port: 8080,
    lan_url: "javascript:alert(1)",
    local_url: "data:text/html,xss",
  },
  git: { is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null },
  tickets: {
    total: 1, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 1,
    active_crew: { crew_id: "Crew 2", ticket_key: "TKT-0203", stage: "qa_review", title: "Test" },
  },
  downloads: [
    { id: "bad1", label: "Bad 1", kind: "release_file", filename: "a.zip", size_bytes: 10,
      download_url: "javascript:alert(2)" },
    { id: "bad2", label: "Bad 2", kind: "release_file", filename: "b.zip", size_bytes: 10,
      download_url: "https://evil.example/b.zip" },
  ],
});

const unsafeOpenAppHidden = hq.els.projectModalOpenApp.classList.contains("hidden");
const unsafeOpenAppHref = hq.els.projectModalOpenApp.href;
const unsafeDownloadsText = hq.els.projectModalDownloadsBody.textContent;
const unsafeDownloadLinks = hq.els.projectModalDownloadsBody.querySelectorAll("a").length;
const crewStageText = hq.els.projectModalCrewStrip.textContent;

// 7. Clicking Active Crew strip closes modal & clears conflicting boss project filter
hq.state.projectModalOpen = true;
hq.state.bossTicketProjectFilter = "dual-proj";
hq.els.projectModalCrewStrip.querySelector(".project-modal-crew-btn").click();
await flush();
const modalOpenAfterCrewJump = hq.state.projectModalOpen;
const projectFilterAfterCrewJump = hq.state.bossTicketProjectFilter;
const tabAfterCrewJump = hq.state.activeTab;

return {
  dualDocChips,
  hasDesignCheckup,
  modalOpenAfterChildKeys,
  dualBossProject,
  dualBossStatus,
  dualVisibleCount,
  emptyChipPresent,
  emptyListText,
  titleAfterRace,
  descAfterRace,
  openAfterLateFail,
  errorHiddenAfterLateFail,
  unsafeOpenAppHidden,
  unsafeOpenAppHref,
  unsafeDownloadsText,
  unsafeDownloadLinks,
  crewStageText,
  modalOpenAfterCrewJump,
  projectFilterAfterCrewJump,
  tabAfterCrewJump,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["dualDocChips"] == ["SPEC.md"]
    assert res["hasDesignCheckup"] is False
    assert res["modalOpenAfterChildKeys"] is False
    assert res["dualBossProject"] == "dual-proj"
    assert res["dualBossStatus"] == ""
    assert res["dualVisibleCount"] == 2
    assert res["emptyChipPresent"] is True
    assert "No tickets match" in res["emptyListText"]
    assert res["titleAfterRace"] == "fast-b"
    assert res["descAfterRace"] == "Fresh B"
    assert res["openAfterLateFail"] is False
    assert res["errorHiddenAfterLateFail"] is True
    assert res["unsafeOpenAppHidden"] is True
    assert res["unsafeOpenAppHref"] == ""
    assert res["unsafeDownloadsText"] == "No downloadable packages"
    assert res["unsafeDownloadLinks"] == 0
    assert "Qa Review" in res["crewStageText"]
    assert "qa_review" not in res["crewStageText"]
    assert res["modalOpenAfterCrewJump"] is False
    assert res["projectFilterAfterCrewJump"] == ""
    assert res["tabAfterCrewJump"] == "boss"


# ---------------------------------------------------------------------------
# GÖDEL Probe 5 (Cycle 2): Card Bubbling vs Child Isolation & Nested Dotfiles
# ---------------------------------------------------------------------------


def test_qa_cycle2_card_bubbling_isolation_and_nested_dotfile_boundaries(
    tmp_path: Path,
) -> None:
    """GÖDEL 5: Card whitespace bubbles cleanly while all nested child controls stay isolated."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=27").text

    body = r"""
fetchMockImpl = async (url) => ({
  ok: true,
  status: 200,
  json: async () => ({
    name: decodeURIComponent(url.split("/").pop()),
    description: "Stub overview",
    service: null,
    git: {
      is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
    },
    tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
    downloads: [],
  }),
});

const ts = "2026-12-12T12:00:00Z";
hq.state.latestTickets = {
  status: "ok",
  source: "mock",
  total: 3,
  by_status: { open: 1, in_progress: 1, in_review: 0, blocked: 1, done: 0 },
  projects: ["rich-proj"],
  tickets: [
    { id: 1, ticket_key: "TKT-0301", project: "rich-proj", type: "feature",
      title: "Open", status: "open", created_at: ts, updated_at: ts },
    { id: 2, ticket_key: "TKT-0302", project: "rich-proj", type: "feature",
      title: "Active", status: "in_progress", created_at: ts, updated_at: ts },
    { id: 3, ticket_key: "TKT-0303", project: "rich-proj", type: "bug",
      title: "Blocked", status: "blocked", created_at: ts, updated_at: ts },
  ],
};

hq.renderWorkspaces({
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 4,
  dirty_projects: 1,
  projects: [
    {
      name: "rich-proj", path: "/w/rich-proj", is_git_repo: true, branch: "main",
      dirty: true, dirty_files_count: 1, dirty_files: [{ status: "M", path: "app.py" }],
      last_commit: null,
      agent_board_files: [
        "SPEC.md",
        "screenshots/.gitkeep",
        "screenshots/.thumb.jpg",
        "screenshots/real.png",
      ],
    },
    {
      name: "inline-proj", path: "/w/inline-proj", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: ["QA_REPORT.md"],
    },
    {
      name: "dotfiles-only", path: "/w/dotfiles-only", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: ["screenshots/.gitkeep", ".hidden/cap.png", "screenshots/.DS_Store"],
    },
    {
      name: "empty-board", path: "/w/empty-board", is_git_repo: false, branch: null,
      dirty: false, dirty_files_count: 0, dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const [richCard, inlineCard, dotfilesCard, emptyCard] = cards;

// 1. Nested dotfiles excluded BEFORE screenshot counting
const richDocsText = richCard.querySelector(".board-docs-panel").textContent;
const dotfilesDocsText = dotfilesCard.querySelector(".board-docs-panel").textContent;
const dotfilesHasScreenshotBadge = Boolean(
  dotfilesCard.querySelector(".board-screenshots-count")
);

// 2. Non-interactive whitespace & labels MUST bubble to card and open modal
richCard.querySelector(".workspace-ticket-sep").click();
const openedFromTicketSep =
  hq.state.projectModalOpen && hq.state.projectModalProject === "rich-proj";
hq.closeProjectOverviewModal({ restoreFocus: false });

richCard.querySelector(".workspace-ticket-stats").click();
const openedFromTicketRow =
  hq.state.projectModalOpen && hq.state.projectModalProject === "rich-proj";
hq.closeProjectOverviewModal({ restoreFocus: false });

emptyCard.querySelector(".board-files-row").click();
const openedFromEmptyBoardRow =
  hq.state.projectModalOpen && hq.state.projectModalProject === "empty-board";
hq.closeProjectOverviewModal({ restoreFocus: false });

emptyCard.querySelector(".panel-meta").click();
const openedFromNoneLabel =
  hq.state.projectModalOpen && hq.state.projectModalProject === "empty-board";
hq.closeProjectOverviewModal({ restoreFocus: false });

// 3. Interactive child controls (including child spans inside <summary>) MUST NOT open modal
const summaryLabelChild = richCard.querySelector(".board-files-summary").children[0];
summaryLabelChild.click();
const modalAfterSummaryChild = hq.state.projectModalOpen;

richCard.querySelector(".dirty-pill-btn").click();
const modalAfterDirtyBtn = hq.state.projectModalOpen;
richCard.querySelector(".workspace-dirty-panel").click();
const modalAfterDirtyPanel = hq.state.projectModalOpen;

richCard.querySelector(".board-doc-chip").click();
const modalAfterDisclosureChip = hq.state.projectModalOpen;

inlineCard.querySelector(".board-doc-chip").click();
const modalAfterInlineChip = hq.state.projectModalOpen;

richCard.querySelector(".workspace-ticket-blocked").click();
const modalAfterBlockedBtn = hq.state.projectModalOpen;
const bossFilterAfterBlocked = {
  project: hq.state.bossTicketProjectFilter,
  status: hq.state.bossTicketStatusFilter,
};

return {
  richDocsText,
  dotfilesDocsText,
  dotfilesHasScreenshotBadge,
  openedFromTicketSep,
  openedFromTicketRow,
  openedFromEmptyBoardRow,
  openedFromNoneLabel,
  modalAfterSummaryChild,
  modalAfterDirtyBtn,
  modalAfterDirtyPanel,
  modalAfterDisclosureChip,
  modalAfterInlineChip,
  modalAfterBlockedBtn,
  bossFilterAfterBlocked,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert "SPEC.md" in res["richDocsText"]
    assert "1 screenshot" in res["richDocsText"]
    assert "2 screenshots" not in res["richDocsText"]
    assert ".gitkeep" not in res["richDocsText"]
    assert ".thumb.jpg" not in res["richDocsText"]
    assert res["dotfilesDocsText"] == "None"
    assert res["dotfilesHasScreenshotBadge"] is False
    assert res["openedFromTicketSep"] is True
    assert res["openedFromTicketRow"] is True
    assert res["openedFromEmptyBoardRow"] is True
    assert res["openedFromNoneLabel"] is True
    assert res["modalAfterSummaryChild"] is False
    assert res["modalAfterDirtyBtn"] is False
    assert res["modalAfterDirtyPanel"] is False
    assert res["modalAfterDisclosureChip"] is False
    assert res["modalAfterInlineChip"] is False
    assert res["modalAfterBlockedBtn"] is False
    assert res["bossFilterAfterBlocked"] == {"project": "rich-proj", "status": "blocked"}


# ---------------------------------------------------------------------------
# GÖDEL Probe 6 (Cycle 2): Modal Error Lifecycle, Retry Races & Post-Poll Focus
# ---------------------------------------------------------------------------


def test_qa_cycle2_modal_error_lifecycle_races_and_post_poll_focus_restore(
    tmp_path: Path,
) -> None:
    """GÖDEL 6: Non-JSON 502 error cleanup, Retry race drop, reopen recovery, post-poll focus."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js?v=27").text

    body = r"""
const flush = async () => {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
};

const workspacesFixture = {
  status: "ok",
  workspace_dir: "/workspace",
  total_projects: 2,
  dirty_projects: 0,
  projects: [
    {
      name: "proj-a", path: "/w/proj-a", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
    {
      name: "proj-b", path: "/w/proj-b", is_git_repo: true, branch: "main",
      dirty: false, dirty_files_count: 0, dirty_files: [], last_commit: null,
      agent_board_files: [],
    },
  ],
};

hq.renderWorkspaces(workspacesFixture);
const firstCardA = hq.els.workspacesBody.querySelectorAll(".workspace-card")[0];
const firstCardB = hq.els.workspacesBody.querySelectorAll(".workspace-card")[1];

let mode = "rich";
let rejectSlowRetry1 = null;

fetchMockImpl = async (url) => {
  if (mode === "rich") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "proj-a",
        description: "Healthy app description.",
        service: {
          service_name: "proj-a.service",
          active: true,
          port: 8787,
          lan_url: "http://192.168.1.50:8787/",
          local_url: "http://127.0.0.1:8787/",
        },
        git: {
          is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
        },
        tickets: {
          total: 2, open: 1, in_progress: 1, in_review: 0, blocked: 0, done: 0,
          active_crew: {
            crew_id: "Crew 1", ticket_key: "TKT-0053", stage: "qa_review", title: "QA",
          },
        },
        downloads: [
          {
            id: "extension-zip",
            label: "Chrome/Browser Extension (.zip)",
            kind: "extension_zip",
            filename: "proj-a-extension.zip",
            size_bytes: 2048,
            download_url: "/api/projects/proj-a/download/extension-zip",
          },
        ],
      }),
    };
  }
  if (mode === "html-502") {
    return {
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError("Unexpected token < in JSON");
      },
    };
  }
  if (mode === "retry-race-1") {
    mode = "retry-race-2";
    return new Promise((_resolve, reject) => {
      rejectSlowRetry1 = () => reject(new TypeError("Stale network reset"));
    });
  }
  if (mode === "retry-race-2") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        name: "proj-a",
        description: "Recovered after double retry.",
        service: null,
        git: {
          is_git_repo: true, branch: "main", dirty: false, dirty_files_count: 0, last_commit: null,
        },
        tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
        downloads: [],
      }),
    };
  }
  return {
    ok: true,
    status: 200,
    json: async () => ({
      name: decodeURIComponent(url.split("/").pop()),
      description: "Fresh project B loaded.",
      service: null,
      git: { is_git_repo: false },
      tickets: { total: 0, open: 0, in_progress: 0, in_review: 0, blocked: 0, done: 0 },
      downloads: [],
    }),
  };
};

// 1. Load rich modal, close it, then reopen under non-JSON 502 error
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();
const loadedHadCrew = !hq.els.projectModalCrewStrip.classList.contains("hidden");
const loadedHadOpenApp = !hq.els.projectModalOpenApp.classList.contains("hidden");
hq.closeProjectOverviewModal({ restoreFocus: false });

mode = "html-502";
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();

const errorBannerText = hq.els.projectModalError.textContent;
const bodyHiddenOn502 = hq.els.projectModalBody.classList.contains("hidden");
const openAppHiddenOn502 = hq.els.projectModalOpenApp.classList.contains("hidden");
const openAppHrefOn502 = hq.els.projectModalOpenApp.href;
const crewHiddenOn502 = hq.els.projectModalCrewStrip.classList.contains("hidden");
const staleBodyTextOn502 =
  hq.els.projectModalGitBody.textContent +
  hq.els.projectModalTicketsBody.textContent +
  hq.els.projectModalCrewStrip.textContent +
  hq.els.projectModalDownloadsBody.textContent;

// 2. Rapid Retry double-click: Retry #1 fails late, Retry #2 succeeds first -> must stay healthy
mode = "retry-race-1";
const retryBtn = hq.els.projectModalError.querySelector(".project-modal-retry-btn");
retryBtn.click();
retryBtn.click();
await flush();
rejectSlowRetry1();
await flush();

const bodyVisibleAfterRetryRace = !hq.els.projectModalBody.classList.contains("hidden");
const errorHiddenAfterRetryRace = hq.els.projectModalError.classList.contains("hidden");
const descAfterRetryRace = hq.els.projectModalDescription.textContent;

// 3. Error -> Escape close -> Reopen healthy proj-b restores body cleanly
mode = "html-502";
hq.closeProjectOverviewModal({ restoreFocus: false });
hq.openProjectOverviewModal("proj-a", firstCardA);
await flush();
const escListeners = docListeners.get("keydown") || [];
for (const fn of escListeners) fn({ key: "Escape", target: documentMock.body });
const closedByEscFromError = !hq.state.projectModalOpen;

mode = "healthy-b";
hq.openProjectOverviewModal("proj-b", firstCardB);
await flush();
const bodyVisibleOnReopenB = !hq.els.projectModalBody.classList.contains("hidden");
const errorHiddenOnReopenB = hq.els.projectModalError.classList.contains("hidden");
const titleOnReopenB = hq.els.projectModalTitle.textContent;

// 4. Background poll replaces card DOM nodes while modal is open -> Escape focuses NEW card
hq.renderWorkspaces(workspacesFixture);
const oldCardDisconnected = firstCardB.isConnected === false;
const newCardB = hq.els.workspacesBody.querySelectorAll(".workspace-card")[1];
const modalStillOpenAfterPoll = hq.state.projectModalOpen;
for (const fn of escListeners) fn({ key: "Escape", target: documentMock.body });
const focusRestoredToNewCardB = activeElementRef === newCardB;

return {
  loadedHadCrew,
  loadedHadOpenApp,
  errorBannerText,
  bodyHiddenOn502,
  openAppHiddenOn502,
  openAppHrefOn502,
  crewHiddenOn502,
  staleBodyTextOn502,
  bodyVisibleAfterRetryRace,
  errorHiddenAfterRetryRace,
  descAfterRetryRace,
  closedByEscFromError,
  bodyVisibleOnReopenB,
  errorHiddenOnReopenB,
  titleOnReopenB,
  oldCardDisconnected,
  modalStillOpenAfterPoll,
  focusRestoredToNewCardB,
};
"""
    res = _run_app_js_vm(js, body)
    assert res["innerHtmlAssignments"] == 0
    assert res["loadedHadCrew"] is True
    assert res["loadedHadOpenApp"] is True
    assert "HTTP 502" in res["errorBannerText"]
    assert res["bodyHiddenOn502"] is True
    assert res["openAppHiddenOn502"] is True
    assert res["openAppHrefOn502"] == ""
    assert res["crewHiddenOn502"] is True
    assert res["staleBodyTextOn502"] == ""
    assert res["bodyVisibleAfterRetryRace"] is True
    assert res["errorHiddenAfterRetryRace"] is True
    assert res["descAfterRetryRace"] == "Recovered after double retry."
    assert res["closedByEscFromError"] is True
    assert res["bodyVisibleOnReopenB"] is True
    assert res["errorHiddenOnReopenB"] is True
    assert res["titleOnReopenB"] == "proj-b"
    assert res["oldCardDisconnected"] is True
    assert res["modalStillOpenAfterPoll"] is True
    assert res["focusRestoredToNewCardB"] is True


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
            DashboardSettings(workspace_dir=ws_dir),
            "safe-alias",
            "dist--dist--bundle.tar.gz\n",
        )
    assert exc_info.value.status_code == 400
    lf_resp = client.get("/api/projects/safe-alias/download/dist--dist--bundle.tar.gz%0A")
    if lf_resp.status_code == 200:
        cd = lf_resp.headers.get("content-disposition", "")
        assert "\n" not in cd and "\r" not in cd
        assert cd == 'attachment; filename="dist--bundle.tar.gz"'
