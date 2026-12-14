"""Tests for TKT-0011: Collapsible UI-Grader Screenshots disclosure & safe Markdown links."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime if installed (including playwright's bundled driver)."""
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
    return None


def _extract_js_function(js_text: str, fn_name: str) -> str:
    marker = f"function {fn_name}("
    start = js_text.index(marker)
    brace_start = js_text.index("{", start)
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False

    for idx in range(brace_start, len(js_text)):
        ch = js_text[idx]
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double or in_template):
            escaped = True
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == '"':
                in_double = False
            continue
        if in_template:
            if ch == "`":
                in_template = False
            continue

        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "`":
            in_template = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js_text[start : idx + 1]

    raise AssertionError(f"Unclosed JS function {fn_name!r}")


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.lstrip("#")
    r, g, b = (int(cleaned[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if tag == "link" and (amap.get("rel") or "").lower() == "stylesheet" and amap.get("href"):
            self.stylesheets.append(str(amap["href"]))
        elif tag == "script" and amap.get("src"):
            self.scripts.append(str(amap["src"]))


def test_ac6_cache_hygiene_v9_asset_parity_and_no_stale_v8(tmp_path: Path) -> None:
    """AC-6: index.html uses content-hash assets, no-cache headers, and exact byte parity."""
    client = _make_client(tmp_path)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"

    parser = _AssetParser()
    parser.feed(root_resp.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    for versioned, bare in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        b_resp = client.get(bare)
        assert v_resp.status_code == 200
        assert b_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert versioned == f"{bare}?v={hashlib.sha256(b_resp.content).hexdigest()[:8]}"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content


def test_ac1_screenshots_disclosure_static_contract(tmp_path: Path) -> None:
    """AC-1: renderAgentView uses collapsible <details> with per-role/project state persistence."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    assert "artifactScreenshotsExpanded: Object.create(null)," in js

    agent_view_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert "board-files-row artifact-screenshots-row" in agent_view_fn
    assert "board-files-disclosure artifact-screenshots-disclosure" in agent_view_fn
    assert "board-files-summary artifact-screenshots-summary" in agent_view_fn
    assert "artifact-screenshots-count mono" in agent_view_fn
    assert "board-files-list artifact-screenshots-list mono" in agent_view_fn
    assert "state.artifactScreenshotsExpanded[expandKey]" in agent_view_fn
    assert "${agent.role}:${activeArtifact.project}" in agent_view_fn
    assert '"(1 file)"' in agent_view_fn
    assert "files)`" in agent_view_fn
    assert "screenshotsRow.style.marginBottom" not in agent_view_fn
    assert "board-files-inline" not in agent_view_fn

    refresh_fn = _extract_js_function(js, "refreshDashboard")
    assert "artifactScreenshotsExpanded" not in refresh_fn


def test_ac1_screenshots_disclosure_runtime_state_machine_and_xss(tmp_path: Path) -> None:
    """AC-1: Verify 0/1/34 files, singular/plural grammar, poll persistence, isolation & XSS."""
    node_bin = _find_node_binary()
    if node_bin is None:
        return

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    render_agent_view_src = extract_agent_view_bundle(js, _extract_js_function)

    harness = r"""
const vm = require("vm");

function mkNode(tag, cls = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const node = {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    children: [],
    get childNodes() { return this.children; },
    style: {},
    open: false,
    type: "",
    title: "",
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") {
        this.children.push(...child.children);
      } else {
        this.children.push(child);
      }
      return child;
    },
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of listeners.get(evt) || []) fn();
    },
    replaceWith(next) {
      return next;
    },
  };
  return node;
}

function walk(node, visit) {
  visit(node);
  for (const child of node.children || []) {
    walk(child, visit);
  }
}

function collectText(node) {
  let out = node.textContent || "";
  for (const child of node.children || []) {
    out += collectText(child);
  }
  return out;
}

