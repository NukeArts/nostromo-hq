"""QA GÖDEL Check adversarial & edge-case tests for TKT-0043."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors._git_trust import GIT_HARDENING_FLAGS
from nostromo_hq.collectors.workspaces import (
    MAX_DIRTY_FILES,
    _parse_porcelain_line,
    collect_workspaces,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import DirtyFileEntry
from tests._test_helpers import find_node_binary as _find_node_binary


def _make_client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
                allow_insecure_bind=True,
            )
        )
    )


def _run_workspaces_vm(js: str, test_body_js: str) -> dict[str, Any]:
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
    click() { this.dispatchEvent({ type: "click", target: this }); },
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
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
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
  querySelector(sel) { return sel === "#nostromo-tooltip" ? tooltipEl : null; },
  createElement(tag) { return createElementMock(tag); },
  createElementNS(_ns, tag) { return createElementMock(tag); },
  createTextNode(text) { return { nodeType: 3, textContent: String(text ?? ""), children: [] }; },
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


def _run_real_git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "QA Tester",
        "GIT_AUTHOR_EMAIL": "qa@example.com",
        "GIT_COMMITTER_NAME": "QA Tester",
        "GIT_COMMITTER_EMAIL": "qa@example.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"git {args} failed in {repo}: {proc.stderr}"


def _init_real_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    _run_real_git(repo, "init", "-b", "main")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    _run_real_git(repo, "add", "a.txt")
    _run_real_git(repo, "commit", "-m", "Initial commit")


def test_real_git_leading_space_first_line_worktree_and_no_uall_expansion(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Unmocked git repos — line-0 space, worktree .git file, no -uall."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    # 1. Single unstaged modification: stdout literally begins with " M a.txt\n"
    first_space_repo = workspace / "alpha-first-space"
    _init_real_repo(first_space_repo)
    (first_space_repo / "a.txt").write_text("modified\n", encoding="utf-8")

    # 2. Mixed real porcelain statuses + untracked dir with 10 nested files (no -uall)
    mixed_repo = workspace / "beta-mixed"
    _init_real_repo(mixed_repo)
    (mixed_repo / "old name.py").write_text("v1\n", encoding="utf-8")
    (mixed_repo / "remove_me.py").write_text("bye\n", encoding="utf-8")
    (mixed_repo / "both.py").write_text("orig\n", encoding="utf-8")
    _run_real_git(mixed_repo, "add", ".")
    _run_real_git(mixed_repo, "commit", "-m", "Baseline files")

    (mixed_repo / "both.py").write_text("staged\n", encoding="utf-8")
    _run_real_git(mixed_repo, "add", "both.py")
    (mixed_repo / "both.py").write_text("staged+unstaged\n", encoding="utf-8")
    (mixed_repo / "staged_new.py").write_text("new\n", encoding="utf-8")
    _run_real_git(mixed_repo, "add", "staged_new.py")
    (mixed_repo / "remove_me.py").unlink()
    _run_real_git(mixed_repo, "mv", "old name.py", "new name.py")
    untracked_dir = mixed_repo / "huge_untracked"
    untracked_dir.mkdir()
    for idx in range(10):
        (untracked_dir / f"item_{idx}.txt").write_text("noise\n", encoding="utf-8")

    # 3. Real git repo with a .git pointer FILE confined inside the project directory
    wt_dir = workspace / "gamma-worktree"
    wt_dir.mkdir(parents=True)
    _run_real_git(
        wt_dir,
        "init",
        "-b",
        "feat/wt",
        f"--separate-git-dir={wt_dir / '.git-internal'}",
    )
    (wt_dir / ".gitignore").write_text(".git-internal/\n", encoding="utf-8")
    (wt_dir / "a.txt").write_text("base\n", encoding="utf-8")
    _run_real_git(wt_dir, "add", ".gitignore", "a.txt")
    _run_real_git(wt_dir, "commit", "-m", "Initial commit")
    assert (wt_dir / ".git").is_file()
    (wt_dir / "a.txt").write_text("dirty in worktree\n", encoding="utf-8")

    # 4. Real repo with 57 dirty files (>50 cap)
    many_repo = workspace / "delta-many"
    _init_real_repo(many_repo)
    for idx in range(57):
        (many_repo / f"f_{idx:03d}.txt").write_text(f"{idx}\n", encoding="utf-8")

    result = collect_workspaces(
        DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    )
    assert result.status == "ok"
    assert result.total_projects == 4
    assert result.dirty_projects == 4

    by_name = {p.name: p for p in result.projects}

    # Verify line-0 leading space did NOT strip status or eat first char of filename
    alpha = by_name["alpha-first-space"]
    assert alpha.dirty is True
    assert alpha.dirty_files_count == 1
    assert alpha.dirty_files == [DirtyFileEntry(status="M", path="a.txt")]

    # Verify mixed statuses and NO -uall expansion of huge_untracked/
    beta = by_name["beta-mixed"]
    assert beta.dirty is True
    assert beta.dirty_files_count == 5
    beta_pairs = {(e.status, e.path) for e in beta.dirty_files}
    assert ("MM", "both.py") in beta_pairs
    assert ("A", "staged_new.py") in beta_pairs
    assert ("D", "remove_me.py") in beta_pairs
    assert ("??", "huge_untracked/") in beta_pairs
    assert any(e.status == "R" and "new name.py" in e.path for e in beta.dirty_files)
    assert not any("item_0.txt" in e.path for e in beta.dirty_files)

    # Verify linked git worktree (.git file) is detected and parsed
    gamma = by_name["gamma-worktree"]
    assert gamma.is_git_repo is True
    assert gamma.branch == "feat/wt"
    assert gamma.dirty is True
    assert gamma.dirty_files == [DirtyFileEntry(status="M", path="a.txt")]

    # Verify real 57-file cap
    delta = by_name["delta-many"]
    assert delta.dirty is True
    assert delta.dirty_files_count == 57
    assert len(delta.dirty_files) == MAX_DIRTY_FILES == 50


def test_porcelain_parser_edge_boundaries_crlf_and_blank_path_under_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GÖDEL Probe 2: 1-char path, leading-space path, CRLF, quoted path, blank-path."""
    assert _parse_porcelain_line("") is None
    assert _parse_porcelain_line("   ") is None
    assert _parse_porcelain_line(" M   ") is None
    assert _parse_porcelain_line(" M a") == DirtyFileEntry(status="M", path="a")
    assert _parse_porcelain_line("??  leading.txt") == DirtyFileEntry(
        status="??", path=" leading.txt"
    )
    assert _parse_porcelain_line("?? a -> b.txt") == DirtyFileEntry(status="??", path="a -> b.txt")
    assert _parse_porcelain_line('?? "weird \\"name\\".py"') == DirtyFileEntry(
        status="??", path='"weird \\"name\\".py"'
    )

    workspace = tmp_path / "workspace"
    (workspace / "crlf-cap" / ".git").mkdir(parents=True)

    # 1 blank-path malformed line + 51 valid lines with CRLF -> collects 50 valid entries
    raw_lines = [" M   "] + [f" M f_{idx:03d}.py" for idx in range(51)]
    crlf_stdout = "\r\n".join(raw_lines) + "\r\n"

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert tuple(cmd[3 : 3 + len(GIT_HARDENING_FLAGS)]) == GIT_HARDENING_FLAGS
        subcmd = cmd[3 + len(GIT_HARDENING_FLAGS) :]
        if subcmd[:2] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(cmd, 0, "main\r\n", "")
        if subcmd[:2] == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, crlf_stdout, "")
        if subcmd[0] == "log":
            return subprocess.CompletedProcess(cmd, 128, "", "no commits")
        raise AssertionError(f"Unexpected git cmd: {cmd}")

    monkeypatch.setattr("nostromo_hq.collectors.workspaces.subprocess.run", fake_run)

    result = collect_workspaces(
        DashboardSettings(workspace_dir=workspace, allow_insecure_bind=True)
    )
    proj = result.projects[0]
    assert proj.dirty is True
    assert proj.dirty_files_count == 52
    assert len(proj.dirty_files) == 50
    assert proj.dirty_files[0] == DirtyFileEntry(status="M", path="f_000.py")
    assert proj.dirty_files[-1] == DirtyFileEntry(status="M", path="f_049.py")


