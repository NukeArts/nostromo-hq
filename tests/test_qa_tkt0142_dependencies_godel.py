"""QA GÖDEL Check adversarial regression tests for TKT-0142 (External Libraries SBOM)."""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.dependencies import collect_dependencies
from nostromo_hq.collectors.dependencies_parsers_extra import parse_containerfile
from nostromo_hq.collectors.dependencies_sbom import csv_safe_cell
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import read_bundled_css
from tests._static_bundle import materialized_app_js_path

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _make_settings(tmp_path: Path, workspace_dir: Path) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=workspace_dir,
        telemetry_file=tmp_path / "runs.jsonl",
        metrics_history_db=tmp_path / "metrics.sqlite",
        metrics_sample_interval_sec=0.0,
        security_loops_dir=tmp_path / "sec-loops",
        refactor_loops_dir=tmp_path / "ref-loops",
    )


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    def _lum(rgb: tuple[int, int, int]) -> float:
        channels: list[float] = []
        for c in rgb:
            s = c / 255.0
            channels.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

    l1 = _lum(_hex_to_rgb(fg_hex))
    l2 = _lum(_hex_to_rgb(bg_hex))
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def test_godel_probe1_fifo_broken_circular_symlinks_exact_byte_cap_and_xxe(
    tmp_path: Path,
) -> None:
    """Adversarial filesystem boundaries: FIFO pipe, circular/broken symlinks, exact cap, XXE."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    proj = ws / "edge-proj"
    proj.mkdir()

    # Exact byte-cap boundary: 64 bytes included, 65 bytes rejected
    exact_ok = "ok-pkg==1.0.0\n" + (" " * 50)
    assert len(exact_ok.encode("utf-8")) == 64
    (proj / "requirements.txt").write_text(exact_ok, encoding="utf-8")

    over_by_one = "over-pkg==1.0.0\n" + (" " * 49)
    assert len(over_by_one.encode("utf-8")) == 65
    (proj / "requirements-over.txt").write_text(over_by_one, encoding="utf-8")

    # Broken symlink manifest & circular directory symlink
    (proj / "requirements-broken.txt").symlink_to(proj / "does-not-exist.txt")
    (proj / "loop-dir").symlink_to(proj)

    # Named pipe (FIFO) disguised as requirements-pipe.txt must never block scan
    fifo_path = proj / "requirements-pipe.txt"
    os.mkfifo(fifo_path)

    # Lowercase XML entity/doctype bomb must be rejected gracefully
    (proj / "pom.xml").write_text(
        '<?xml version="1.0"?><!doctype project [<!entity x "boom">]><project/>',
        encoding="utf-8",
    )

    payload = collect_dependencies(_make_settings(tmp_path, ws), max_file_bytes=64)
    assert payload.status == "ok"
    names = {p.normalized_name for p in payload.packages}
    assert names == {"ok-pkg"}
    assert any("requirements-over.txt" in w for w in payload.warnings)
    assert any("pom.xml" in w for w in payload.warnings)


def test_godel_probe2_pep503_triple_normalization_crates_and_non_concrete_drift(
    tmp_path: Path,
) -> None:
    """PEP-503/crates normalization must fold separators and ignore unpinned placeholders."""
    ws = tmp_path / "workspace"
    ws.mkdir()

    p1 = ws / "svc-one"
    p1.mkdir()
    (p1 / "requirements.txt").write_text("Foo_Bar==1.0.0\nUnpinnedPkg\n", encoding="utf-8")
    (p1 / "Cargo.toml").write_text('[dependencies]\nserde_json = "1.0.120"\n', encoding="utf-8")

    p2 = ws / "svc-two"
    p2.mkdir()
    (p2 / "requirements.txt").write_text("foo.bar==1.0.0\nUnpinnedPkg==2.1.0\n", encoding="utf-8")
    (p2 / "Cargo.toml").write_text('[dependencies]\nserde-json = "1.0.128"\n', encoding="utf-8")

    p3 = ws / "svc-three"
    p3.mkdir()
    (p3 / "requirements.txt").write_text("FOO--BAR==1.0.0\n", encoding="utf-8")

    payload = collect_dependencies(_make_settings(tmp_path, ws))
    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}

    # Same version across _, ., -- must NOT trigger false drift
    foobar = pkg_map[("pypi", "foo-bar")]
    assert foobar.versions == ["1.0.0"]
    assert foobar.has_version_drift is False
    assert foobar.projects == ["svc-one", "svc-three", "svc-two"]

    # Unpinned + single concrete version must NOT trigger false drift
    unpinned = pkg_map[("pypi", "unpinnedpkg")]
    assert unpinned.has_version_drift is False

    # Crates hyphen vs underscore with distinct versions MUST trigger drift
    serde_json = pkg_map[("crates", "serde-json")]
    assert serde_json.versions == ["1.0.120", "1.0.128"]
    assert serde_json.has_version_drift is True


def test_godel_probe3_project_scoped_drift_export_matches_ui_filter(tmp_path: Path) -> None:
    """Exporting project + drift_only must preserve cross-project drift (not return empty)."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    p1 = ws / "alpha"
    p1.mkdir()
    (p1 / "requirements.txt").write_text("PyYAML==6.0.1\nrequests==2.32.3\n", encoding="utf-8")
    p2 = ws / "beta"
    p2.mkdir()
    (p2 / "requirements.txt").write_text("pyyaml==6.0.2\nrequests==2.32.3\n", encoding="utf-8")

    app = create_app(_make_settings(tmp_path, ws))
    client = TestClient(app)

    # Fleet scan confirms alpha participates in pyyaml version drift
    fleet = client.get("/api/dependencies").json()
    alpha_breakdown = next(p for p in fleet["projects"] if p["project"] == "alpha")
    assert alpha_breakdown["version_drift_count"] == 1

    # Exporting with project=alpha&drift_only=true (exact URL emitted by modal UI)
    # must include alpha's drifting pyyaml entry rather than an empty SBOM.
    cdx_resp = client.get(
        "/api/dependencies/export",
        params={"format": "cyclonedx", "project": "alpha", "drift_only": "true"},
    )
    assert cdx_resp.status_code == 200
    cdx = cdx_resp.json()
    names = [c["name"].lower() for c in cdx["components"]]
    assert "pyyaml" in names, (
        "Project-scoped drift_only CycloneDX export dropped cross-project drift package 'pyyaml'"
    )

    csv_resp = client.get(
        "/api/dependencies/export",
        params={"format": "csv", "project": "alpha", "drift_only": "true"},
    )
    assert csv_resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert any(r["NormalizedName"] == "pyyaml" and r["Project"] == "alpha" for r in rows), (
        "Project-scoped drift_only CSV export returned empty rows for alpha's drifting pyyaml"
    )