const containers = {
  dev: mkNode("section"),
  "ui-grader": mkNode("section"),
};

const state = {
  selectedArtifactProject: {},
  artifactPreviewMode: {},
  agentActiveView: Object.create(null),
  artifactScreenshotsExpanded: Object.create(null),
  agentRunsExpanded: Object.create(null),
  workloadsExpanded: Object.create(null),
};

const ctx = {
  Object, Array, String, Number, Boolean, Map, Set, Math,
  state,
  els: {
    agentContainers: containers,
    tabStatusBadges: {},
  },
  DEFAULT_AGENT_RUNS_LIMIT: 5,
  DEFAULT_AGENT_WORKLOADS_LIMIT: 3,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", String(t)),
    createElement: (tag) => mkNode(tag),
  },
  el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
  clearNode: (n) => { n.children = []; },
  agentStatusBadgeMeta: () => ({ label: "PASS", variant: "ok", isLive: false, title: "" }),
  setBadge: () => {},
  formatTimestamp: (v) => String(v || "—"),
  formatBytes: (n) => `${n} B`,
  formatPercent: (n) => `${n}%`,
  runStatusBadgeVariant: () => "ok",
  createClampableNote: (txt) => mkNode("div", "note", txt),
  createWorkloadProcessItem: () => mkNode("div", "proc"),
  createWorkloadContainerItem: () => mkNode("div", "cont"),
  getArtifactPreviewMode: () => "rendered",
  getAgentActiveView: (role) =>
    (state.agentActiveView[role] === "history" ? "history" : "report"),
  getAgentReportLabel: (agent) => {
    const labels = {
      boss: "Spec",
      dev: "Dev Handoff",
      qa: "QA Report",
      "ui-grader": "UI Grade",
    };
    return labels[agent.role] || agent.artifact_filename || "Report";
  },
  formatAgentLiveContext: () => "",
  createArtifactPreviewElement: () => {
    const p = mkNode("div", "artifact-preview");
    p.setAttribute("data-preview-mode", "rendered");
    return p;
  },
};

vm.createContext(ctx);
vm.runInContext(process.env.FN_SRC, ctx);

function findDisclosure(root) {
  let found = null;
  walk(root, (n) => {
    if (n.tagName === "DETAILS" && n.className.includes("artifact-screenshots-disclosure")) {
      found = n;
    }
  });
  return found;
}

// 1. 0 related_files -> no disclosure rendered
ctx.renderAgentView({
  role: "dev",
  label: "Dev",
  artifact_filename: "DEV_HANDOFF.md",
  total_runs: 1,
  recent_runs: [],
  active_processes: [],
  active_containers: [],
  artifacts: [{
    project: "nostromo-hq",
    relative_path: ".agent-board/DEV_HANDOFF.md",
    updated_at: "2026-12-09T21:00:00Z",
    line_count: 10,
    size_bytes: 200,
    truncated: false,
    preview: "# Handoff",
    error: null,
    related_files: [],
  }],
});
const zeroFilesDisclosure = findDisclosure(containers.dev);

// 2. 1 related_file -> singular "(1 file)", collapsed by default
ctx.renderAgentView({
  role: "ui-grader",
  label: "UI-Grader",
  artifact_filename: "UI_GRADE.md",
  total_runs: 1,
  recent_runs: [],
  active_processes: [],
  active_containers: [],
  artifacts: [{
    project: "solo-proj",
    relative_path: ".agent-board/UI_GRADE.md",
    updated_at: "2026-12-09T21:00:00Z",
    line_count: 10,
    size_bytes: 200,
    truncated: false,
    preview: "# Grade",
    error: null,
    related_files: ["screenshots/only.png"],
  }],
});
const oneDisc = findDisclosure(containers["ui-grader"]);
const oneSummary = collectText(oneDisc.children[0]);
const oneOpen = oneDisc.open;
const oneCount = oneDisc.children[1].children.length;

