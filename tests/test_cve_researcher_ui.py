"""Static hygiene, dual-theme CSS, and Node VM interactive UI tests for TKT-0143."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nostromo_hq.static_assets import read_assembled_index_html, read_bundled_css
from tests._static_bundle import materialized_app_js_path

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static"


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


def test_tkt0143_modularity_css_tokens_and_xss_hygiene() -> None:
    files = [
        Path("src/nostromo_hq/models/cve_researcher.py"),
        Path("src/nostromo_hq/collectors/cve_http.py"),
        Path("src/nostromo_hq/collectors/cve_osv.py"),
        Path("src/nostromo_hq/collectors/cve_watchdog.py"),
        Path("src/nostromo_hq/collectors/cve_researcher.py"),
        Path("src/nostromo_hq/cve_watch.py"),
        Path("src/nostromo_hq/routes/dependencies.py"),
        Path("src/nostromo_hq/static/partials/05c-modal-dependencies.html"),
        Path("src/nostromo_hq/static/css/27-dependencies-cve.css"),
        Path("src/nostromo_hq/static/js/38g-dependencies.js"),
        Path("src/nostromo_hq/static/js/38h-dependencies-render.js"),
        Path("src/nostromo_hq/static/js/38j-dependencies-cve.js"),
        Path("src/nostromo_hq/static/js/38k-dependencies-cve-render.js"),
    ]
    for rel in files:
        lines = (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 800, f"{rel} has {len(lines)} lines (> 800)"

    # CSS: zero hardcoded hex/rgb/hsl colors, zero 999px stadium radii
    cve_css = (STATIC_DIR / "css" / "27-dependencies-cve.css").read_text(encoding="utf-8")
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", cve_css) is None
    assert re.search(r"\b(?:rgb|rgba|hsl|hsla)\s*\(", cve_css) is None
    assert "999px" not in cve_css
    bundled_css = read_bundled_css(STATIC_DIR)
    assert ".deps-cve-source-chip" in bundled_css
    assert ".deps-drift-remediate-btn" in bundled_css

    # JS: zero innerHTML / eval / wheel hijacking / stray keydown
    for js_name in ("38j-dependencies-cve.js", "38k-dependencies-cve-render.js"):
        cve_js = (STATIC_DIR / "js" / js_name).read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "keydown"):
            assert forbidden not in cve_js, f"Forbidden {forbidden} in {js_name}"
        assert '"wheel"' not in cve_js and "'wheel'" not in cve_js

    # HTML: zero native title="..." tooltips and required CVE controls present
    modal_html = (STATIC_DIR / "partials" / "05c-modal-dependencies.html").read_text(
        encoding="utf-8"
    )
    assert " title=" not in modal_html
    assembled = read_assembled_index_html(STATIC_DIR)
    for token in (
        'id="deps-cve-scan-btn"',
        'id="deps-cve-status-bar"',
        'id="deps-cve-surfing-strip"',
        'id="deps-cve-visited-toggle"',
        'id="deps-cve-visited-list"',
        'id="deps-cve-budget-pill"',
        'id="deps-cve-schedule-pill"',
        'id="deps-cve-severity-filters"',
        'data-deps-view="advisories"',
    ):
        assert token in assembled, f"Missing {token} in assembled index.html"


def test_tkt0143_cve_and_drift_remediation_ui_in_node_vm() -> None:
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
    href: "",
    disabled: false,
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) {
      return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
    },
    appendChild(ch) { ch.parentNode = node; node.children.push(ch); return ch; },
    replaceChildren(...items) {
      node.children = [];
      for (const it of items) node.appendChild(it);
    },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    click() {
      for (const fn of listeners.click || []) fn({ target: node, preventDefault() {} });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (cur) => {
        for (const ch of cur.children) {
          if (
            (sel === "[data-deps-view]" && ch.getAttribute("data-deps-view") !== null) ||
            (sel === "[data-deps-eco]" && ch.getAttribute("data-deps-eco") !== null) ||
            (sel === "[data-cve-sev]" && ch.getAttribute("data-cve-sev") !== null)
          ) {
            out.push(ch);
          }
          walk(ch);
        }
      };
      walk(node);
      return out;
    },
  };
  return node;
}

const byId = Object.create(null);
function reg(tag, id, classes = [], attrs = {}) {
  const n = makeNode(tag, id, classes);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (id) byId[id] = n;
  return n;
}

const overviewBtn = reg("button", "workspace-libraries-btn");
reg("div", "dependencies-backdrop", ["project-modal-backdrop", "hidden"]);
reg("div", "dependencies-modal");
reg("span", "deps-modal-count-meta");
reg("div", "deps-modal-error", ["hidden"]);
const scanBtn = reg("button", "deps-cve-scan-btn");
const kpiAdvisories = reg("button", "deps-kpi-advisories");
const kpiAdvisoriesVal = reg("span", "deps-kpi-advisories-val");
reg("span", "deps-kpi-advisories-sub");
const stateBadge = reg("span", "deps-cve-state-badge");
reg("span", "deps-cve-status-meta");
const budgetPill = reg("span", "deps-cve-budget-pill");
reg("span", "deps-cve-schedule-pill");
reg("button", "deps-cve-overnight-toggle");
const visitedToggle = reg("button", "deps-cve-visited-toggle", ["hidden"]);
const surfingStrip = reg("div", "deps-cve-surfing-strip", ["hidden"]);
reg("span", "deps-cve-surfing-activity");
reg("span", "deps-cve-surfing-url");
const visitedList = reg("div", "deps-cve-visited-list", ["hidden"]);
const createAllBtn = reg("button", "deps-cve-create-all-btn", ["hidden"]);
const feedbackBanner = reg("div", "deps-cve-feedback", ["hidden"]);
const viewSwitch = reg("div", "deps-view-switch");
viewSwitch.appendChild(
  reg("button", "", ["metrics-window-btn", "is-active"], { "data-deps-view": "fleet" })
);
viewSwitch.appendChild(
  reg("button", "", ["metrics-window-btn"], { "data-deps-view": "projects" })
);
viewSwitch.appendChild(
  reg("button", "", ["metrics-window-btn"], { "data-deps-view": "advisories" })
);
const sevFilters = reg("div", "deps-cve-severity-filters", ["hidden"]);
for (const sev of ["all", "critical", "high", "medium", "low", "clean"]) {
  sevFilters.appendChild(reg("button", "", ["deps-sev-btn"], { "data-cve-sev": sev }));
}
const listBody = reg("div", "deps-list-body");

const depsPayload = {
  status: "ok",
  summary: {
    unique_packages: 2,
    total_direct: 2,
    total_transitive: 0,
    projects_scanned: 2,
    version_drift_count: 1,
    advisory_count: 1,
  },
  packages: [
    {
      name: "requests",
      normalized_name: "requests",
      ecosystem: "pypi",
      versions: ["2.31.0", "2.32.3"],
      projects: ["alpha", "beta"],
      project_versions: [
        {
          project: "alpha",
          version: "2.31.0",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
        {
          project: "beta",
          version: "2.32.3",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
      ],
      is_direct: true,
      has_version_drift: true,
      manifests: ["requirements.txt"],
    },
    {
      name: "fastapi",
      normalized_name: "fastapi",
      ecosystem: "pypi",
      versions: ["0.115.0"],
      projects: ["alpha"],
      project_versions: [
        {
          project: "alpha",
          version: "0.115.0",
          is_direct: true,
          manifest: "requirements.txt",
          source: "pypi.org",
        },
      ],
      is_direct: true,
      has_version_drift: false,
      manifests: ["requirements.txt"],
    },
  ],
  projects: [
    {
      project: "alpha",
      path: "/ws/alpha",
      total_packages: 2,
      direct_count: 2,
      transitive_count: 0,
      version_drift_count: 1,
      ecosystems: { pypi: 2 },
      manifests: ["requirements.txt"],
      packages: [],
    },
    {
      project: "beta",
      path: "/ws/beta",
      total_packages: 1,
      direct_count: 1,
      transitive_count: 0,
      version_drift_count: 1,
      ecosystems: { pypi: 1 },
      manifests: ["requirements.txt"],
      packages: [],
    },
  ],
};

const cvePayload = {
  status: "ok",
  running: false,
  last_scanned_at: "2026-12-14T01:00:00+01:00",
  packages_scanned: 2,
  projects_scanned: 2,
  ecosystems_scanned: ["pypi"],
  bytes_downloaded: 4096,
  max_run_download_bytes: 10 * 1024 * 1024,
  cache_bytes: 2048,
  max_cache_bytes: 50 * 1024 * 1024,
  severity_counts: { critical: 1, high: 0, medium: 0, low: 0, unknown: 0, total: 1 },
  schedule: { cadence_label: "Daily 03:00", enabled: true, overnight_enabled: false },
  current_url: null,
  current_activity: null,
  visited_sources: [
    {
      url: "https://api.osv.dev/v1/querybatch",
      label: "OSV.dev Batch (pypi · 2 pkgs)",
      host: "api.osv.dev",
      status_code: 200,
      bytes_read: 512,
      duration_ms: 42,
      cache_hit: false,
      checked_at: "2026-12-14T01:00:00+01:00",
    },
    {
      url: "https://osv.dev/vulnerability/GHSA-9wx4-h78v-vm56",
      label: "OSV.dev · GHSA-9wx4-h78v-vm56",
      host: "osv.dev",
      status_code: 200,
      bytes_read: 0,
      duration_ms: 0,
      cache_hit: true,
      checked_at: "2026-12-14T01:00:01+01:00",
    },
  ],
  findings: [
    {
      id: "GHSA-9wx4-h78v-vm56",
      aliases: ["CVE-2024-35195"],
      ecosystem: "pypi",
      package: "requests",
      normalized_name: "requests",
      installed_versions: ["2.31.0"],
      fixed_version: "2.32.0",
      severity: "critical",
      cvss_score: 9.8,
      summary: "Requests verify bypass <script>alert(1)</script>",
      projects: ["alpha"],
      manifests: ["requirements.txt"],
      is_new: true,
      ticket_id: null,
      sources: [
        {
          label: "OSV.dev",
          url: "https://osv.dev/vulnerability/GHSA-9wx4-h78v-vm56",
          kind: "osv",
          domain: "osv.dev",
          source_type: "OSV.dev",
        },
        { label: "BadJS", url: "javascript:alert(1)", kind: "web", domain: "" },
        { label: "BadHTTP", url: "http://evil.example.com/a", kind: "web", domain: "" },
      ],
    },
  ],
};

let scanPosted = 0;
let ticketPosted = 0;
let driftPosted = 0;

const sandbox = {
  console, URL, URLSearchParams, Map, Date, Set, Array, Object,
  Number, String, Boolean, Math, Error,
  state: { dependenciesModalOpen: false, dependenciesHistoryPushed: false },
  hideDarkTooltip() {},
  setCustomTooltip(node, tip) { if (tip) node.setAttribute("data-tooltip", tip); },
  clearNode(n) { n.children = []; n.textContent = ""; },
  replaceNodeChildren(n, ...items) { n.replaceChildren(...items); },
  el(tag, cls, txt) {
    const n = makeNode(tag, "", cls ? cls.split(/\s+/).filter(Boolean) : []);
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  },
  fetch: async (url, opts = {}) => {
    if (url === "/api/dependencies") {
      return { ok: true, status: 200, json: async () => depsPayload };
    }
    if (url === "/api/dependencies/cve-status") {
      return { ok: true, status: 200, json: async () => cvePayload };
    }
    if (url === "/api/dependencies/cve-scan" && opts.method === "POST") {
      scanPosted += 1;
      return { ok: true, status: 200, json: async () => cvePayload };
    }
    if (url === "/api/dependencies/cve-ticket" && opts.method === "POST") {
      ticketPosted += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          created_count: 1,
          reused_count: 0,
          error_count: 0,
          items: [
            {
              finding_id: "GHSA-9wx4-h78v-vm56",
              project: "alpha",
              package: "requests",
              ticket_id: "TKT-0999",
              status: "created",
              title: "[Security][CVE] Upgrade requests to 2.32.0",
            },
          ],
        }),
      };
    }
    if (url === "/api/dependencies/remediate-drift" && opts.method === "POST") {
      driftPosted += 1;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          package: "requests",
          ecosystem: "pypi",
          target_version: "2.32.3",
          created_count: 1,
          reused_count: 0,
          error_count: 0,
          items: [
            {
              project: "alpha",
              current_version: "2.31.0",
              target_version: "2.32.3",
              manifest: "requirements.txt",
              ticket_id: "TKT-0998",
              status: "created",
              title: "[Dependencies][Drift] Align requests to 2.32.3",
            },
          ],
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({ detail: "not found" }) };
  },
  document: {
    body: makeNode("body"),
    documentElement: makeNode("html"),
    activeElement: null,
    getElementById(id) { return byId[id] || null; },
    createElement(tag) { return makeNode(tag); },
    createDocumentFragment() {
      const f = makeNode("#fragment");
      Object.defineProperty(f, "firstChild", { get() { return f.children[0] || null; } });
      return f;
    },
    createTextNode(txt) {
      const t = makeNode("#text");
      t.textContent = String(txt);
      return t;
    },
    querySelectorAll() { return []; },
  },
  window: {},
};

vm.createContext(sandbox);
const mdCode = extractBetween(
  "const MAX_MD_BLOCK_DEPTH =",
  "function buildMarkdownTable("
);
const depsCode = extractBetween(
  "const DEPS_PREFETCH_TTL_MS =",
  "function bindDesignStudioEvents()"
);
vm.runInContext([mdCode, depsCode].join("\n\n"), sandbox);

function findNodes(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const ch of root.children || []) findNodes(ch, pred, out);
  return out;
}

(async () => {
  sandbox.bindDependenciesEvents();
  overviewBtn.click();
  await new Promise((r) => setTimeout(r, 20));

  assert.strictEqual(kpiAdvisoriesVal.textContent, "1");
  assert.strictEqual(stateBadge.textContent, "1 Advisory");
  assert.ok(budgetPill.textContent.includes("4.0 KiB"));
  assert.ok(budgetPill.textContent.includes("50.0 MiB"));
  assert.strictEqual(createAllBtn.classList.contains("hidden"), false);
  assert.strictEqual(surfingStrip.classList.contains("hidden"), true);
  assert.strictEqual(visitedToggle.classList.contains("hidden"), false);
  assert.strictEqual(visitedToggle.textContent, "Web Sources Visited (2)");

  // Expand Web Sources Visited trail -> verify clickable HTTPS links & cached/HTTP pills
  visitedToggle.click();
  assert.strictEqual(visitedList.classList.contains("hidden"), false);
  assert.strictEqual(visitedList.children.length, 2);
  const visitedLinks = findNodes(visitedList, (n) => n.tagName === "A");
  assert.strictEqual(visitedLinks.length, 2);
  assert.ok(visitedLinks.every((a) => a.href.startsWith("https://") && a.target === "_blank"));

  // Expand drifted 'requests' row in Fleet view -> click Remediate Drift
  listBody.children[0].children[0].click();
  const driftBtns = findNodes(
    listBody,
    (n) => n.tagName === "BUTTON" && n.textContent.includes("Remediate Drift")
  );
  assert.strictEqual(driftBtns.length, 1);
  driftBtns[0].click();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(driftPosted, 1);
  assert.ok(feedbackBanner.textContent.includes("TKT-0998"));
  assert.strictEqual(
    findNodes(listBody, (n) => n.textContent === "Ticket TKT-0998").length,
    1
  );

  // Switch to Advisories tab via KPI tile
  kpiAdvisories.click();
  assert.strictEqual(sevFilters.classList.contains("hidden"), false);

  // Verify only valid https:// citation renders (javascript:/http: rejected!)
  const links = findNodes(listBody, (n) => n.tagName === "A");
  assert.strictEqual(links.length, 1);
  assert.strictEqual(
    links[0].href,
    "https://osv.dev/vulnerability/GHSA-9wx4-h78v-vm56"
  );
  assert.strictEqual(links[0].target, "_blank");
  assert.strictEqual(links[0].rel, "noopener noreferrer");

  // Trigger Scan CVEs Now button
  scanBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(scanPosted, 1);

  // Click 1-click Remediate CVE button on finding card
  const tktBtns = findNodes(
    listBody,
    (n) => n.tagName === "BUTTON" && n.textContent.includes("Remediate CVE")
  );
  assert.strictEqual(tktBtns.length, 1);
  tktBtns[0].click();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(ticketPosted, 1);
  assert.ok(feedbackBanner.textContent.includes("Created 1 CVE ticket"));
  assert.strictEqual(
    findNodes(listBody, (n) => n.textContent === "Ticket TKT-0999 created").length,
    1
  );

  // Switch severity filter to Clean -> shows fastapi (1 clean package)
  const cleanBtn = sevFilters
    .querySelectorAll("[data-cve-sev]")
    .find((b) => b.getAttribute("data-cve-sev") === "clean");
  cleanBtn.click();
  assert.strictEqual(listBody.children.length, 1);
  assert.strictEqual(listBody.children[0].getAttribute("data-deps-pkg"), "pypi:fastapi");

  console.log("NODE_VM_CVE_OK");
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
        f"CVE Node VM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "NODE_VM_CVE_OK" in proc.stdout

    syntax_check = subprocess.run(
        [node, "--check", str(app_js_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert syntax_check.returncode == 0, f"Bundled app.js syntax error:\n{syntax_check.stderr}"
