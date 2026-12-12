"""Deterministic backend, API, JS VM, CSS, and WCAG tests for TKT-0043."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    CgroupMetrics,
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    TicketsOverviewPayload,
    WorkloadsPayload,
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


def _find_node_binary() -> str:
    """Locate a local Node.js runtime (system PATH or Playwright's bundled driver)."""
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

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "title" in attr_map:
            self.title_attr_tags.append(tag)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


def _run_workspaces_vm(js: str, test_body_js: str) -> dict[str, Any]:
    """Execute app.js in a minimal Node VM DOM harness and return JSON result."""
    node_bin = _find_node_binary()
    preamble = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;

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
    _rect: { top: 120, left: 200, bottom: 150, right: 360, width: 160, height: 30 },
    get title() { return attrs.get("title") || ""; },
    set title(v) { attrs.set("title", String(v)); },
    get innerHTML() { return ""; },
    set innerHTML(_v) { innerHtmlAssignments += 1; },
    get outerHTML() { return ""; },
    set outerHTML(_v) { innerHtmlAssignments += 1; },
    insertAdjacentHTML() { innerHtmlAssignments += 1; },
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const t of String(v || "").split(/\s+/).filter(Boolean)) classes.add(t);
    },
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      for (const c of this.children) {
        c.parentNode = null;
        c.parentElement = null;
        c.isConnected = false;
      }
      this.children = [];
    },
    get firstChild() { return this.children[0] || null; },
    classList: {
      add(...ts) { for (const t of ts) classes.add(t); },
      remove(...ts) { for (const t of ts) classes.delete(t); },
      contains(t) { return classes.has(t); },
      toggle(t, force) {
        const shouldAdd = force === undefined ? !classes.has(t) : Boolean(force);
        if (shouldAdd) classes.add(t);
        else classes.delete(t);
        return shouldAdd;
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      child.parentNode = this;
      child.parentElement = this;
      child.isConnected = this.isConnected;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      child.parentNode = null;
      child.parentElement = null;
      const markDisconnected = (n) => {
        n.isConnected = false;
        for (const ch of n.children || []) markDisconnected(ch);
      };
      markDisconnected(child);
      return child;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      const ev = event || {};
      if (!ev.target) ev.target = this;
      if (!ev.preventDefault) ev.preventDefault = () => {};
      if (!ev.stopPropagation) ev.stopPropagation = () => {};
      for (const fn of listeners.get(ev.type) || []) fn(ev);
      return true;
    },
    click() {
      this.dispatchEvent({ type: "click", target: this });
    },
    getBoundingClientRect() { return this._rect; },
    matches() { return true; },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const ch of n.children || []) {
          if (matchesSelector(ch, sel)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    _attrs: attrs,
  };
  return node;
}

function matchesSelector(node, sel) {
  const s = String(sel || "").trim();
  if (!s) return false;
  if (s.startsWith(".")) return node.classList.contains(s.slice(1));
  if (s.startsWith("#")) return node.id === s.slice(1);
  return node.tagName.toLowerCase() === s.toLowerCase();
}

const byId = new Map();
const docListeners = new Map();
const bodyNode = createElementMock("body");
const tooltipEl = createElementMock("div", "nostromo-tooltip");
tooltipEl.className = "nostromo-tooltip hidden";
byId.set("nostromo-tooltip", tooltipEl);
bodyNode.appendChild(tooltipEl);

function getOrCreateById(id) {
  if (!byId.has(id)) {
    const el = createElementMock("div", id);
    byId.set(id, el);
    bodyNode.appendChild(el);
  }
  return byId.get(id);
}

const documentMock = {
  body: bodyNode,
  activeElement: null,
  getElementById(id) { return getOrCreateById(id); },
  querySelectorAll() { return []; },
  querySelector(sel) {
    if (sel === "#nostromo-tooltip") return tooltipEl;
    return null;
  },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createTextNode(text) {
    return { nodeType: 3, textContent: String(text ?? ""), children: [] };
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatchEvent(event) {
    for (const fn of docListeners.get(event.type) || []) fn(event);
  },
};

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  scrollY: 0,
  location: { hash: "", pathname: "/", search: "" },
  history: { replaceState() {} },
  addEventListener() {},
  matchMedia() { return { matches: false, addEventListener() {} }; },
  getSelection() { return null; },
  scrollTo() {},
  requestAnimationFrame(cb) { cb(); return 1; },
  setTimeout() { return 1; },
  clearTimeout() {},
  setInterval() { return 1; },
  clearInterval() {},
};