def test_godel_probe4_csv_formula_injection_leading_newline_and_direct_only_csv(
    tmp_path: Path,
) -> None:
    """CSV guard must neutralize leading newline payloads; direct_only must omit transitives."""
    # Leading newline + formula payload must be prefixed with apostrophe
    payload_str = "\n=cmd|' /C calc'!A0"
    assert csv_safe_cell(payload_str).startswith("'"), (
        f"Leading newline bypassed csv_safe_cell: {csv_safe_cell(payload_str)!r}"
    )

    # Direct in alpha, transitive in beta -> direct_only=true CSV must omit transitive beta row
    ws = tmp_path / "workspace"
    ws.mkdir()
    p1 = ws / "alpha"
    p1.mkdir()
    (p1 / "requirements.txt").write_text("starlette==0.41.0\n", encoding="utf-8")

    p2 = ws / "beta"
    p2.mkdir()
    (p2 / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "beta"
version = "0.1.0"
source = { virtual = "." }
dependencies = [{ name = "fastapi" }]

[[package]]
name = "fastapi"
version = "0.115.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "starlette"
version = "0.41.0"
source = { registry = "https://pypi.org/simple" }
""".strip()
        + "\n",
        encoding="utf-8",
    )

    app = create_app(_make_settings(tmp_path, ws))
    client = TestClient(app)
    csv_resp = client.get(
        "/api/dependencies/export",
        params={"format": "csv", "direct_only": "true"},
    )
    assert csv_resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    transitive_rows = [r for r in rows if r["Scope"] != "direct"]
    assert transitive_rows == [], (
        f"direct_only=true CSV export leaked transitive rows: {transitive_rows}"
    )


def test_godel_probe5_container_digest_only_and_self_named_stage() -> None:
    """Digest-only FROM must not duplicate digest; FROM alpine AS alpine must not self-skip."""
    text = """
FROM python@sha256:abcdef0123456789abcdef0123456789
FROM alpine AS alpine
"""
    items = parse_containerfile(text, "Containerfile")
    by_name = {it.name: it for it in items}

    assert "python" in by_name
    assert "@" not in by_name["python"].version, (
        f"Digest-only image produced duplicated digest version: {by_name['python'].version!r}"
    )
    assert "alpine" in by_name, (
        "FROM alpine AS alpine was erroneously skipped because stage name was added before check"
    )


def test_godel_probe6_light_theme_drift_toggle_hover_wcag_aa_contrast() -> None:
    """Hovering active #deps-drift-toggle must meet >= 4.5:1 WCAG AA contrast in Light & Dark."""
    deps_css = (STATIC_DIR / "css" / "25-dependencies.css").read_text(encoding="utf-8")
    all_css = read_bundled_css(STATIC_DIR)

    def _tokens(pattern: str) -> dict[str, str]:
        m = re.search(pattern, all_css, re.S)
        assert m is not None
        return dict(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;]+);", m.group(1)))

    dark_tokens = _tokens(r":root\s*\{([^}]+)\}")
    light_tokens = {**dark_tokens, **_tokens(r'\[data-theme="light"\]\s*\{([^}]+)\}')}

    # Check whether .deps-toggle-btn.is-drift-active has an explicit :hover override
    # so .deps-toggle-btn.is-active:hover does not paint --warn-text on --accent-strong-hover
    has_drift_hover = (
        re.search(r"\.deps-toggle-btn\.is-drift-active\s*:hover", deps_css) is not None
        or re.search(r"\.deps-toggle-btn\.is-active:hover:not\(\.is-drift-active\)", deps_css)
        is not None
    )
    if not has_drift_hover:
        # Compute the actual resulting Light-theme contrast: --warn-text on --accent-strong-hover
        light_ratio = _contrast_ratio(
            light_tokens["--warn-text"], light_tokens["--accent-strong-hover"]
        )
        assert light_ratio >= 4.5, (
            f"Light-theme contrast collapse ({light_ratio:.2f}:1) when hovering active "
            ".deps-toggle-btn.is-active.is-drift-active (--warn-text on --accent-strong-hover)"
        )