def test_frontend_payload_paradoxes_partial_truncation_and_inconsistent_counts(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Omitted/partial/malformed dirty_files and inconsistent counts stay sound."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    result = _run_workspaces_vm(
        js,
        r"""
const twentyEntries = Array.from({ length: 20 }, (_, i) => ({
  status: "M",
  path: `src/item_${i}.py`,
}));

hq.renderWorkspaces({
  status: "ok",
  error: null,
  total_projects: 6,
  dirty_projects: 5,
  projects: [
    // 0: legacy payload with dirty_files omitted completely (undefined)
    {
      name: "legacy-omitted",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 4,
      last_commit: null,
      agent_board_files: [],
    },
    // 1: partial & malformed entries (10 total, only 2 valid entries survive normalization)
    {
      name: "partial-malformed",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 10,
      dirty_files: [
        null,
        42,
        { status: "M", path: "" },
        { status: "M", path: null },
        { status: null, path: "a.py" },
        { status: "   ", path: "b.py" },
      ],
      last_commit: null,
      agent_board_files: [],
    },
    // 2: inconsistent dirty=true with count=0 -> non-interactive span, no button
    {
      name: "zero-count-dirty",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 0,
      dirty_files: [],
      last_commit: null,
      agent_board_files: [],
    },
    // 3: negative / NaN count -> non-interactive span Dirty (0)
    {
      name: "negative-count-dirty",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: -7,
      dirty_files: [{ status: "M", path: "x.py" }],
      last_commit: null,
      agent_board_files: [],
    },
    // 4: array longer than dirty_files_count (count=2, 20 entries) -> never negative overflow
    {
      name: "array-exceeds-count",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 2,
      dirty_files: twentyEntries,
      last_commit: null,
      agent_board_files: [],
    },
    // 5: dirty=false with stale dirty_files_count=5 -> Clean non-interactive badge
    {
      name: "stale-clean",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 5,
      dirty_files: [{ status: "M", path: "ghost.py" }],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

const cards = hq.els.workspacesBody.querySelectorAll(".workspace-card");

// 0: legacy omitted
const legacyBtn = cards[0].querySelector(".dirty-pill-btn");
legacyBtn.click();
const legacyEmpty = cards[0].querySelector(".workspace-dirty-empty").textContent;
const legacyTip = legacyBtn.getAttribute("data-tooltip");

// 1: partial malformed -> 2 items + "… +8 more" in BOTH tooltip and panel
const partialBtn = cards[1].querySelector(".dirty-pill-btn");
const partialTipBefore = partialBtn.getAttribute("data-tooltip");
partialBtn.click();
const partialPanel = cards[1].querySelector(".workspace-dirty-panel");
const partialStatuses = partialPanel
  .querySelectorAll(".workspace-dirty-status")
  .map((n) => n.textContent);
const partialPaths = partialPanel
  .querySelectorAll(".workspace-dirty-path")
  .map((n) => n.textContent);
const partialMore = partialPanel.querySelector(".workspace-dirty-more").textContent;

// 2 & 3: zero/negative count -> non-interactive badge-warn span
const zeroBtnCount = cards[2].querySelectorAll(".dirty-pill-btn").length;
const zeroWarnText = cards[2].querySelector(".badge-warn").textContent;
const negBtnCount = cards[3].querySelectorAll(".dirty-pill-btn").length;
const negWarnText = cards[3].querySelector(".badge-warn").textContent;

// 4: array exceeds count -> 15 items, ZERO negative overflow node
const exceedPanel = cards[4].querySelector(".workspace-dirty-panel");
const exceedItemCount = exceedPanel.querySelectorAll(".workspace-dirty-item").length;
const exceedMoreCount = exceedPanel.querySelectorAll(".workspace-dirty-more").length;

// 5: stale clean -> Clean span, zero button/panel
const staleCleanText = cards[5].querySelector(".badge-ok").textContent;
const staleCleanBtnCount = cards[5].querySelectorAll(".dirty-pill-btn").length;

// Tone mapping across rare git status codes
const toneMap = {
  T: hq.dirtyStatusToneClass("T"),
  RM: hq.dirtyStatusToneClass("RM"),
  CM: hq.dirtyStatusToneClass("CM"),
  DD: hq.dirtyStatusToneClass("DD"),
  AA: hq.dirtyStatusToneClass("AA"),
  DU: hq.dirtyStatusToneClass("DU"),
  ignored: hq.dirtyStatusToneClass("!!"),
  unknown: hq.dirtyStatusToneClass("?"),
};

console.log(JSON.stringify({
  innerHtmlAssignments,
  legacyEmpty,
  legacyTip,
  partialTipBefore,
  partialStatuses,
  partialPaths,
  partialMore,
  zeroBtnCount,
  zeroWarnText,
  negBtnCount,
  negWarnText,
  exceedItemCount,
  exceedMoreCount,
  staleCleanText,
  staleCleanBtnCount,
  toneMap,
}));
""",
    )

    assert result["innerHtmlAssignments"] == 0
    assert result["legacyEmpty"] == "File-level details unavailable."
    assert "Dirty files (4)" in result["legacyTip"]
    assert result["legacyTip"].endswith("Click to hide")

    assert result["partialStatuses"] == ["?", "?"]
    assert result["partialPaths"] == ["a.py", "b.py"]
    assert result["partialMore"] == "… +8 more"
    assert "… +8 more" in result["partialTipBefore"]

    assert result["zeroBtnCount"] == 0
    assert result["zeroWarnText"] == "Dirty (0)"
    assert result["negBtnCount"] == 0
    assert result["negWarnText"] == "Dirty (0)"

    assert result["exceedItemCount"] == 15
    assert result["exceedMoreCount"] == 0

    assert result["staleCleanText"] == "Clean"
    assert result["staleCleanBtnCount"] == 0

    assert result["toneMap"] == {
        "T": "is-modified",
        "RM": "is-renamed",
        "CM": "is-renamed",
        "DD": "is-deleted",
        "AA": "is-added",
        "DU": "is-modified",
        "ignored": "is-untracked",
        "unknown": "is-untracked",
    }