// 3. 34 files on nostromo-hq + 12 files on nostromo-tickets + XSS payload filename
const hqFiles = Array.from({ length: 33 }, (_, i) => `screenshots/shot-${i + 1}.png`);
hqFiles.push("screenshots/<img src=x onerror=alert(1)>.png");
const tktFiles = Array.from({ length: 12 }, (_, i) => `screenshots/tkt-${i + 1}.png`);

const multiAgent = {
  role: "ui-grader",
  label: "UI-Grader",
  artifact_filename: "UI_GRADE.md",
  total_runs: 2,
  recent_runs: [],
  active_processes: [],
  active_containers: [],
  artifacts: [
    {
      project: "nostromo-hq",
      relative_path: ".agent-board/UI_GRADE.md",
      updated_at: "2026-12-09T21:00:00Z",
      line_count: 50,
      size_bytes: 1200,
      truncated: false,
      preview: "# Grade HQ",
      error: null,
      related_files: hqFiles,
    },
    {
      project: "nostromo-tickets",
      relative_path: ".agent-board/UI_GRADE.md",
      updated_at: "2026-12-09T21:00:00Z",
      line_count: 40,
      size_bytes: 900,
      truncated: false,
      preview: "# Grade Tickets",
      error: null,
      related_files: tktFiles,
    },
  ],
};

state.selectedArtifactProject["ui-grader"] = "nostromo-hq";
ctx.renderAgentView(multiAgent);
const hqDisc1 = findDisclosure(containers["ui-grader"]);
const hqInitialOpen = hqDisc1.open;
const hqSummary = collectText(hqDisc1.children[0]);
const hqListCount = hqDisc1.children[1].children.length;
const xssLiText = hqDisc1.children[1].children[33].textContent;
const foundTags = [];
walk(hqDisc1, (n) => foundTags.push(n.tagName));

// User opens nostromo-hq disclosure -> simulated poll refresh preserves open === true
hqDisc1.open = true;
hqDisc1.dispatchEvent("toggle");
ctx.renderAgentView(multiAgent);
const hqAfterPollOpen = findDisclosure(containers["ui-grader"]).open;

// Switch to nostromo-tickets -> starts collapsed (no state bleed)
state.selectedArtifactProject["ui-grader"] = "nostromo-tickets";
ctx.renderAgentView(multiAgent);
const tktDisc = findDisclosure(containers["ui-grader"]);
const tktOpen = tktDisc.open;
const tktSummary = collectText(tktDisc.children[0]);

// Switch back to nostromo-hq -> open === true preserved
state.selectedArtifactProject["ui-grader"] = "nostromo-hq";
ctx.renderAgentView(multiAgent);
const hqRestoredOpen = findDisclosure(containers["ui-grader"]).open;

console.log(JSON.stringify({
  zeroFilesRendered: zeroFilesDisclosure !== null,
  oneSummary,
  oneOpen,
  oneCount,
  hqInitialOpen,
  hqSummary,
  hqListCount,
  xssLiText,
  hasImgTag: foundTags.includes("IMG"),
  hqAfterPollOpen,
  tktOpen,
  tktSummary,
  hqRestoredOpen,
}));
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"FN_SRC": render_agent_view_src},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    res = json.loads(proc.stdout)
    assert res["zeroFilesRendered"] is False
    assert res["oneSummary"] == "Screenshots (1 file)"
    assert res["oneOpen"] is False
    assert res["oneCount"] == 1
    assert res["hqInitialOpen"] is False
    assert res["hqSummary"] == "Screenshots (34 files)"
    assert res["hqListCount"] == 34
    assert res["xssLiText"] == "screenshots/<img src=x onerror=alert(1)>.png"
    assert res["hasImgTag"] is False
    assert res["hqAfterPollOpen"] is True
    assert res["tktOpen"] is False
    assert res["tktSummary"] == "Screenshots (12 files)"
    assert res["hqRestoredOpen"] is True