const instrumented = js.replace(
  /bindEvents\(\);\n\s*applyAutoRefreshSchedule\(\);\n\s*void refreshDashboard\(\);\n\}\)\(\);\s*$/,
  "globalThis.__hq = { state, els, renderWorkspaces, showDarkTooltip, " +
  "hideDarkTooltip, setCustomTooltip, buildDirtyPillTooltip, " +
  "dirtyStatusToneClass };\n})();\n"
);

const sandbox = {
  window: windowMock,
  document: documentMock,
  navigator: { userAgent: "node-test" },
  console,
  setTimeout() { return 1; },
  clearTimeout() {},
  setInterval() { return 1; },
  clearInterval() {},
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  URL,
  URLSearchParams,
  Intl,
  Date,
  Math,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Set,
  Map,
  RegExp,
  JSON,
  Error,
  Promise,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(instrumented, sandbox);
const hq = sandbox.__hq;
"""
    script = preamble + "\n" + test_body_js
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node VM failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_api_workspaces_and_dashboard_serialize_dirty_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-1 & AC-2: Both /api/workspaces and /api/dashboard serialize dirty_files cleanly."""
    workspace = tmp_path / "workspace"
    (workspace / "alpha-clean" / ".git").mkdir(parents=True)
    (workspace / "beta-dirty" / ".git").mkdir(parents=True)
    (workspace / "gamma-plain").mkdir(parents=True)

    def fake_git(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        repo_name = Path(cmd[2]).name
        subcmd = cmd[3:]
        if repo_name == "alpha-clean":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "main\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "aaaa1111\x1fClean commit\x1f2026-12-12T10:00:00+01:00\x1fAgent\n",
                    "",
                )
        if repo_name == "beta-dirty":
            if subcmd[:2] == ["symbolic-ref", "--short"]:
                return subprocess.CompletedProcess(cmd, 0, "feat/dirty-ui\n", "")
            if subcmd[:2] == ["status", "--porcelain"]:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    (
                        " M src/nostromo_hq/models.py\n"
                        "R  old.py -> new name.py\n"
                        "?? .agent-board/SPEC.md\n"
                    ),
                    "",
                )
            if subcmd[0] == "log":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    "bbbb2222\x1fDirty commit\x1f2026-12-12T11:00:00+01:00\x1fDev\n",
                    "",
                )
        raise AssertionError(f"Unexpected git command: {cmd}")

    monkeypatch.setattr(
        "nostromo_hq.collectors.workspaces._run_git",
        lambda repo, args, _t: fake_git(["git", "-C", str(repo), *args]),
    )
    monkeypatch.setattr("nostromo_hq.app.collect_app_commit", lambda _s: "eeea5bf")
    monkeypatch.setattr(
        "nostromo_hq.app.collect_metrics",
        lambda _s: MetricsPayload(
            status="ok",
            source="mock",
            cpu=CpuMetrics(
                load_1m=0.2,
                load_5m=0.2,
                load_15m=0.2,
                running_tasks=1,
                total_tasks=100,
                cpu_count=4,
            ),
            memory=MemoryMetrics(
                total_bytes=8_000_000_000,
                used_bytes=2_000_000_000,
                available_bytes=6_000_000_000,
                free_bytes=5_000_000_000,
                used_percent=25.0,
            ),
            disk=DiskMetrics(
                mount="/",
                total_bytes=100_000_000_000,
                used_bytes=20_000_000_000,
                free_bytes=80_000_000_000,
                used_percent=20.0,
            ),
            cgroup=CgroupMetrics(available=False),
        ),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_workloads",
        lambda _s: WorkloadsPayload(status="ok", user="agent"),
    )
    monkeypatch.setattr(
        "nostromo_hq.app.collect_tickets_overview",
        lambda _s: TicketsOverviewPayload(status="ok", source="mock"),
    )

    client = _make_client(tmp_path, workspace_dir=workspace)
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    ws_data = ws_resp.json()

    dash_resp = client.get("/api/dashboard")
    assert dash_resp.status_code == 200
    dash_ws = dash_resp.json()["workspaces"]

    for payload in (ws_data, dash_ws):
        assert payload["status"] == "ok"
        assert payload["total_projects"] == 3
        assert payload["dirty_projects"] == 1
        by_name = {p["name"]: p for p in payload["projects"]}

        assert by_name["alpha-clean"]["dirty"] is False
        assert by_name["alpha-clean"]["dirty_files_count"] == 0
        assert by_name["alpha-clean"]["dirty_files"] == []

        assert by_name["beta-dirty"]["dirty"] is True
        assert by_name["beta-dirty"]["dirty_files_count"] == 3
        assert by_name["beta-dirty"]["dirty_files"] == [
            {"status": "M", "path": "src/nostromo_hq/models.py"},
            {"status": "R", "path": "old.py -> new name.py"},
            {"status": "??", "path": ".agent-board/SPEC.md"},
        ]

        assert by_name["gamma-plain"]["is_git_repo"] is False
        assert by_name["gamma-plain"]["dirty"] is False
        assert by_name["gamma-plain"]["dirty_files"] == []