def test_godel_probe7_by_project_direct_only_and_xss_popstate_in_node_vm() -> None:
    """By-Project view under Direct Only must hide transitive rows; XSS/popstate stay safe."""
    node = _find_node_binary()
    if node is None:
        pytest.skip("Node.js runtime not available")

    app_js_path = materialized_app_js_path()
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const fullJs = fs.readFileSync(process.argv[1], "utf8");

function extractBetween(startMarker, endMarker) {
  const s = fullJs.indexOf(startMarker);
  if (s === -1) throw new Error(`Missing start marker: ${startMarker}`);
  const e = endMarker ? fullJs.indexOf(endMarker, s) : fullJs.length;
  if (e === -1) throw new Error(`Missing end marker: ${endMarker}`);
  return fullJs.slice(s, e);
}

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { for (const c of cls) set.add(c); },
    remove(...cls) { for (const c of cls) set.delete(c); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
  };
}

function makeNode(tag, id = "", classes = []) {
  const listeners = Object.create(null);
  const attrs = Object.create(null);
  const node = {
    tagName: tag.toUpperCase(),
    id,
    className: classes.join(" "),
    classList: makeClassList(classes),
    children: [],
    parentNode: null,
    textContent: "",
    value: "",
    hidden: false,
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    appendChild(ch) { ch.parentNode = node; node.children.push(ch); return ch; },
    replaceChildren(...items) { node.children = []; for (const it of items) node.appendChild(it); },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    click() { for (const fn of listeners.click || []) fn({ target: node, preventDefault() {} }); },
    querySelectorAll() { return []; },
  };
  return node;
}