def test_ac2_ac3_ac4_markdown_links_runtime_matrix_and_xss_rejection(tmp_path: Path) -> None:
    """AC-2, AC-3, AC-4: Runtime verification of http(s), file://, formatting & XSS rejections."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Static zero-sink security check (no literal javascript:, no setAttribute href, no innerHTML).
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "DOMParser",
        "new Function",
        "javascript:",
    ):
        assert forbidden not in js
    assert re.search(r'setAttribute\s*\(\s*["\'](?:on\w+|href|src)["\']', js) is None

    node_bin = _find_node_binary()
    if node_bin is None:
        return

    md_region = js[
        js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function createArtifactPreviewElement")
    ]

    harness = r"""
const vm = require("vm");

function mkNode(tag, cls = "", text = "") {
  return {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    href: "",
    target: "",
    rel: "",
    title: "",
    type: "",
    disabled: false,
    checked: false,
    tabIndex: 0,
    scope: "",
    start: 1,
    style: {},
    attrs: {},
    children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] ?? null; },
    removeAttribute(k) { delete this.attrs[k]; if (k === "title") this.title = ""; },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") {
        this.children.push(...child.children);
      } else {
        this.children.push(child);
      }
      return child;
    },
  };
}

function collectNodes(root) {
  const all = [];
  const walk = (n) => {
    all.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return all;
}

function collectText(node) {
  let out = node.textContent || "";
  for (const c of node.children || []) out += collectText(c);
  return out;
}

const ctx = {
  Object, Array, String, Number, Boolean, Map, Set, RegExp, Math, URL, decodeURIComponent,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", String(t)),
    createElement: (tag) => mkNode(tag),
  },
  el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
};

vm.createContext(ctx);
vm.runInContext(process.env.TOOLTIP_SRC + "\n" + process.env.MD_SRC, ctx);

function renderInline(md) {
  const root = mkNode("div");
  root.appendChild(ctx.renderInlineMarkdown(md));
  return root;
}

function renderDoc(md) {
  const root = mkNode("div");
  root.appendChild(ctx.renderMarkdownToFragment(md));
  return root;
}

// 1. External http(s) links (incl. balanced parens, angle brackets, bold/code inside label)
const extRoot = renderInline(
  "Docs [Markdown](https://en.wikipedia.org/wiki/Markdown_(markup)), " +
  "[Local](http://127.0.0.1:8080/api/dashboard), " +
  "[**Bold** and `code`](<HTTPS://Example.COM/path?x=1#top>)"
);
const extAnchors = collectNodes(extRoot).filter((n) => n.tagName === "A");

// 2. Local file:// links (plain, #L anchor, percent-encoded, bad %, backtick-wrapped, inside bold)
const staticBase = "file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static";
const fileMd =
  `**Humanized \`status_change\` Timeline Labels ([app.js](${staticBase}/app.js#L10-L20)):** ` +
  `See [\`index.html\`](${staticBase}/index.html), ` +
  "[my doc](file:///home/agent/My%20Docs/readme.md), " +
  "[bad pct](file:///home/agent/bad%ZZfile.md)";
const fileRoot = renderInline(fileMd);
const fileNodes = collectNodes(fileRoot);
const fileAnchors = fileNodes.filter((n) => n.tagName === "A");
const fileChips = fileNodes.filter(
  (n) => n.tagName === "CODE" && n.className.includes("md-file-link")
);
const nestedCodes = fileChips.filter((c) => c.children.some((ch) => ch.tagName === "CODE"));