def test_workspace_dirty_pill_ui_interaction_caps_and_persistence(tmp_path: Path) -> None:
    """AC-3..AC-5: Interactive pill, dark tooltip, 15/50 caps, refresh persistence, cleanup."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    result = _run_workspaces_vm(
        js,
        r"""
function makeDirtyFiles(count) {
  const codes = ["M", "A", "D", "R", "??", "MM", "AM", "AD", "C", "UU"];
  const arr = [];
  for (let i = 0; i < count; i += 1) {
    arr.push({
      status: codes[i % codes.length],
      path: `src/pkg/file_${String(i).padStart(2, "0")}.py`,
    });
  }
  return arr;
}

function collectTitleAttrs(root) {
  const found = [];
  const walk = (n) => {
    if (n.hasAttribute && n.hasAttribute("title")) found.push(n.tagName);
    for (const ch of n.children || []) walk(ch);
  };
  walk(root);
  return found;
}

hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 5,
  dirty_projects: 3,
  projects: [
    {
      name: "clean-repo",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      dirty_files: [],
      last_commit: {
        sha: "1111111",
        subject: "Clean",
        author: "dev",
        timestamp: "2026-12-12T10:00:00Z",
      },
      agent_board_files: [],
    },
    {
      name: "plain-dir",
      is_git_repo: false,
      branch: null,
      dirty: false,
      dirty_files_count: 0,
      dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
    {
      name: "exact-15-repo",
      is_git_repo: true,
      branch: "feat/exact",
      dirty: true,
      dirty_files_count: 15,
      dirty_files: makeDirtyFiles(15),
      last_commit: {
        sha: "2222222",
        subject: "Fifteen",
        author: "dev",
        timestamp: "2026-12-12T10:00:00Z",
      },
      agent_board_files: [],
    },
    {
      name: "capped-63-repo",
      is_git_repo: true,
      branch: "feat/huge",
      dirty: true,
      dirty_files_count: 63,
      dirty_files: makeDirtyFiles(50),
      last_commit: {
        sha: "3333333",
        subject: "Many files",
        author: "dev",
        timestamp: "2026-12-12T10:00:00Z",
      },
      agent_board_files: [],
    },
    {
      name: "degraded-repo",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 3,
      dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const cleanCard = cards[0];
const plainCard = cards[1];
const exact15Card = cards[2];
const capped63Card = cards[3];
const degradedCard = cards[4];

// Clean and Non-Git remain non-interactive spans with zero dirty panels
const cleanHasBtn = cleanCard.querySelectorAll(".dirty-pill-btn").length;
const cleanHasPanel = cleanCard.querySelectorAll(".workspace-dirty-panel").length;
const cleanBadgeText = cleanCard.querySelector(".badge-ok").textContent;
const plainHasBtn = plainCard.querySelectorAll(".dirty-pill-btn").length;
const plainHasPanel = plainCard.querySelectorAll(".workspace-dirty-panel").length;
const plainBadgeText = plainCard.querySelector(".badge-neutral").textContent;

// Inspect 15-file card before and after click
const btn15 = exact15Card.querySelector(".dirty-pill-btn");
const panel15 = exact15Card.querySelector(".workspace-dirty-panel");
const before15 = {
  tag: btn15.tagName,
  type: btn15.type,
  expanded: btn15.getAttribute("aria-expanded"),
  controls: btn15.getAttribute("aria-controls"),
  panelId: panel15.id,
  panelHidden: panel15.classList.contains("hidden"),
  chevron: btn15.querySelector(".dirty-pill-chevron").textContent,
  tooltip: btn15.getAttribute("data-tooltip"),
  ariaLabel: btn15.getAttribute("aria-label"),
  itemCount: panel15.querySelectorAll(".workspace-dirty-item").length,
  moreNodeCount: panel15.querySelectorAll(".workspace-dirty-more").length,
};

// Show hover tooltip on btn15, then click to open -> tooltip must dismiss
hq.showDarkTooltip(btn15);
const tooltipVisibleBeforeClick = !tooltipEl.classList.contains("hidden");
btn15.click();
const tooltipHiddenAfterClick = tooltipEl.classList.contains("hidden");
const after15Open = {
  expanded: btn15.getAttribute("aria-expanded"),
  isExpandedClass: btn15.classList.contains("is-expanded"),
  panelHidden: panel15.classList.contains("hidden"),
  chevron: btn15.querySelector(".dirty-pill-chevron").textContent,
  tooltip: btn15.getAttribute("data-tooltip"),
  ariaLabel: btn15.getAttribute("aria-label"),
  headerText: panel15.querySelector(".workspace-dirty-header").textContent,
  tones: panel15.querySelectorAll(".workspace-dirty-status").slice(0, 10).map((s) => s.className),
};

// Inspect 63-file (50 backend-capped) card
const btn63 = capped63Card.querySelector(".dirty-pill-btn");
const panel63 = capped63Card.querySelector(".workspace-dirty-panel");
btn63.click();
const cap63 = {
  tooltipCollapsed: hq.buildDirtyPillTooltip(63, makeDirtyFiles(50), false),
  tooltipExpanded: btn63.getAttribute("data-tooltip"),
  itemCount: panel63.querySelectorAll(".workspace-dirty-item").length,
  moreText: panel63.querySelector(".workspace-dirty-more").textContent,
};

// Inspect degraded card (dirty_files: [])
const btnDeg = degradedCard.querySelector(".dirty-pill-btn");
const panelDeg = degradedCard.querySelector(".workspace-dirty-panel");
btnDeg.click();
const degradedInfo = {
  tooltip: btnDeg.getAttribute("data-tooltip"),
  emptyText: panelDeg.querySelector(".workspace-dirty-empty").textContent,
  panelHidden: panelDeg.classList.contains("hidden"),
};

// Inspect exact-5 vs 6-file tooltip math
const tip5 = hq.buildDirtyPillTooltip(5, makeDirtyFiles(5), false);
const tip6 = hq.buildDirtyPillTooltip(6, makeDirtyFiles(6), false);

// Hover btn15, then simulate 15s auto-refresh with updated files and cleaned repo
hq.showDarkTooltip(btn15);
hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 2,
  dirty_projects: 1,
  projects: [
    {
      name: "exact-15-repo",
      is_git_repo: true,
      branch: "feat/exact",
      dirty: true,
      dirty_files_count: 2,
      dirty_files: [
        { status: "M", path: "src/refreshed.py" },
        { status: "??", path: "notes.md" },
      ],
      last_commit: null,
      agent_board_files: [],
    },
    {
      name: "capped-63-repo",
      is_git_repo: true,
      branch: "feat/huge",
      dirty: false,
      dirty_files_count: 0,
      dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const tooltipHiddenAfterRefresh = tooltipEl.classList.contains("hidden");
const refreshedCards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const refreshed15Btn = refreshedCards[0].querySelector(".dirty-pill-btn");
const refreshed15Panel = refreshedCards[0].querySelector(".workspace-dirty-panel");
const refreshed63HasBtn = refreshedCards[1].querySelectorAll(".dirty-pill-btn").length;
const refreshed63StateCleared = !("capped-63-repo" in hq.state.workspaceDirtyExpanded);

// Now make capped-63-repo dirty again — should start collapsed because clean cleared state
hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 1,
  dirty_projects: 1,
  projects: [
    {
      name: "capped-63-repo",
      is_git_repo: true,
      branch: "feat/huge",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "M", path: "a.py" }],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});
const reDirty63Btn = hq.els.workspacesBody.querySelector(".dirty-pill-btn");
const reDirty63Expanded = reDirty63Btn.getAttribute("aria-expanded");

console.log(JSON.stringify({
  innerHtmlAssignments,
  titleAttrs: collectTitleAttrs(hq.els.workspacesBody),
  cleanHasBtn,
  cleanHasPanel,
  cleanBadgeText,
  plainHasBtn,
  plainHasPanel,
  plainBadgeText,
  before15,
  tooltipVisibleBeforeClick,
  tooltipHiddenAfterClick,
  after15Open,
  cap63,
  degradedInfo,
  tip5,
  tip6,
  tooltipHiddenAfterRefresh,
  refreshed15Expanded: refreshed15Btn.getAttribute("aria-expanded"),
  refreshed15PanelHidden: refreshed15Panel.classList.contains("hidden"),
  refreshed15Paths: refreshed15Panel
    .querySelectorAll(".workspace-dirty-path")
    .map((n) => n.textContent),
  refreshed63HasBtn,
  refreshed63StateCleared,
  reDirty63Expanded,
}));
""",
    )

    assert result["innerHtmlAssignments"] == 0
    assert result["titleAttrs"] == []
    assert result["cleanHasBtn"] == 0
    assert result["cleanHasPanel"] == 0
    assert result["cleanBadgeText"] == "Clean"
    assert result["plainHasBtn"] == 0
    assert result["plainHasPanel"] == 0
    assert result["plainBadgeText"] == "Non-Git"

    before15 = result["before15"]
    assert before15["tag"] == "BUTTON"
    assert before15["type"] == "button"
    assert before15["expanded"] == "false"
    assert before15["controls"] == before15["panelId"] == "workspace-dirty-panel-2"
    assert before15["panelHidden"] is True
    assert before15["chevron"] == "▸"
    assert "… +10 more" in before15["tooltip"]
    assert before15["tooltip"].endswith("Click to inspect")
    assert before15["itemCount"] == 15
    assert before15["moreNodeCount"] == 0

    assert result["tooltipVisibleBeforeClick"] is True
    assert result["tooltipHiddenAfterClick"] is True

    after15 = result["after15Open"]
    assert after15["expanded"] == "true"
    assert after15["isExpandedClass"] is True
    assert after15["panelHidden"] is False
    assert after15["chevron"] == "▾"
    assert after15["tooltip"].endswith("Click to hide")
    assert after15["ariaLabel"] == "Dirty (15) — hide dirty files"
    assert after15["headerText"] == "Dirty files (15)"
    # Verify tone mapping across codes = ["M", "A", "D", "R", "??", "MM", "AM", "AD", "C", "UU"]
    tones = after15["tones"]
    assert "is-modified" in tones[0]  # M
    assert "is-added" in tones[1]  # A
    assert "is-deleted" in tones[2]  # D
    assert "is-renamed" in tones[3]  # R
    assert "is-untracked" in tones[4]  # ??
    assert "is-modified" in tones[5]  # MM
    assert "is-modified" in tones[6]  # AM
    assert "is-deleted" in tones[7]  # AD
    assert "is-renamed" in tones[8]  # C
    assert "is-modified" in tones[9]  # UU

    cap63 = result["cap63"]
    assert cap63["itemCount"] == 15
    assert cap63["moreText"] == "… +48 more"
    assert "… +58 more" in cap63["tooltipCollapsed"]
    assert cap63["tooltipExpanded"].endswith("Click to hide")

    assert "… +" not in result["tip5"]
    assert result["tip5"].endswith("Click to inspect")
    assert "… +1 more" in result["tip6"]

    assert result["degradedInfo"]["emptyText"] == "File-level details unavailable."
    assert result["degradedInfo"]["panelHidden"] is False
    assert "Dirty files (3)" in result["degradedInfo"]["tooltip"]

    assert result["tooltipHiddenAfterRefresh"] is True
    assert result["refreshed15Expanded"] == "true"
    assert result["refreshed15PanelHidden"] is False
    assert result["refreshed15Paths"] == ["src/refreshed.py", "notes.md"]
    assert result["refreshed63HasBtn"] == 0
    assert result["refreshed63StateCleared"] is True
    assert result["reDirty63Expanded"] == "false"


def test_workspace_dirty_files_xss_and_prototype_pollution_safety(tmp_path: Path) -> None:
    """AC-5 & AC-6: XSS payloads and __proto__/constructor project keys stay completely safe."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    result = _run_workspaces_vm(
        js,
        r"""
hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 2,
  dirty_projects: 2,
  projects: [
    {
      name: "__proto__",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 3,
      dirty_files: [
        { status: "??", path: "<script>alert(1)</script>" },
        { status: "M", path: '<img src=x onerror=alert(1)>' },
        { status: "R", path: '" onclick="alert(1) -> dir/file with spaces.py' },
      ],
      last_commit: null,
      agent_board_files: [],
    },
    {
      name: "constructor",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "A", path: "safe.py" }],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const btns = hq.els.workspacesBody.querySelectorAll(".dirty-pill-btn");
// Before clicking, neither __proto__ nor constructor is treated as expanded!
const initiallyExpanded = btns.map((b) => b.getAttribute("aria-expanded"));
btns[0].click();
btns[1].click();
const expandedAfterClick = btns.map((b) => b.getAttribute("aria-expanded"));

const firstPanelPaths = hq.els.workspacesBody
  .querySelectorAll(".workspace-dirty-panel")[0]
  .querySelectorAll(".workspace-dirty-path")
  .map((n) => n.textContent);

const protoPolluted =
  ({}).polluted === true ||
  (Object.prototype.hasOwnProperty.call(Object.prototype, "__proto__") &&
    ({})["__proto__"] === true);

console.log(JSON.stringify({
  innerHtmlAssignments,
  initiallyExpanded,
  expandedAfterClick,
  firstPanelPaths,
  protoPolluted,
  mapHasNullProto: Object.getPrototypeOf(hq.state.workspaceDirtyExpanded) === null,
}));
""",
    )

    assert result["innerHtmlAssignments"] == 0
    assert result["initiallyExpanded"] == ["false", "false"]
    assert result["expandedAfterClick"] == ["true", "true"]
    assert result["firstPanelPaths"] == [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        '" onclick="alert(1) -> dir/file with spaces.py',
    ]
    assert result["protoPolluted"] is False
    assert result["mapHasNullProto"] is True


def test_dirty_files_css_tokens_wcag_contrast_and_v24_parity(tmp_path: Path) -> None:
    """AC-6 & DES-7/DES-8: hash parity, no-cache, CSS rules, no scroll traps, WCAG >= 4.5:1."""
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

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        p_resp = client.get(plain)
        assert v_resp.status_code == 200
        assert p_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert p_resp.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(p_resp.content).hexdigest()[:8]}"
        assert v_resp.text == p_resp.text

    css = client.get("/static/styles.css").text
    assert css.count("{") == css.count("}")

    btn_rule = _extract_css_rule_block(css, ".workspace-badges .dirty-pill-btn")
    assert "display: inline-flex;" in btn_rule
    assert "cursor: pointer;" in btn_rule

    focus_rule = _extract_css_rule_block(css, ".workspace-badges .dirty-pill-btn:focus-visible")
    assert "outline: 2px solid var(--accent);" in focus_rule

    panel_rule = _extract_css_rule_block(css, ".workspace-dirty-panel")
    assert "overflow-y: visible;" in panel_rule
    assert "max-height:" not in panel_rule
    assert "overflow-y: auto;" not in panel_rule

    list_rule = _extract_css_rule_block(css, ".workspace-dirty-list")
    assert "overflow-y: visible;" in list_rule
    assert "max-height:" not in list_rule
    assert "overflow-y: auto;" not in list_rule

    path_rule = _extract_css_rule_block(css, ".workspace-dirty-path")
    assert "overflow-wrap: anywhere;" in path_rule
    assert "min-width: 0;" in path_rule

    # Verify mobile media query contains touch-friendly >= 34px target for dirty button
    media_match = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{(.*)", css, re.DOTALL)
    assert media_match is not None
    mobile_css = media_match.group(1)
    assert ".workspace-badges .dirty-pill-btn" in mobile_css
    assert "min-height: 34px;" in mobile_css

    # Verify WCAG AA contrast >= 4.5:1 on all dirty-file surfaces & states
    contrast_pairs = [
        ("#fde047", "#36290c"),  # dirty-pill-btn rest
        ("#fef08a", "#473610"),  # dirty-pill-btn hover
        ("#fef08a", "#523e13"),  # dirty-pill-btn active
        ("#fde047", "#4a3811"),  # dirty-pill-btn expanded
        ("#eef3f9", "#0e151f"),  # file path on --bg-input
        ("#aec0d6", "#0e151f"),  # panel header on --bg-input
        ("#93a7bf", "#0e151f"),  # overflow / fallback on --bg-input
        ("#fde047", "#36290c"),  # status modified
        ("#86efac", "#103222"),  # status added
        ("#fca5a5", "#3b131b"),  # status deleted
        ("#7dd3fc", "#122943"),  # status renamed/copied
        ("#d6e2f0", "#1f2b3d"),  # status untracked
    ]
    for fg, bg in contrast_pairs:
        assert _contrast_ratio(fg, bg) >= 4.5, f"Contrast too low for {fg} on {bg}"
