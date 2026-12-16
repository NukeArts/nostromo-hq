"""QA GÖDEL Check adversarial regression tests for Nostromo Guide (TKT-0321)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.info_guide import (
    MAX_SHEET_BYTES,
    MAX_TLDR_CHARS,
    collect_info_guide,
    collect_info_sheet_detail,
    extract_tldr,
    is_valid_sheet_id,
)
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import materialized_app_js_path
from tests._test_helpers import FAKE_DOM_JS_PATH
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


def test_godel_boundary_sizes_invalid_utf8_directories_and_symlink_escapes(
    tmp_path: Path,
) -> None:
    """Probe exact byte boundary, bad UTF-8, dir-as-README, and nested symlink escapes."""
    gemini_dir = tmp_path / "gemini"
    (gemini_dir / "workflows").mkdir(parents=True)
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir()

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_readme = outside_dir / "README.md"
    outside_readme.write_text("# Outside\nPRIVATE_DATA=must_not_leak\n", encoding="utf-8")
    outside_img = outside_dir / "nostromo-sheet-leak.png"
    outside_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    # 1. Exact MAX_SHEET_BYTES boundary (accepted) vs MAX_SHEET_BYTES + 1 (rejected)
    exact_proj = workspace_dir / "exact-limit"
    exact_proj.mkdir()
    exact_header = "# Exact Limit\n\n"
    exact_content = exact_header + ("x" * (MAX_SHEET_BYTES - len(exact_header.encode("utf-8"))))
    assert len(exact_content.encode("utf-8")) == MAX_SHEET_BYTES
    (exact_proj / "README.md").write_text(exact_content, encoding="utf-8")

    over_proj = workspace_dir / "over-by-one"
    over_proj.mkdir()
    (over_proj / "README.md").write_bytes(b"a" * (MAX_SHEET_BYTES + 1))

    # 2. Invalid UTF-8 without any NUL byte
    bad_utf8_proj = workspace_dir / "bad-utf8"
    bad_utf8_proj.mkdir()
    (bad_utf8_proj / "README.md").write_bytes(b"# Bad UTF8\n\xff\xfe\xfd\x80")

    # 3. Directory named README.md and dangling symlink README.md
    dir_readme_proj = workspace_dir / "dir-readme"
    (dir_readme_proj / "README.md").mkdir(parents=True)

    dangling_proj = workspace_dir / "dangling-readme"
    dangling_proj.mkdir()
    (dangling_proj / "README.md").symlink_to(tmp_path / "does-not-exist.md")

    # 4. Symlinked project directory escaping workspace_dir
    (workspace_dir / "escaped-proj").symlink_to(outside_dir)

    # 5. Cross-project symlink (proj-a/README.md -> proj-b/SECRET.md)
    proj_a = workspace_dir / "proj-a"
    proj_a.mkdir()
    proj_b = workspace_dir / "proj-b"
    proj_b.mkdir()
    secret_b = proj_b / "SECRET.md"
    secret_b.write_text("# Secret\nCROSS_PROJECT_LEAK\n", encoding="utf-8")
    (proj_a / "README.md").symlink_to(secret_b)

    # 6. Symlinked screenshots directory under nostromo-meta/.agent-board/screenshots
    meta_board = workspace_dir / "nostromo-meta" / ".agent-board"
    meta_board.mkdir(parents=True)
    (meta_board / "screenshots").symlink_to(outside_dir)

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    payload = collect_info_guide(settings)
    sheet_ids = {s.id for s in payload.sheets}

    assert "project-exact-limit" in sheet_ids
    assert "project-over-by-one" not in sheet_ids
    assert "project-bad-utf8" not in sheet_ids
    assert "project-dir-readme" not in sheet_ids
    assert "project-dangling-readme" not in sheet_ids
    assert "project-escaped-proj" not in sheet_ids
    assert "project-proj-a" not in sheet_ids
    assert payload.architecture_sheets == []

    detail = collect_info_sheet_detail(settings, "project-exact-limit")
    assert detail is not None
    assert detail.size_bytes == MAX_SHEET_BYTES


def test_godel_slug_collisions_and_malformed_route_ids(tmp_path: Path) -> None:
    """Probe deterministic slug disambiguation and adversarial HTTP route IDs."""
    gemini_dir = tmp_path / "gemini"
    gemini_dir.mkdir()
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir()

    # Two repos whose names normalize to the same base slug
    for dir_name, marker in (
        ("My App!", "MARKER_FIRST"),
        ("my-app", "MARKER_SECOND"),
        ("!!!", "MARKER_PUNCT_1"),
        ("???", "MARKER_PUNCT_2"),
    ):
        proj = workspace_dir / dir_name
        proj.mkdir()
        (proj / "README.md").write_text(
            f"# {dir_name}\n\nSummary for {marker}.\n", encoding="utf-8"
        )

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    app = create_app(settings)
    client = TestClient(app)

    index_resp = client.get("/api/info-guide")
    assert index_resp.status_code == 200
    sheets = index_resp.json()["sheets"]
    assert len(sheets) == 4
    ids = [s["id"] for s in sheets]
    assert len(set(ids)) == 4, f"Expected 4 unique IDs, got {ids}"
    for sid in ids:
        assert is_valid_sheet_id(sid)
        detail_resp = client.get(f"/api/info-guide/sheets/{sid}")
        assert detail_resp.status_code == 200

    # Adversarial route IDs: NUL byte, trailing slash, over-long ID, leading hyphen, backslashes
    for bad_id in (
        "playbook-gemini%00.md",
        "playbook-gemini/",
        "a" * 97,
        "-leading-hyphen",
        "..\\..\\etc\\passwd",
        "%2e%2e%2fetc%2fpasswd",
    ):
        resp = client.get(f"/api/info-guide/sheets/{bad_id}")
        assert resp.status_code in (400, 404), f"Unexpected {resp.status_code} for {bad_id}"


def test_godel_extract_tldr_fences_tables_empty_and_truncation() -> None:
    """Probe extract_tldr against fenced fake TL;DR headings, tables, empty docs, and truncation."""
    fenced_md = (
        "# Real Doc\n\n"
        "```markdown\n"
        "## TL;DR\n"
        "FAKE_FENCED_TLDR\n"
        "```\n\n"
        "## TL;DR\n"
        "- Actual summary outside fence.\n"
    )
    tldr = extract_tldr(fenced_md, "Fallback")
    assert "FAKE_FENCED_TLDR" not in tldr
    assert "Actual summary outside fence." in tldr

    # Table-only / heading-only doc falls back cleanly
    table_only = "# Only Table\n\n| Col A | Col B |\n| --- | --- |\n| 1 | 2 |\n"
    assert extract_tldr(table_only, "TableDoc") == "Reference documentation for TableDoc."
    assert extract_tldr("", "EmptyDoc") == "Reference documentation for EmptyDoc."

    # Long TL;DR truncates within MAX_TLDR_CHARS
    long_md = "## TL;DR\n" + ("word " * 80) + "\n"
    truncated = extract_tldr(long_md, "LongDoc")
    assert len(truncated) <= MAX_TLDR_CHARS
    assert truncated.endswith("…")


def test_godel_frontend_xss_guard_race_recovery_and_mobile_shortcuts() -> None:
    """Probe XSS arch URLs, HTTP 500 retry, stale sheet race, mobile state, and R suppression."""
    node_bin = _find_node_binary()
    if not node_bin:
        pytest.skip("node binary not available")

    app_js_path = materialized_app_js_path(STATIC_DIR)
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const re = new RegExp(`(^|\\n)  function ${name}\\([\\s\\S]*?\\n  \\}`, "m");
  const m = re.exec(fullJs);
  if (!m) throw new Error(`Missing function ${name}`);
  return m[0].trim();
}

const igStart = fullJs.indexOf("  const infoGuideUi = {");
const igEnd = fullJs.indexOf("  function bindDesignStudioEvents()", igStart);
const igModule = fullJs.slice(igStart, igEnd);
const overlayRegistrySrc = extractFn("getRegisteredModalOverlays");
const handleKeydownSrc = extractFn("handleGlobalKeydown");

const { createEl } = require(process.argv[2]);
const makeNode = (tag, id = "", classes = []) =>
  createEl(tag, id, { className: Array.isArray(classes) ? classes.join(" ") : classes });

function collectText(node) {
  let out = node.textContent || "";
  for (const ch of node.children) out += " " + collectText(ch);
  return out;
}

function collectNodes(node, pred, out = []) {
  if (pred(node)) out.push(node);
  for (const ch of node.children) collectNodes(ch, pred, out);
  return out;
}

const byId = Object.create(null);
function reg(tag, id, classes = []) {
  const n = makeNode(tag, id, classes);
  byId[id] = n;
  return n;
}

const openBtn = reg("button", "header-info-guide-btn");
let openBtnFocused = false;
openBtn.focus = () => { openBtnFocused = true; };
const backdrop = reg("div", "info-guide-backdrop", ["project-modal-backdrop", "hidden"]);
const modal = reg("div", "info-guide-modal", ["project-modal"]);
reg("button", "ig-modal-close");
reg("span", "ig-modal-meta");
const errorBanner = reg("div", "ig-modal-error", ["hidden"]);

const tabSwitch = reg("div", "ig-tab-switch");
const tabTldr = reg("button", "ig-tab-tldr", ["ig-tab-btn", "is-active"]);
tabTldr.setAttribute("data-ig-tab", "tldr");
const tabSheets = reg("button", "ig-tab-sheets", ["ig-tab-btn"]);
tabSheets.setAttribute("data-ig-tab", "sheets");
tabSwitch.appendChild(tabTldr);
tabSwitch.appendChild(tabSheets);

reg("section", "ig-panel-tldr");
reg("div", "ig-tldr-grid");
const panelSheets = reg("section", "ig-panel-sheets", ["hidden"]);
panelSheets.setAttribute("data-ig-mobile-view", "list");
const archSection = reg("div", "ig-arch-section", ["hidden"]);
const archCount = reg("span", "ig-arch-count");
const archGrid = reg("div", "ig-arch-grid");
const catFilters = reg("div", "ig-category-filters");
reg("input", "ig-sheets-search");
reg("button", "ig-search-clear-btn", ["hidden"]);
const sheetsList = reg("div", "ig-sheets-list");
const mobileBackBtn = reg("button", "ig-mobile-back-btn");
reg("div", "ig-reader-header", ["hidden"]);
reg("h3", "ig-reader-title");
reg("span", "ig-reader-category");
reg("p", "ig-reader-meta");
const readerContent = reg("div", "ig-reader-content");
const readerPane = reg("div", "ig-sheets-reader-pane");

let indexAttempts = 0;
let resolveSlowSheetA = null;
let refreshTriggered = 0;

const sandbox = {
  console,
  Date,
  setTimeout,
  clearTimeout,
  encodeURIComponent,
  window: {
    innerWidth: 1440,
    history: {
      state: null,
      pushState(st) { this.state = st; },
      back() { this.state = null; },
    },
  },
  document: {
    activeElement: openBtn,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    createDocumentFragment() { return makeNode("fragment"); },
  },
  state: {
    infoGuideModalOpen: false,
    infoGuideHistoryPushed: false,
    ignoringOverlayPopstate: false,
  },
  els: {},
  el(tag, className = "", text = "") {
    const node = makeNode(tag, "", className ? className.split(/\s+/) : []);
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  },
  clearNode(node) {
    node.children.length = 0;
    node.textContent = "";
  },
  hideDarkTooltip() {},
  syncModalBodyScrollLock() {},
  trapModalTabFocus() { return false; },
  pushModalHistoryEntry() { return true; },
  popModalHistoryEntry() { return true; },
  fetchSnapshot() { refreshTriggered += 1; },
  renderMarkdownToFragment(md) {
    const frag = makeNode("fragment");
    frag.appendChild(sandbox.el("p", "rendered-md", md));
    return frag;
  },
  async fetch(url) {
    if (url === "/api/info-guide") {
      indexAttempts += 1;
      if (indexAttempts === 1) {
        return { ok: false, status: 500, async json() { return { detail: "boom" }; } };
      }
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            generated_at: "2026-12-15T14:00:00Z",
            tldr_cards: [{ id: "c1", title: "Card 1", category: "Ops", summary: "S", bullets: [] }],
            architecture_sheets: [
              {
                id: "evil-1",
                filename: "evil.jpg",
                title: "Evil JS",
                caption: "XSS attempt",
                image_url: "javascript:alert(1)",
                download_url: "javascript:alert(1)",
              },
              {
                id: "evil-2",
                filename: "evil2.jpg",
                title: "External",
                caption: "External host",
                image_url: "https://evil.example/sheet.jpg",
                download_url: "https://evil.example/sheet.jpg",
              },
              {
                id: "good-1",
                filename: "nostromo-sheet1.jpg",
                title: "Valid A4",
                caption: "Allowed",
                image_url: "/api/projects/nostromo-meta/screenshots/nostromo-sheet1.jpg",
                download_url: "/api/projects/nostromo-meta/screenshots/nostromo-sheet1.jpg",
              },
            ],
            sheets: [
              { id: "sheet-a", title: "Sheet A", category: "playbook", tldr: "A" },
              { id: "sheet-b", title: "Sheet B", category: "roles", tldr: "B" },
            ],
          };
        },
      };
    }
    if (url === "/api/info-guide/sheets/sheet-a") {
      return await new Promise((resolve) => {
        resolveSlowSheetA = () =>
          resolve({
            ok: true,
            status: 200,
            async json() {
              return {
                id: "sheet-a",
                title: "Sheet A",
                category: "playbook",
                content_md: "STALE_SHEET_A",
              };
            },
          });
      });
    }
    if (url === "/api/info-guide/sheets/sheet-b") {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            id: "sheet-b",
            title: "Sheet B",
            category: "roles",
            content_md: "FRESH_SHEET_B",
          };
        },
      };
    }
    return { ok: false, status: 404, async json() { return {}; } };
  },
};

vm.runInNewContext(
  `${overlayRegistrySrc}\n${igModule}\n${handleKeydownSrc}\nthis.__test = { ` +
    `bindInfoGuideEvents, handleGlobalKeydown, closeInfoGuideModal, infoGuideUi };`,
  sandbox
);

async function main() {
  const {
    bindInfoGuideEvents,
    handleGlobalKeydown,
    closeInfoGuideModal,
    infoGuideUi,
  } = sandbox.__test;
  bindInfoGuideEvents();

  // 1. First open fails with HTTP 500 -> shows error banner
  openBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(errorBanner.classList.contains("hidden"), false, "Show banner on 500");
  assert(errorBanner.textContent.includes("500"));

  // Pressing 'r' while Guide modal is open MUST NOT trigger dashboard refresh
  handleGlobalKeydown({ key: "r", target: modal });
  assert.strictEqual(refreshTriggered, 0, "Suppress 'r' refresh while Guide modal is open");

  // 2. Close and reopen -> automatically retries because data was null
  closeInfoGuideModal({ restoreFocus: true });
  assert.strictEqual(openBtnFocused, true, "Focus should return to Guide button on close");
  openBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(errorBanner.classList.contains("hidden"), true, "Clear banner on retry");

  // 3. Switch to Info Sheets -> XSS arch URLs rejected; only allowlisted URL rendered
  tabSheets.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));
  const links = collectNodes(archGrid, (n) => n.tagName === "A");
  assert(links.length > 0, "Valid arch links should render");
  for (const a of links) {
    assert(
      String(a.href).startsWith("/api/projects/nostromo-meta/screenshots/"),
      `Unsafe href leaked: ${a.href}`
    );
  }
  const imgs = collectNodes(archGrid, (n) => n.tagName === "IMG");
  assert.strictEqual(imgs.length, 1, "Only the 1 allowlisted arch image should render");
  assert.strictEqual(archCount.textContent, "1 printable sheet");

  // 4. Stale fetch race: sheet-a auto-started and is pending; click sheet-b -> resolves fast
  const rowB = sheetsList.children.find((b) => b.getAttribute("data-sheet-id") === "sheet-b");
  assert(rowB, "Missing sheet-b row");
  rowB.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert(collectText(readerContent).includes("FRESH_SHEET_B"));

  // Now resolve stale sheet-a -> MUST NOT overwrite sheet-b
  assert(typeof resolveSlowSheetA === "function", "Expected pending sheet-a resolver");
  resolveSlowSheetA();
  await new Promise((r) => setTimeout(r, 20));
  assert(collectText(readerContent).includes("FRESH_SHEET_B"), "Stale response overwrote sheet");
  assert(!collectText(readerContent).includes("STALE_SHEET_A"));

  // Return to cached B while A is pending, then scroll before A resolves.
  const rowA = sheetsList.children.find((b) => b.getAttribute("data-sheet-id") === "sheet-a");
  rowA.dispatchEvent({ type: "click" });
  rowB.dispatchEvent({ type: "click" });
  readerPane.scrollTop = 137;
  resolveSlowSheetA();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(readerPane.scrollTop, 137, "A stale response must preserve reader scroll");

  // 5. Mobile back button & switching tab to Quick TL;DR resets mobileView cleanly
  sandbox.window.innerWidth = 390;
  rowB.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "reader");
  mobileBackBtn.dispatchEvent({ type: "click" });
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "list");

  // Enter reader again, then switch to Quick TL;DR tab -> resets mobileView to list
  rowB.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "reader");
  tabTldr.dispatchEvent({ type: "click" });
  assert.strictEqual(infoGuideUi.mobileView, "list");
  assert.strictEqual(panelSheets.getAttribute("data-ig-mobile-view"), "list");

  infoGuideUi.data.architecture_sheets = infoGuideUi.data.architecture_sheets.slice(0, 2);
  tabSheets.dispatchEvent({ type: "click" });
  assert.strictEqual(archSection.classList.contains("hidden"), true);
  assert.strictEqual(archCount.textContent, "");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(app_js_path), str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"GÖDEL Node VM probe failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )


def test_godel_missing_roots_hidden_dirs_ancestor_symlinks_and_route_coexistence(
    tmp_path: Path,
) -> None:
    """Probe missing roots, hidden repos, symlinked arch ancestors, and TKT-0322 route parity."""
    from nostromo_hq.collectors import agent_specs as agent_specs_mod
    from nostromo_hq.collectors import info_guide as info_guide_mod

    # 1. Re-export parity after splitting agent_specs.py from info_guide.py
    assert info_guide_mod.collect_agent_specs is agent_specs_mod.collect_agent_specs
    assert info_guide_mod.collect_agent_spec is agent_specs_mod.collect_agent_spec
    assert info_guide_mod.AGENT_SPECS_ALLOWLIST is agent_specs_mod.AGENT_SPECS_ALLOWLIST
    assert info_guide_mod.is_valid_spec_id is agent_specs_mod.is_valid_spec_id

    # 2. Both gemini_dir and workspace_dir completely absent -> graceful 200 on both APIs
    missing_settings = DashboardSettings(
        workspace_dir=tmp_path / "no-such-workspace",
        gemini_dir=tmp_path / "no-such-gemini",
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    missing_client = TestClient(create_app(missing_settings))
    guide_resp = missing_client.get("/api/info-guide")
    assert guide_resp.status_code == 200
    guide_body = guide_resp.json()
    assert len(guide_body["tldr_cards"]) == 6
    assert guide_body["architecture_sheets"] == []
    assert guide_body["sheets"] == []

    specs_resp = missing_client.get("/api/info-guide/specs")
    assert specs_resp.status_code == 200
    specs_body = specs_resp.json()
    assert specs_body["count"] == 12
    assert all(item["available"] is False for item in specs_body["specs"])

    # 3. Hidden workspace repo, symlinked nostromo-meta parent, and /sheets vs /specs coexistence
    gemini_dir = tmp_path / "gemini"
    (gemini_dir / "workflows").mkdir(parents=True)
    (gemini_dir / "workflows" / "dev.md").write_text(
        "# Dev\n\nShip clean code.\n", encoding="utf-8"
    )

    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir()
    hidden_repo = workspace_dir / ".secret-repo"
    hidden_repo.mkdir()
    (hidden_repo / "README.md").write_text("# Hidden\nMUST_NOT_APPEAR\n", encoding="utf-8")

    outside_meta = tmp_path / "outside-meta"
    outside_screens = outside_meta / ".agent-board" / "screenshots"
    outside_screens.mkdir(parents=True)
    (outside_screens / "nostromo-sheet1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (workspace_dir / "nostromo-meta").symlink_to(outside_meta)

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    client = TestClient(create_app(settings))
    idx = client.get("/api/info-guide").json()
    assert idx["architecture_sheets"] == []
    assert [s["id"] for s in idx["sheets"]] == ["role-dev"]

    # Coexistence: /api/info-guide/sheets/role-dev and /api/info-guide/specs/dev both work
    sheet_r = client.get("/api/info-guide/sheets/role-dev")
    assert sheet_r.status_code == 200
    assert "Ship clean code." in sheet_r.json()["content_md"]

    spec_r = client.get("/api/info-guide/specs/dev")
    assert spec_r.status_code == 200
    assert spec_r.json()["available"] is True
    assert "Ship clean code." in spec_r.json()["content"]

    # Empty trailing-slash IDs and cross-endpoint invalid IDs return 400/404
    assert client.get("/api/info-guide/sheets/").status_code in (400, 404)
    assert client.get("/api/info-guide/specs/").status_code in (400, 404)
    assert client.get("/api/info-guide/specs/role-dev").status_code == 404


def test_godel_symlink_directionality_and_non_image_arch_sheet_filtering(tmp_path: Path) -> None:
    """Probe asymmetric symlink boundaries and strict architecture sheet filename/type filtering."""
    gemini_dir = tmp_path / "gemini"
    (gemini_dir / "workflows").mkdir(parents=True)
    workspace_dir = tmp_path / "workspace"
    meta_gemini = workspace_dir / "nostromo-meta" / "gemini"
    meta_gemini.mkdir(parents=True)

    # Legitimate host topology: ~/.gemini/GEMINI.md -> ~/workspace/nostromo-meta/gemini/GEMINI.md
    real_playbook = meta_gemini / "GEMINI.md"
    real_playbook.write_text("# Playbook\n\nCanonical host rules.\n", encoding="utf-8")
    (gemini_dir / "GEMINI.md").symlink_to(real_playbook)

    # Disallowed reverse direction: workspace project README symlinking into ~/.gemini
    real_workflow = gemini_dir / "workflows" / "qa.md"
    real_workflow.write_text("# QA\n\nVerify invariants.\n", encoding="utf-8")
    reverse_proj = workspace_dir / "reverse-link"
    reverse_proj.mkdir()
    (reverse_proj / "README.md").symlink_to(real_workflow)

    # Architecture screenshots dir with valid PNG + non-matching/unsafe entries
    screens = workspace_dir / "nostromo-meta" / ".agent-board" / "screenshots"
    screens.mkdir(parents=True)
    (screens / "nostromo-sheet-valid.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (screens / "nostromo-sheet-xss.svg").write_text("<svg onload=alert(1)/>", encoding="utf-8")
    (screens / "nostromo-sheet-page.html").write_text("<html></html>", encoding="utf-8")
    (screens / "other-screenshot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (screens / "nostromo-sheet-dir.png").mkdir()

    settings = DashboardSettings(
        workspace_dir=workspace_dir,
        gemini_dir=gemini_dir,
        metrics_sample_interval_sec=0.0,
        allow_insecure_bind=True,
    )
    payload = collect_info_guide(settings)
    sheet_ids = {s.id for s in payload.sheets}
    assert "playbook-gemini" in sheet_ids
    assert "role-qa" in sheet_ids
    assert "project-reverse-link" not in sheet_ids

    assert [a.filename for a in payload.architecture_sheets] == ["nostromo-sheet-valid.png"]


def test_godel_frontend_idempotency_drag_guard_and_clear_filters_recovery() -> None:
    """Probe double open/close history idempotency, backdrop drag guard, and Clear filters."""
    node_bin = _find_node_binary()
    if not node_bin:
        pytest.skip("node binary not available")

    app_js_path = materialized_app_js_path(STATIC_DIR)
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");
const igStart = fullJs.indexOf("  const infoGuideUi = {");
const igEnd = fullJs.indexOf("  function bindDesignStudioEvents()", igStart);
const igModule = fullJs.slice(igStart, igEnd);

const { createEl } = require(process.argv[2]);
const makeNode = (tag, id = "", classes = []) =>
  createEl(tag, id, { className: Array.isArray(classes) ? classes.join(" ") : classes });

const byId = Object.create(null);
function reg(tag, id, classes = []) {
  const n = makeNode(tag, id, classes);
  byId[id] = n;
  return n;
}

const openBtn = reg("button", "header-info-guide-btn");
const backdrop = reg("div", "info-guide-backdrop", ["project-modal-backdrop", "hidden"]);
const modal = reg("div", "info-guide-modal", ["project-modal"]);
reg("button", "ig-modal-close");
reg("span", "ig-modal-meta");
reg("div", "ig-modal-error", ["hidden"]);
const tabSwitch = reg("div", "ig-tab-switch");
const tabTldr = reg("button", "ig-tab-tldr", ["ig-tab-btn", "is-active"]);
tabTldr.setAttribute("data-ig-tab", "tldr");
const tabSheets = reg("button", "ig-tab-sheets", ["ig-tab-btn"]);
tabSheets.setAttribute("data-ig-tab", "sheets");
tabSwitch.appendChild(tabTldr);
tabSwitch.appendChild(tabSheets);
reg("section", "ig-panel-tldr");
reg("div", "ig-tldr-grid");
const panelSheets = reg("section", "ig-panel-sheets", ["hidden"]);
panelSheets.setAttribute("data-ig-mobile-view", "list");
reg("div", "ig-arch-section", ["hidden"]);
reg("span", "ig-arch-count");
reg("div", "ig-arch-grid");
const catFilters = reg("div", "ig-category-filters");
const catAll = makeNode("button", "", ["ig-cat-btn", "is-active"]);
catAll.setAttribute("data-ig-category", "all");
const catRoles = makeNode("button", "", ["ig-cat-btn"]);
catRoles.setAttribute("data-ig-category", "roles");
catFilters.appendChild(catAll);
catFilters.appendChild(catRoles);
const searchInput = reg("input", "ig-sheets-search");
reg("button", "ig-search-clear-btn", ["hidden"]);
const sheetsList = reg("div", "ig-sheets-list");
reg("button", "ig-mobile-back-btn");
reg("div", "ig-reader-header", ["hidden"]);
reg("h3", "ig-reader-title");
reg("span", "ig-reader-category");
reg("p", "ig-reader-meta");
reg("div", "ig-reader-content");
reg("div", "ig-sheets-reader-pane");

let pushCount = 0;
let popCount = 0;

const sandbox = {
  console,
  Date,
  setTimeout,
  clearTimeout,
  encodeURIComponent,
  lastModalWindowInteractAt: 0,
  window: { innerWidth: 1440 },
  document: {
    activeElement: openBtn,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    createDocumentFragment() { return makeNode("fragment"); },
  },
  state: { infoGuideModalOpen: false, infoGuideHistoryPushed: false },
  el(tag, className = "", text = "") {
    const node = makeNode(tag, "", className ? className.split(/\s+/) : []);
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    return node;
  },
  clearNode(node) { node.children.length = 0; node.textContent = ""; },
  hideDarkTooltip() {},
  syncModalBodyScrollLock() {},
  pushModalHistoryEntry() { pushCount += 1; return true; },
  popModalHistoryEntry() { popCount += 1; return true; },
  async fetch(url) {
    if (url === "/api/info-guide") {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            tldr_cards: [],
            architecture_sheets: [],
            sheets: [
              { id: "playbook-gemini", title: "Playbook", category: "playbook", tldr: "Rules" },
              { id: "role-qa", title: "QA Workflow", category: "roles", tldr: "Checks" },
            ],
          };
        },
      };
    }
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          id: "playbook-gemini",
          title: "Playbook",
          category: "playbook",
          content_md: "# P",
        };
      },
    };
  },
};

vm.runInNewContext(
  `${igModule}\nthis.__test = { ` +
    `bindInfoGuideEvents, openInfoGuideModal, closeInfoGuideModal, infoGuideUi };`,
  sandbox
);

async function main() {
  const {
    bindInfoGuideEvents,
    openInfoGuideModal,
    closeInfoGuideModal,
    infoGuideUi,
  } = sandbox.__test;
  bindInfoGuideEvents();

  // 1. Double open must push history only once
  openInfoGuideModal({ triggerEl: openBtn, initialTab: "sheets" });
  openInfoGuideModal({ triggerEl: openBtn, initialTab: "sheets" });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(pushCount, 1, "Double open pushed duplicate history entries");

  // 2. Backdrop click within 250ms of modal drag interaction must NOT close modal
  sandbox.lastModalWindowInteractAt = Date.now();
  backdrop.dispatchEvent({ type: "click", target: backdrop });
  assert.strictEqual(infoGuideUi.open, true, "Backdrop drag-guard must prevent accidental close");

  // 3. Filter to zero matches -> click Clear filters -> restores all 2 sheets
  catRoles.dispatchEvent({ type: "click" });
  searchInput.value = "nonexistent-needle";
  searchInput.dispatchEvent({ type: "input" });
  const emptyBox = sheetsList.children[0];
  const clearBtn = emptyBox && emptyBox.children.find((c) => c.tagName === "BUTTON");
  assert(clearBtn, "Expected Clear filters button on empty search state");
  clearBtn.dispatchEvent({ type: "click" });
  assert.strictEqual(infoGuideUi.category, "all");
  assert.strictEqual(infoGuideUi.search, "");
  assert.strictEqual(searchInput.value, "");
  assert.strictEqual(sheetsList.children.length, 2, "Clear filters must restore full sheet list");

  // 4. Double close must pop history only once
  closeInfoGuideModal({ restoreFocus: true });
  closeInfoGuideModal({ restoreFocus: true });
  assert.strictEqual(popCount, 1, "Double close popped history more than once");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(app_js_path), str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"GÖDEL Node VM idempotency/filter probe failed:\n"
        f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