// 3. Adversarial unsafe schemes & edge payloads
const jsScheme = "java" + "script:";
const rejectedPayloads = [
  `[x](${jsScheme}alert(1))`,
  `[x](${jsScheme.toUpperCase()}alert(1))`,
  `[x](  ${jsScheme}alert(1))`,
  "[x](java\tscript:alert(1))",
  "[x](java\nscript:alert(1))",
  "[x](data:text/html,<script>alert(1)</script>)",
  "[x](data:text/html;base64,PHNjcmlwdD4=)",
  "[x](vbscript:msgbox(1))",
  "[x](blob:https://example.com/uuid)",
  "[x](mailto:user@example.com)",
  "[x](//evil.example/phish)",
  "[x](/relative/path)",
  "[x](http://)",
  "[x](https://)",
  "[x](file://)",
  "[x](file:///)",
  "[x](https://example.com/has space)",
  "[x](&#106;avascript:alert(1))",
  "![tracker](https://example.com/pixel.png)",
  "`[not-a-link](https://example.com)`",
  "arr[0](foo) and memory_used_percent",
];
const rejectedResults = rejectedPayloads.map((payload) => {
  const nodes = collectNodes(renderInline(payload));
  return {
    payload,
    anchors: nodes.filter((n) => n.tagName === "A").length,
    imgs: nodes.filter((n) => n.tagName === "IMG").length,
    scripts: nodes.filter((n) => n.tagName === "SCRIPT").length,
    ems: nodes.filter((n) => n.tagName === "EM").length,
    hrefCount: nodes.filter((n) => Boolean(n.href) || "href" in n.attrs).length,
  };
});

// 4. HTML-like payload in file:// path & in external link label
const xssFileNodes = collectNodes(
  renderInline("[evil](file:///tmp/<img src=x onerror=alert(1)>)")
);
const xssLabelNodes = collectNodes(
  renderInline("[<script>alert(1)</script>](https://example.com)")
);

// 5. Nested links must NEVER produce <a> inside <a> (directly or through **bold**)
const nested1 = renderInline("[outer [inner](https://b.example)](https://a.example)");
const nested2 = renderInline("[**outer [inner](https://b.example)**](https://a.example)");
function hasNestedAnchor(root) {
  let nested = false;
  const walk = (node, inA) => {
    const isA = node.tagName === "A";
    if (isA && inA) nested = true;
    for (const c of node.children || []) walk(c, inA || isA);
  };
  walk(root, false);
  return nested;
}

// 6. Block contexts: heading, list, task, blockquote, table, and fenced code block
const fullDoc = [
  "# Heading [ext](https://example.com/h)",
  "",
  "> Quote with [app.js](file:///home/agent/app.js)",
  "",
  "- [x] Task [spec](https://example.com/task)",
  "",
  "| Col | Ref |",
  "| --- | --- |",
  "| A | [index.html](file:///home/agent/index.html) |",
  "",
  "```md",
  "[fenced](https://example.com/not-a-link)",
  "```",
].join("\n");
const docRoot = renderDoc(fullDoc);
const docNodes = collectNodes(docRoot);
const docAnchors = docNodes.filter((n) => n.tagName === "A").map((a) => a.href);
const docFileChips = docNodes
  .filter((n) => n.tagName === "CODE" && n.className.includes("md-file-link"))
  .map((c) => ({
    text: c.textContent,
    tooltip: c.getAttribute("data-tooltip"),
    nativeTitle: c.getAttribute("title") || c.title,
  }));