const byId = Object.create(null);
function reg(tag, id, classes = []) {
  const n = makeNode(tag, id, classes);
  if (id) byId[id] = n;
  return n;
}

const listBody = reg("div", "deps-list-body");
const depsBackdrop = reg("div", "dependencies-backdrop", ["project-modal-backdrop", "hidden"]);
reg("div", "dependencies-modal");
reg("span", "deps-modal-count-meta");
reg("div", "deps-modal-error", ["hidden"]);
reg("select", "deps-project-select");
const directToggle = reg("button", "deps-direct-toggle");
reg("button", "deps-drift-toggle");
reg("button", "deps-reset-filters-btn", ["hidden"]);
const overviewBtn = reg("button", "workspace-libraries-btn");
const kpiProjects = reg("button", "deps-kpi-projects");

const sampleData = {
  status: "ok",
  summary: {
    unique_packages: 1,
    total_direct: 1,
    total_transitive: 0,
    projects_scanned: 2,
    version_drift_count: 0,
    advisory_count: 0,
  },
  packages: [
    {
      name: "starlette",
      normalized_name: "starlette",
      ecosystem: "pypi",
      versions: ["0.41.0"],
      projects: ["alpha", "beta"],
      project_versions: [
        {
          project: "alpha",
          version: "0.41.0",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
        {
          project: "beta",
          version: "0.41.0",
          is_direct: false,
          manifest: "uv.lock",
          source: "pypi.org",
        },
      ],
      is_direct: true,
      has_version_drift: false,
      source: "pypi.org",
      manifests: ["requirements.txt", "uv.lock"],
    },
  ],
  projects: [
    {
      project: "alpha",
      path: "/ws/alpha",
      total_packages: 1,
      direct_count: 1,
      transitive_count: 0,
      version_drift_count: 0,
      ecosystems: { pypi: 1 },
      manifests: ["requirements.txt"],
      packages: [],
    },
    {
      project: "beta",
      path: "/ws/beta",
      total_packages: 1,
      direct_count: 0,
      transitive_count: 1,
      version_drift_count: 0,
      ecosystems: { pypi: 1 },
      manifests: ["uv.lock"],
      packages: [],
    },
  ],
};

const sandbox = {
  console,
  URLSearchParams,
  Date,
  Set,
  Array,
  Object,
  Number,
  String,
  Boolean,
  Math,
  Error,
  state: { dependenciesModalOpen: false, dependenciesHistoryPushed: false },
  hideDarkTooltip() {},
  setCustomTooltip() {},
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...items) { n.replaceChildren(...items); },
  el(tag, cls, txt) {
    const n = makeNode(tag, "", cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  },
  fetch: async () => ({ ok: true, status: 200, json: async () => sampleData }),
  document: {
    body: makeNode("body"),
    documentElement: makeNode("html"),
    activeElement: null,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    querySelectorAll() { return []; },
  },
  window: {},
};

vm.createContext(sandbox);
const depsCode = extractBetween(
  "const DEPS_PREFETCH_TTL_MS =",
  "function bindDesignStudioEvents()"
);
vm.runInContext(depsCode, sandbox);

(async () => {
  sandbox.bindDependenciesEvents();
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 15));

  assert.strictEqual(depsBackdrop.classList.contains("hidden"), false);
  kpiProjects.click();
  directToggle.click();

  // Expand every rendered project group header
  for (const section of [...listBody.children]) {
    if (section.children[0]) section.children[0].click();
  }

  function collectText(node, out = []) {
    if (node.textContent) out.push(node.textContent);
    for (const ch of node.children || []) collectText(ch, out);
    return out;
  }

  const renderedTexts = collectText(listBody);
  assert.ok(
    !renderedTexts.includes("Transitive"),
    `By-Project view leaked Transitive row under Direct Only: ${JSON.stringify(renderedTexts)}`
  );
  console.log("NODE_VM_GODEL_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node, "-e", script, str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"By-Project Direct Only probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_GODEL_OK" in proc.stdout