def test_frontend_prototype_keys_board_coexistence_and_transient_empty_poll(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Prototype keys, .agent-board coexistence, collapse, empty poll."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    result = _run_workspaces_vm(
        js,
        r"""
const makePayload = () => ({
  status: "ok",
  error: null,
  total_projects: 4,
  dirty_projects: 4,
  projects: [
    {
      name: "toString",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "M", path: "a.py" }],
      last_commit: null,
      agent_board_files: ["SPEC.md", "DESIGN.md", "QA_REPORT.md"],
    },
    {
      name: "hasOwnProperty",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "A", path: "b.py" }],
      last_commit: null,
      agent_board_files: [],
    },
    {
      name: "valueOf",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "D", path: "c.py" }],
      last_commit: null,
      agent_board_files: [],
    },
    {
      name: "",
      is_git_repo: true,
      branch: "main",
      dirty: true,
      dirty_files_count: 1,
      dirty_files: [{ status: "??", path: "unnamed.py" }],
      last_commit: null,
      agent_board_files: [],
    },
  ],
});

hq.renderWorkspaces(makePayload());
const initialCards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const initialExpanded = initialCards.map((c) =>
  c.querySelector(".dirty-pill-btn").getAttribute("aria-expanded")
);

// Open BOTH .agent-board <details> and dirty panel on card 0 ("toString"),
// and open+close card 1 ("hasOwnProperty").
const details0 = initialCards[0].querySelector(".board-files-disclosure");
details0.open = true;
details0.dispatchEvent({ type: "toggle" });
initialCards[0].querySelector(".dirty-pill-btn").click();

initialCards[1].querySelector(".dirty-pill-btn").click();
initialCards[1].querySelector(".dirty-pill-btn").click(); // collapse again

// Toggle empty-name card in-place (must not throw)
const emptyBtn = initialCards[3].querySelector(".dirty-pill-btn");
emptyBtn.click();
const emptyNameOpenedInPlace = emptyBtn.getAttribute("aria-expanded");

// Simulate a transient unavailable/empty poll, then recovery poll
hq.renderWorkspaces({
  status: "unavailable",
  error: "Transient scan timeout",
  total_projects: 0,
  dirty_projects: 0,
  projects: [],
});
hq.renderWorkspaces(makePayload());

const recoveredCards = hq.els.workspacesBody.querySelectorAll(".workspace-card");
const recoveredDirtyStates = recoveredCards.map((c) =>
  c.querySelector(".dirty-pill-btn").getAttribute("aria-expanded")
);
const recoveredBoardOpen0 = recoveredCards[0].querySelector(".board-files-disclosure").open;
const hasOwnKeyDeleted = !("hasOwnProperty" in hq.state.workspaceDirtyExpanded);

console.log(JSON.stringify({
  initialExpanded,
  emptyNameOpenedInPlace,
  recoveredDirtyStates,
  recoveredBoardOpen0,
  hasOwnKeyDeleted,
}));
""",
    )

    assert result["initialExpanded"] == ["false", "false", "false", "false"]
    assert result["emptyNameOpenedInPlace"] == "true"
    assert result["recoveredDirtyStates"] == ["true", "false", "false", "false"]
    assert result["recoveredBoardOpen0"] is True
    assert result["hasOwnKeyDeleted"] is True