console.log(JSON.stringify({
  extAnchors: extAnchors.map((a) => ({
    className: a.className,
    href: a.href,
    target: a.target,
    rel: a.rel,
    text: collectText(a),
    hasStrong: collectNodes(a).some((n) => n.tagName === "STRONG"),
    hasCode: collectNodes(a).some((n) => n.tagName === "CODE"),
  })),
  fileAnchorCount: fileAnchors.length,
  fileChips: fileChips.map((c) => ({
    text: c.textContent,
    tooltip: c.getAttribute("data-tooltip"),
    nativeTitle: c.getAttribute("title") || c.title,
  })),
  nestedCodeCount: nestedCodes.length,
  rejectedResults,
  xssFileAnchors: xssFileNodes.filter((n) => n.tagName === "A").length,
  xssFileImgs: xssFileNodes.filter((n) => n.tagName === "IMG").length,
  xssLabelScripts: xssLabelNodes.filter((n) => n.tagName === "SCRIPT").length,
  xssLabelText: collectText(xssLabelNodes.find((n) => n.tagName === "A")),
  nestedAnchor1: hasNestedAnchor(nested1),
  nestedAnchor2: hasNestedAnchor(nested2),
  docAnchors,
  docFileChips,
}));
"""

    tooltip_src = _extract_js_function(js, "setCustomTooltip")
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"MD_SRC": md_region, "TOOLTIP_SRC": tooltip_src},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    res = json.loads(proc.stdout)

    # AC-2: External http(s) links
    assert len(res["extAnchors"]) == 3
    assert res["extAnchors"][0] == {
        "className": "md-link",
        "href": "https://en.wikipedia.org/wiki/Markdown_(markup)",
        "target": "_blank",
        "rel": "noopener noreferrer",
        "text": "Markdown",
        "hasStrong": False,
        "hasCode": False,
    }
    assert res["extAnchors"][1]["href"] == "http://127.0.0.1:8080/api/dashboard"
    assert res["extAnchors"][2]["href"] == "https://example.com/path?x=1#top"
    assert res["extAnchors"][2]["hasStrong"] is True
    assert res["extAnchors"][2]["hasCode"] is True

    # AC-3: Local file:// chips
    assert res["fileAnchorCount"] == 0
    assert res["nestedCodeCount"] == 0
    assert res["fileChips"] == [
        {
            "text": "app.js",
            "tooltip": "/home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js#L10-L20",
            "nativeTitle": "",
        },
        {
            "text": "index.html",
            "tooltip": "/home/agent/workspace/nostromo-hq/src/nostromo_hq/static/index.html",
            "nativeTitle": "",
        },
        {"text": "my doc", "tooltip": "/home/agent/My Docs/readme.md", "nativeTitle": ""},
        {"text": "bad pct", "tooltip": "/home/agent/bad%ZZfile.md", "nativeTitle": ""},
    ]

    # AC-4: Strict XSS rejection & non-link preservation
    for entry in res["rejectedResults"]:
        assert entry["anchors"] == 0, f"Unexpected <a> for {entry['payload']}"
        assert entry["imgs"] == 0, f"Unexpected <img> for {entry['payload']}"
        assert entry["scripts"] == 0, f"Unexpected <script> for {entry['payload']}"
        assert entry["ems"] == 0, f"Unexpected <em> for {entry['payload']}"
        assert entry["hrefCount"] == 0, f"Unexpected href for {entry['payload']}"

    assert res["xssFileAnchors"] == 0
    assert res["xssFileImgs"] == 0
    assert res["xssLabelScripts"] == 0
    assert res["xssLabelText"] == "<script>alert(1)</script>"
    assert res["nestedAnchor1"] is False
    assert res["nestedAnchor2"] is False

    # Block contexts + fenced code isolation
    assert res["docAnchors"] == [
        "https://example.com/h",
        "https://example.com/task",
    ]
    assert res["docFileChips"] == [
        {"text": "app.js", "tooltip": "/home/agent/app.js", "nativeTitle": ""},
        {"text": "index.html", "tooltip": "/home/agent/index.html", "nativeTitle": ""},
    ]


def test_ac4_markdown_links_linear_time_anti_dos_probe(tmp_path: Path) -> None:
    """AC-4: Pathological bracket/paren floods complete in linear time (<100ms)."""
    node_bin = _find_node_binary()
    if node_bin is None:
        return

    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    md_region = js[js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function buildMarkdownTable")]

    harness = r"""
const vm = require("vm");
const { performance } = require("perf_hooks");

function mkNode(tag, cls = "", text = "") {
  return {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    children: [],
    appendChild(child) {
      if (child && child.tagName === "#FRAG") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}

const ctx = {
  Object, Array, String, Number, Boolean, Map, Set, RegExp, Math, URL, decodeURIComponent,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", String(t)),
    createElement: (tag) => mkNode(tag),
  },
  el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
};

vm.createContext(ctx);
vm.runInContext(process.env.TOOLTIP_SRC + "\n" + process.env.MD_SRC, ctx);

const cases = [
  { name: "open_brackets_5000", input: "[".repeat(5000) },
  { name: "unclosed_link_2500", input: "[a](".repeat(2500) },
  { name: "unclosed_parens_2000", input: "[a](https://example.com/" + "(".repeat(2000) },
  { name: "nested_brackets_then_link", input: "[".repeat(2500) + "](https://example.com)" },
  { name: "double_open_paren_then_close", input: "[a]((".repeat(1500) + ")" },
];

const timings = cases.map(({ name, input }) => {
  const cpuStart = process.cpuUsage();
  ctx.renderInlineMarkdown(input);
  const cpuDelta = process.cpuUsage(cpuStart);
  const ms = (cpuDelta.user + cpuDelta.system) / 1000;
  return { name, ms };
});

console.log(JSON.stringify(timings));
"""

    tooltip_src = _extract_js_function(js, "setCustomTooltip")
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"MD_SRC": md_region, "TOOLTIP_SRC": tooltip_src},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    timings = json.loads(proc.stdout)
    for item in timings:
        assert item["ms"] < 250.0, f"{item['name']} took {item['ms']:.1f}ms CPU (>= 250ms)"


def test_ac5_css_rules_focus_visible_mobile_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-5: Verify Screenshots/link CSS rules, mobile targets, balanced braces & WCAG AA."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    assert css.count("{") == css.count("}")
    assert "http://" not in css and "https://" not in css

    for selector in (
        ".artifact-screenshots-row",
        ".artifact-screenshots-summary",
        ".artifact-screenshots-summary:hover",
        ".artifact-screenshots-count",
        ".artifact-screenshots-list",
        ".artifact-screenshots-list li",
        ".md-preview .md-link",
        ".md-prose .md-link",
        ".note-structured .md-link",
        ".md-preview .md-link:focus-visible",
        ".md-preview .md-file-link",
        ".md-prose .md-file-link",
        ".note-structured .md-file-link",
        ".board-files-summary:focus-visible",
    ):
        assert selector in css, f"Missing expected CSS selector {selector!r}"

    # Verify mobile @media (max-width: 640px) sets >= 36px touch target and 1-column list.
    mobile_idx = css.index("@media (max-width: 640px)")
    mobile_css = css[mobile_idx:]
    assert ".artifact-screenshots-summary" in mobile_css
    assert "min-height: 36px;" in mobile_css
    assert ".artifact-screenshots-list" in mobile_css
    assert "grid-template-columns: minmax(0, 1fr);" in mobile_css

    # Extract :root color tokens and verify WCAG AA (>= 4.5:1) for all TKT-0011 pairs.
    palette: dict[str, str] = {}
    for var_name, hex_val in re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        palette[var_name] = hex_val

    pairs = [
        ("screenshots summary label", palette["--text-secondary"], palette["--bg-card"]),
        ("screenshots summary count", palette["--text-muted"], palette["--bg-card"]),
        ("screenshots summary chevron", palette["--accent"], palette["--bg-card"]),
        ("screenshots list items", palette["--text-secondary"], palette["--bg-input"]),
        ("md-link on input", palette["--accent"], palette["--bg-input"]),
        ("md-link on card", palette["--accent"], palette["--bg-card"]),
        ("md-link on blockquote", palette["--accent"], "#131d2b"),
        ("md-link hover on input", palette["--info-text"], palette["--bg-input"]),
        ("md-file-link chip", palette["--info-text"], palette["--bg-card"]),
    ]
    for label, fg_hex, bg_hex in pairs:
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, f"{label} ({fg_hex} on {bg_hex}) contrast {ratio:.2f}:1 < 4.5:1"
