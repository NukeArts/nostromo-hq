"""QA & GÖDEL Check adversarial regression tests for TKT-0011.

Probes unstated invariants, boundary paradoxes, and blind spots beyond the Developer
test suite for:
1. Collapsible UI-Grader `Screenshots (N files)` `<details>` disclosure.
2. Allowlist-safe Markdown `[label](url)` external links & local `file://` chips.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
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
    """Locate a local Node.js runtime if installed (including Playwright's bundled driver)."""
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


def _run_node(script: str, env: dict[str, str]) -> dict:
    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected local Node.js runtime for GÖDEL V8 probes"
    proc = subprocess.run(
        [node_bin, "-e", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node probe failed ({proc.returncode}):\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_godel_probe1_exotic_url_schemes_unicode_control_bytes_and_file_smuggling(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: Exotic URL schemes, Unicode/control-char obfuscation & file:// edge cases."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    md_region = (
        _extract_js_function(js, "setCustomTooltip")
        + "\n"
        + js[
            js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function createArtifactPreviewElement")
        ]
    )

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
    attrs: {},
    children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] ?? null; },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}

function collectNodes(root) {
  const out = [];
  const walk = (n) => {
    out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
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
vm.runInContext(process.env.MD_SRC, ctx);

const jsScheme = "java" + "script:";
const mustReject = [
  "",
  "   ",
  "<>",
  "<   >",
  "<<https://example.com>>",
  '<https://example.com> "title"',
  "http://",
  "https://",
  "http:///",
  "https:///",
  "http://?q=1",
  "https://#frag",
  "http://:80",
  "http://user@",
  "http://user:pass@",
  "http:\\\\evil.com",
  "https:/\\evil.com",
  "http:/evil.com",
  `\uFEFF${jsScheme}alert(1)`,
  `\u200B${jsScheme}alert(1)`,
  `\u00A0${jsScheme}alert(1)`,
  `<${jsScheme}alert(1)>`,
  "https://example.com/\u0000evil",
  "https://example.com/\r\nSet-Cookie:a=1",
  "https://example.com\u00A0path",
  "https://example.com\u3000path",
  "file://",
  "file:///",
  "file://////",
  "file:///   ",
  "file://   ",
  "file:///tmp/a\u0000b",
  "ftp://example.com/archive.tar.gz",
  "ws://127.0.0.1:8080/ws",
  "wss://example.com/ws",
  "tel:+1234567890",
  "about:blank",
  "chrome://settings",
  "view-source:https://example.com",
];

const rejectAudit = mustReject.map((raw) => {
  const classified = ctx.classifyMarkdownLinkUrl(raw);
  const root = mkNode("div");
  root.appendChild(ctx.renderInlineMarkdown(`[probe](${raw})`));
  const nodes = collectNodes(root);
  return {
    raw,
    classified,
    anchors: nodes.filter((n) => n.tagName === "A").length,
    chips: nodes.filter((n) => n.tagName === "CODE" && n.className.includes("md-file-link")).length,
    hrefs: nodes.filter((n) => Boolean(n.href) || "href" in n.attrs).length,
  };
});

// Percent-encoded control chars in file:// must NOT decode into raw ASCII control bytes in title.
const ctrlFileCases = [
  "file:///home/agent/a%00b.txt",
  "file:///home/agent/a%0Ab.txt",
  "file:///home/agent/a%0Db.txt",
  "file:///home/agent/a%1Fb.txt",
  "file:///home/agent/a%7Fb.txt",
].map((u) => {
  const c = ctx.classifyMarkdownLinkUrl(u);
  return {
    url: u,
    kind: c ? c.kind : null,
    fullPath: c ? c.fullPath : null,
    hasRawControl: c ? /[\u0000-\u001F\u007F]/.test(c.fullPath) : false,
  };
});

// Valid exotic URLs: IPv6, localhost, percent-25, uppercase FILE://, spaced angle-bracket file,
// and quote-containing path URL-encoded by WHATWG URL without setting HTML event attributes.
const validExotic = {
  ipv6: ctx.classifyMarkdownLinkUrl("https://[::1]:8080/test"),
  localhost: ctx.classifyMarkdownLinkUrl("http://localhost"),
  pct25: ctx.classifyMarkdownLinkUrl("file:///home/agent/100%25.md"),
  upperFile: ctx.classifyMarkdownLinkUrl("FILE:///HOME/AGENT/APP.JS"),
  spacedAngleFile: ctx.classifyMarkdownLinkUrl("<file:///home/agent/My Docs/foo.md>"),
  nonString: ctx.classifyMarkdownLinkUrl(null),
  numberInput: ctx.classifyMarkdownLinkUrl(12345),
};

const attrBreakoutRoot = mkNode("div");
attrBreakoutRoot.appendChild(
  ctx.renderInlineMarkdown('[click](https://example.com/a"onclick="alert(1))')
);
const breakoutAnchor = collectNodes(attrBreakoutRoot).find((n) => n.tagName === "A");

console.log(JSON.stringify({
  rejectAudit,
  ctrlFileCases,
  validExotic,
  breakout: breakoutAnchor
    ? {
        href: breakoutAnchor.href,
        target: breakoutAnchor.target,
        rel: breakoutAnchor.rel,
        attrs: breakoutAnchor.attrs,
      }
    : null,
}));
"""
    res = _run_node(harness, {"MD_SRC": md_region})

    for item in res["rejectAudit"]:
        assert item["classified"] is None, f"Expected null for {item['raw']!r}"
        assert item["anchors"] == 0, f"Unexpected <a> for {item['raw']!r}"
        assert item["chips"] == 0, f"Unexpected file chip for {item['raw']!r}"
        assert item["hrefs"] == 0, f"Unexpected href for {item['raw']!r}"

    for item in res["ctrlFileCases"]:
        assert item["kind"] == "file"
        assert item["hasRawControl"] is False, f"Raw control char decoded into title for {item}"
        assert "%" in item["fullPath"]

    assert res["validExotic"]["ipv6"] == {"kind": "external", "href": "https://[::1]:8080/test"}
    assert res["validExotic"]["localhost"] == {"kind": "external", "href": "http://localhost/"}
    assert res["validExotic"]["pct25"] == {"kind": "file", "fullPath": "/home/agent/100%.md"}
    assert res["validExotic"]["upperFile"] == {"kind": "file", "fullPath": "/HOME/AGENT/APP.JS"}
    assert res["validExotic"]["spacedAngleFile"] == {
        "kind": "file",
        "fullPath": "/home/agent/My Docs/foo.md",
    }
    assert res["validExotic"]["nonString"] is None
    assert res["validExotic"]["numberInput"] is None

    assert res["breakout"] is not None
    assert res["breakout"]["href"] == "https://example.com/a%22onclick=%22alert(1)"
    assert res["breakout"]["target"] == "_blank"
    assert res["breakout"]["rel"] == "noopener noreferrer"
    assert res["breakout"]["attrs"] == {}


def test_godel_probe2_delimiter_paradoxes_badge_links_depth_bounds_and_fallback_parity(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: Badge links, unmatched label parens, depth bounds & fallback parity."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    md_region = (
        _extract_js_function(js, "setCustomTooltip")
        + "\n"
        + js[
            js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function createArtifactPreviewElement")
        ]
    )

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
    attrs: {},
    children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] ?? null; },
    removeAttribute(k) { delete this.attrs[k]; if (k === "title") this.title = ""; },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}

function collectNodes(root) {
  const out = [];
  const walk = (n) => {
    out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}

function collectText(node) {
  let out = node.textContent || "";
  for (const c of node.children || []) out += collectText(c);
  return out;
}

function hasNestedAnchor(root) {
  let found = false;
  const walk = (n, inA) => {
    const isA = n.tagName === "A";
    if (isA && inA) found = true;
    for (const c of n.children || []) walk(c, inA || isA);
  };
  walk(root, false);
  return found;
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
vm.runInContext(process.env.MD_SRC, ctx);

function inspect(md) {
  const root = mkNode("div");
  root.appendChild(ctx.renderInlineMarkdown(md));
  const nodes = collectNodes(root);
  return {
    anchors: nodes
      .filter((n) => n.tagName === "A")
      .map((a) => ({ href: a.href, text: collectText(a) })),
    chips: nodes
      .filter((n) => n.tagName === "CODE" && n.className.includes("md-file-link"))
      .map((c) => ({ text: c.textContent, title: c.getAttribute("data-tooltip") || "" })),
    imgs: nodes.filter((n) => n.tagName === "IMG").length,
    nestedAnchor: hasNestedAnchor(root),
    fullText: collectText(root),
  };
}

const jsScheme = "java" + "script:";
const cases = {
  badgeLink: inspect("[![badge](https://img.shields.io/a.svg)](https://example.com/repo)"),
  imgUnsafeNested: inspect(`![outer [inner](${jsScheme}alert(1))](https://example.com/img.png)`),
  openParenInLabel: inspect("[foo (bar](https://example.com/ok)"),
  closeParenInLabel: inspect("[foo )bar](https://example.com/ok)"),
  wrappedBalancedParens: inspect("See ([Wiki](https://en.wikipedia.org/wiki/Foo_(bar)))"),
  codeWithParenThenLink: inspect("See `code (` and [b](https://example.com/b)"),
  codeWithBracketsInFileLabel: inspect("See [`arr[0]`](file:///home/agent/app.js)"),
  blankLabelExt: inspect("[   ](https://example.com/empty)"),
  blankLabelFile: inspect("[   ](file:///home/agent/empty.js)"),
  multilineLabel: inspect("[line1\nline2](https://example.com/ml)"),
  deepNestedEmLink: inspect("[**outer** *italic [deep](https://c.example)*](https://a.example)"),
  outerFileInnerExt: inspect("[outer [inner](https://b.example)](file:///home/agent/a.js)"),
  outerExtInnerFile: inspect("[outer [inner](file:///home/agent/a.js)](https://example.com)"),
  adjacentChained: inspect(
    "[a](https://example.com/1)[b](file:///home/agent/b.js)[c](https://example.com/3)"
  ),
  maxDepthWrapped: inspect(
    "**".repeat(8) + "[deep](https://example.com/d)" + "**".repeat(8)
  ),
  spacedBacktickFileLabel: inspect("[ `index.html` ](file:///home/agent/index.html)"),
  doubleBacktickFileLabel: inspect("[``index.html``](file:///home/agent/index.html)"),
  blankBacktickFileLabel: inspect("[`   `](file:///home/agent/index.html)"),
};

// Verify parseMarkdownLinkAt indexed vs unindexed (linkIndex === null) parity on core shapes.
const paritySamples = [
  "[ok](https://example.com/x)",
  "[Wiki](https://en.wikipedia.org/wiki/Markdown_(markup))",
  "[`arr[0]`](file:///home/agent/app.js)",
  "![img](https://example.com/a.png)",
  "[unclosed(https://example.com)",
  "[   ](https://example.com)",
];
const parity = paritySamples.map((sample) => {
  const runsByLen = sample.includes("`") ? ctx.indexBacktickRuns(sample) : new Map();
  const linkIndex = ctx.indexMarkdownLinkDelimiters(sample, runsByLen);
  const start = sample.indexOf("[");
  const indexed = ctx.parseMarkdownLinkAt(sample, start, runsByLen, linkIndex);
  const fallback = ctx.parseMarkdownLinkAt(sample, start, runsByLen, null);
  return { sample, equal: JSON.stringify(indexed) === JSON.stringify(fallback) };
});

console.log(JSON.stringify({ cases, parity }));
"""
    res = _run_node(harness, {"MD_SRC": md_region})
    c = res["cases"]

    assert c["badgeLink"]["anchors"] == [
        {"href": "https://example.com/repo", "text": "![badge](https://img.shields.io/a.svg)"}
    ]
    assert c["badgeLink"]["imgs"] == 0
    assert c["badgeLink"]["nestedAnchor"] is False

    assert c["imgUnsafeNested"]["anchors"] == []
    assert c["imgUnsafeNested"]["imgs"] == 0

    assert c["openParenInLabel"]["anchors"] == [
        {"href": "https://example.com/ok", "text": "foo (bar"}
    ]
    assert c["closeParenInLabel"]["anchors"] == [
        {"href": "https://example.com/ok", "text": "foo )bar"}
    ]
    assert c["wrappedBalancedParens"]["anchors"] == [
        {"href": "https://en.wikipedia.org/wiki/Foo_(bar)", "text": "Wiki"}
    ]
    assert c["codeWithParenThenLink"]["anchors"] == [{"href": "https://example.com/b", "text": "b"}]
    assert c["codeWithBracketsInFileLabel"]["chips"] == [
        {"text": "arr[0]", "title": "/home/agent/app.js"}
    ]
    assert c["blankLabelExt"]["anchors"] == []
    assert c["blankLabelFile"]["chips"] == []
    assert c["multilineLabel"]["anchors"] == []

    assert c["deepNestedEmLink"]["anchors"] == [
        {"href": "https://a.example/", "text": "outer italic [deep](https://c.example)"}
    ]
    assert c["deepNestedEmLink"]["nestedAnchor"] is False
    assert c["outerFileInnerExt"]["anchors"] == []
    assert c["outerFileInnerExt"]["chips"] == [
        {"text": "outer [inner](https://b.example)", "title": "/home/agent/a.js"}
    ]
    assert c["outerExtInnerFile"]["anchors"] == [
        {"href": "https://example.com/", "text": "outer [inner](file:///home/agent/a.js)"}
    ]
    assert c["outerExtInnerFile"]["chips"] == []

    assert len(c["adjacentChained"]["anchors"]) == 2
    assert len(c["adjacentChained"]["chips"]) == 1
    assert c["maxDepthWrapped"]["nestedAnchor"] is False
    assert "deep" in c["maxDepthWrapped"]["fullText"]

    assert c["spacedBacktickFileLabel"]["chips"] == [
        {"text": "index.html", "title": "/home/agent/index.html"}
    ]
    assert c["doubleBacktickFileLabel"]["chips"] == [
        {"text": "``index.html``", "title": "/home/agent/index.html"}
    ]
    assert c["blankBacktickFileLabel"]["chips"] == [
        {"text": "`   `", "title": "/home/agent/index.html"}
    ]

    for row in res["parity"]:
        assert row["equal"] is True, f"Indexed vs fallback mismatch on {row['sample']!r}"


def test_godel_probe3_real_agent_board_corpus_and_multiline_telemetry_note_links(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: Live .agent-board/*.md corpus & multiline telemetry note link rendering."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    md_region = (
        _extract_js_function(js, "setCustomTooltip")
        + "\n"
        + js[
            js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function createArtifactPreviewElement")
        ]
    )
    note_fn = _extract_js_function(js, "populateStructuredTelemetryNote")
    multiline_fn = _extract_js_function(js, "hasMultilineMarkdownStructure")
    clause_fn = _extract_js_function(js, "parseTelemetryNoteClauses")
    inline_tok_fn = _extract_js_function(js, "renderStructuredInlineTokens")
    tech_chip_fn = _extract_js_function(js, "appendTechnicalTokenChips")
    note_consts = js[
        js.index("const NOTE_TECH_TOKEN_RE") : js.index("function appendTechnicalTokenChips")
    ]

    repo_root = Path(__file__).resolve().parent.parent
    dev_handoff_path = repo_root / ".agent-board" / "DEV_HANDOFF.md"
    live_dev_handoff_text = (
        dev_handoff_path.read_text(encoding="utf-8") if dev_handoff_path.is_file() else ""
    )

    # Deterministic self-contained Markdown fixture representing a typical DEV_HANDOFF.md
    # so this test stays independent of mutable per-ticket `.agent-board/DEV_HANDOFF.md` edits.
    fixture_handoff_text = "\n".join(
        [
            "# Developer Handoff — Fixture",
            "",
            "## Modified Files",
            "- [index.html](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/index.html#L1-L20)",
            "- [styles.css](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/styles.css#L100-L140)",
            "- [app.js](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js#L250-L320)",
            "- [app.py](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/app.py)",
            "- [config.py](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/config.py)",
            "- [test_app.py](file:///home/agent/workspace/nostromo-hq/tests/test_app.py)",
            "- Reference: [MDN](https://developer.mozilla.org/en-US/)",
        ]
    )

    harness = r"""
const vm = require("vm");

function mkNode(tag, cls = "", text = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag.toUpperCase(),
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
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
      if (child && child.tagName === "#FRAG") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}

function collectNodes(root) {
  const out = [];
  const walk = (n) => {
    out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}

function collectNonCodeText(node, inCode = false) {
  const nowCode = inCode || node.tagName === "CODE" || node.tagName === "PRE";
  let out = nowCode ? "" : (node.textContent || "");
  for (const c of node.children || []) out += collectNonCodeText(c, nowCode);
  return out;
}

function auditMarkdownDoc(mdText) {
  const docRoot = mkNode("div", "md-preview");
  docRoot.appendChild(ctx.renderMarkdownToFragment(mdText));
  const docNodes = collectNodes(docRoot);
  const docAnchors = docNodes.filter((n) => n.tagName === "A");
  const docChips = docNodes.filter(
    (n) => n.tagName === "CODE" && n.className.includes("md-file-link")
  );
  const nestedCodeInChip = docChips.filter((c) =>
    c.children.some((ch) => ch.tagName === "CODE")
  );
  const nonCodeText = collectNonCodeText(docRoot);
  return {
    docAnchorCount: docAnchors.length,
    docBadAnchors: docAnchors.filter((a) => !/^https?:\/\//.test(a.href)).length,
    docChipCount: docChips.length,
    docChipLabels: docChips.map((c) => c.textContent),
    docChipTitlesValid: docChips.every(
      (c) =>
        (c.getAttribute("data-tooltip") || "").startsWith("/home/agent/") &&
        !c.getAttribute("title") &&
        !c.title
    ),
    docNestedCodeCount: nestedCodeInChip.length,
    docImgCount: docNodes.filter((n) => n.tagName === "IMG").length,
    docScriptCount: docNodes.filter((n) => n.tagName === "SCRIPT").length,
    rawFileUrlOutsideCode: nonCodeText.includes("file:///"),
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
  clearNode: (n) => { n.children = []; },
};
vm.createContext(ctx);
vm.runInContext(process.env.JS_BUNDLE, ctx);

// 1. Render deterministic fixture + optional live .agent-board/DEV_HANDOFF.md smoke pass
const fixtureAudit = auditMarkdownDoc(process.env.FIXTURE_HANDOFF);
const liveAudit = process.env.LIVE_DEV_HANDOFF
  ? auditMarkdownDoc(process.env.LIVE_DEV_HANDOFF)
  : null;

// 2. Render multiline telemetry note via populateStructuredTelemetryNote
const noteContainer = mkNode("div", "note-structured");
const multilineNote = [
  "- Verified [app.js](file:///home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js)",
  "- Checked [RFC](https://example.com/spec)",
].join("\n");
ctx.populateStructuredTelemetryNote(noteContainer, multilineNote);
const noteNodes = collectNodes(noteContainer);

console.log(JSON.stringify({
  ...fixtureAudit,
  liveAudit,
  noteHasMdProse: noteContainer.classList.contains("md-prose"),
  noteAnchors: noteNodes.filter((n) => n.tagName === "A").map((a) => ({
    href: a.href,
    target: a.target,
    rel: a.rel,
  })),
  noteChips: noteNodes
    .filter((n) => n.tagName === "CODE" && n.className.includes("md-file-link"))
    .map((c) => ({ text: c.textContent, title: c.getAttribute("data-tooltip") || "" })),
}));
"""
    tooltip_fn = _extract_js_function(js, "setCustomTooltip")
    bundle = "\n".join(
        [
            tooltip_fn,
            md_region,
            note_consts,
            tech_chip_fn,
            inline_tok_fn,
            multiline_fn,
            clause_fn,
            note_fn,
        ]
    )
    res = _run_node(
        harness,
        {
            "JS_BUNDLE": bundle,
            "FIXTURE_HANDOFF": fixture_handoff_text,
            "LIVE_DEV_HANDOFF": live_dev_handoff_text,
        },
    )

    assert res["docBadAnchors"] == 0
    assert res["docChipCount"] >= 6
    assert "app.js" in res["docChipLabels"]
    assert "styles.css" in res["docChipLabels"]
    assert "index.html" in res["docChipLabels"]
    assert res["docChipTitlesValid"] is True
    assert res["docNestedCodeCount"] == 0
    assert res["docImgCount"] == 0
    assert res["docScriptCount"] == 0
    assert res["rawFileUrlOutsideCode"] is False

    if res["liveAudit"] is not None:
        live = res["liveAudit"]
        assert live["docBadAnchors"] == 0
        assert live["docChipTitlesValid"] is True
        assert live["docNestedCodeCount"] == 0
        assert live["docImgCount"] == 0
        assert live["docScriptCount"] == 0
        assert live["rawFileUrlOutsideCode"] is False

    assert res["noteHasMdProse"] is True
    assert res["noteAnchors"] == [
        {"href": "https://example.com/spec", "target": "_blank", "rel": "noopener noreferrer"}
    ]
    assert res["noteChips"] == [
        {
            "text": "app.js",
            "title": "/home/agent/workspace/nostromo-hq/src/nostromo_hq/static/app.js",
        }
    ]


def test_godel_probe4_screenshots_disclosure_close_roundtrip_prototype_keys_and_malformed_payloads(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Close-after-open round-trip, prototype keys, malformed payloads & Raw swap."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    render_agent_view_src = extract_agent_view_bundle(js, _extract_js_function)

    harness = r"""
const vm = require("vm");

function mkNode(tag, cls = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  const node = {
    tagName: tag.toUpperCase(),
    get className() { return Array.from(classes).join(" "); },
    set className(v) {
      classes.clear();
      for (const part of String(v || "").split(/\s+/).filter(Boolean)) classes.add(part);
    },
    classList: {
      toggle(name, force) {
        if (force) classes.add(name);
        else classes.delete(name);
      },
      contains(name) { return classes.has(name); },
    },
    textContent: text,
    children: [],
    parent: null,
    get childNodes() { return this.children; },
    style: {},
    open: false,
    type: "",
    title: "",
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    appendChild(child) {
      if (child && child.tagName === "#FRAG") {
        for (const c of child.children) {
          c.parent = this;
          this.children.push(c);
        }
      } else {
        child.parent = this;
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
      if (this.parent) {
        const idx = this.parent.children.indexOf(this);
        if (idx !== -1) {
          next.parent = this.parent;
          this.parent.children[idx] = next;
        }
      }
      return next;
    },
  };
  return node;
}

function walk(node, visit) {
  visit(node);
  for (const child of node.children || []) walk(child, visit);
}

const containers = Object.create(null);
containers["ui-grader"] = mkNode("section");
containers["__proto__"] = mkNode("section");

const state = {
  selectedArtifactProject: Object.create(null),
  artifactPreviewMode: Object.create(null),
  agentActiveView: Object.create(null),
  artifactScreenshotsExpanded: Object.create(null),
  agentRunsExpanded: Object.create(null),
  workloadsExpanded: Object.create(null),
};

const ctx = {
  Object, Array, String, Number, Boolean, Map, Set, Math,
  state,
  els: { agentContainers: containers, tabStatusBadges: Object.create(null) },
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
  getArtifactPreviewMode: (role) => state.artifactPreviewMode[role] || "rendered",
  getAgentActiveView: (role) =>
    (state.agentActiveView[role] === "history" ? "history" : "report"),
  getAgentReportLabel: (agent) => {
    const labels = Object.freeze({
      boss: "Spec",
      dev: "Dev Handoff",
      qa: "QA Report",
      "ui-grader": "UI Grade",
    });
    return Object.prototype.hasOwnProperty.call(labels, agent.role)
      ? labels[agent.role]
      : (agent.artifact_filename || "Report");
  },
  formatAgentLiveContext: () => "",
  createArtifactPreviewElement: (_artifact, mode) => {
    const p = mkNode("div", "artifact-preview");
    p.setAttribute("data-preview-mode", mode);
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

function findButtonByAttr(root, attr, val) {
  let found = null;
  walk(root, (n) => {
    if (n.tagName === "BUTTON" && n.getAttribute(attr) === val) found = n;
  });
  return found;
}

function makeAgent(role, artifacts) {
  return {
    role,
    label: role,
    artifact_filename: "UI_GRADE.md",
    total_runs: 1,
    recent_runs: [],
    active_processes: [],
    active_containers: [],
    artifacts,
  };
}

// 1. Malformed related_files (null, undefined, string, number) must not throw or render.
const malformedResults = [null, undefined, "screenshots/a.png", 42, []].map((badVal) => {
  ctx.renderAgentView(makeAgent("ui-grader", [{
    project: "malformed",
    relative_path: ".agent-board/UI_GRADE.md",
    updated_at: "2026-12-09T21:00:00Z",
    line_count: 1,
    size_bytes: 10,
    truncated: false,
    preview: "# ok",
    error: null,
    related_files: badVal,
  }]));
  return findDisclosure(containers["ui-grader"]) !== null;
});

// 2. Full open -> poll -> close -> poll round-trip + Raw mode swap keeps open disclosure intact.
const rtAgent = makeAgent("ui-grader", [{
  project: "nostromo-hq",
  relative_path: ".agent-board/UI_GRADE.md",
  updated_at: "2026-12-09T21:00:00Z",
  line_count: 10,
  size_bytes: 200,
  truncated: false,
  preview: "# ok",
  error: null,
  related_files: ["screenshots/a.png", null, "screenshots/üñîçødë.png"],
}]);
ctx.renderAgentView(rtAgent);
const d1 = findDisclosure(containers["ui-grader"]);
const startOpen = d1.open;
d1.open = true;
d1.dispatchEvent("toggle");

// Click Raw toggle -> must NOT collapse the open Screenshots disclosure
const rawBtn = findButtonByAttr(containers["ui-grader"], "data-preview-mode", "raw");
rawBtn.dispatchEvent("click");
const openAfterRawSwap = findDisclosure(containers["ui-grader"]).open;
const previewModeAfterRaw = state.artifactPreviewMode["ui-grader"];

// Poll refresh while open -> stays open
ctx.renderAgentView(rtAgent);
const d2 = findDisclosure(containers["ui-grader"]);
const openAfterPoll1 = d2.open;
const liTexts = d2.children[1].children.map((li) => li.textContent);

// User closes -> poll refresh stays closed
d2.open = false;
d2.dispatchEvent("toggle");
ctx.renderAgentView(rtAgent);
const openAfterClosePoll = findDisclosure(containers["ui-grader"]).open;

// 3. Prototype-keyed role & project (__proto__, constructor, toString) must stay isolated & clean.
const protoAgent = makeAgent("__proto__", [{
  project: "toString",
  relative_path: ".agent-board/UI_GRADE.md",
  updated_at: "2026-12-09T21:00:00Z",
  line_count: 1,
  size_bytes: 10,
  truncated: false,
  preview: "# proto",
  error: null,
  related_files: ["screenshots/p1.png"],
}]);
ctx.renderAgentView(protoAgent);
const protoDisc = findDisclosure(containers["__proto__"]);
const protoInitiallyOpen = protoDisc.open;
protoDisc.open = true;
protoDisc.dispatchEvent("toggle");
const objectPrototypePolluted = ("__proto__:toString" in Object.prototype) || ("polluted" in {});

// 4. Error artifact with non-empty related_files renders disclosure + alert-banner cleanly.
ctx.renderAgentView(makeAgent("ui-grader", [{
  project: "err-proj",
  relative_path: ".agent-board/UI_GRADE.md",
  updated_at: "2026-12-09T21:00:00Z",
  line_count: 0,
  size_bytes: 0,
  truncated: false,
  preview: "",
  error: "Permission denied",
  related_files: ["screenshots/err.png"],
}]));
const errDisc = findDisclosure(containers["ui-grader"]);
let hasErrBanner = false;
walk(containers["ui-grader"], (n) => {
  if (n.className.includes("alert-danger") && n.textContent === "Permission denied") {
    hasErrBanner = true;
  }
});

console.log(JSON.stringify({
  malformedResults,
  startOpen,
  openAfterRawSwap,
  previewModeAfterRaw,
  openAfterPoll1,
  liTexts,
  openAfterClosePoll,
  protoInitiallyOpen,
  objectPrototypePolluted,
  errDisclosureRendered: errDisc !== null,
  hasErrBanner,
}));
"""
    res = _run_node(harness, {"FN_SRC": render_agent_view_src})

    assert res["malformedResults"] == [False, False, False, False, False]
    assert res["startOpen"] is False
    assert res["openAfterRawSwap"] is True
    assert res["previewModeAfterRaw"] == "raw"
    assert res["openAfterPoll1"] is True
    assert res["liTexts"] == ["screenshots/a.png", "null", "screenshots/üñîçødë.png"]
    assert res["openAfterClosePoll"] is False
    assert res["protoInitiallyOpen"] is False
    assert res["objectPrototypePolluted"] is False
    assert res["errDisclosureRendered"] is True
    assert res["hasErrBanner"] is True


def test_godel_probe5_combined_delimiter_torture_and_extended_static_security_invariants(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Combined-delimiter ReDoS/quadratic torture & strict anchor gating audit."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Extended static security invariant: every <a> construction and .href assignment in app.js
    # is strictly allowlisted (Markdown external links + TKT-0053 Open App / safe download links).
    anchor_creations = re.findall(r'(?:createElement|el)\s*\(\s*["\']a["\']', js)
    assert len(anchor_creations) == 2, f"Expected 2 gated <a> creations, found {anchor_creations}"
    href_assignments = re.findall(r"\.\s*href\s*=", js)
    assert len(href_assignments) == 3, f"Unexpected .href assignments: {href_assignments}"
    assert "isSafeHttpUrl(liveUrl)" in js
    assert "isSafeProjectDownloadUrl(item.download_url)" in js
    assert "eval(" not in js
    assert "document.write" not in js
    assert "javascript:" not in js

    md_region = js[js.index("const MAX_MD_BLOCK_DEPTH") : js.index("function buildMarkdownTable")]
    harness = r"""
const vm = require("vm");
const { performance } = require("perf_hooks");

function mkNode(tag, cls = "", text = "") {
  return {
    tagName: tag.toUpperCase(),
    className: cls,
    textContent: text,
    href: "",
    target: "",
    rel: "",
    title: "",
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
vm.runInContext(process.env.MD_SRC, ctx);

const tortureCases = [
  {
    name: "nested_brackets_10k_with_trigger",
    input: "[".repeat(10000) + "a" + "]".repeat(10000) + " [](x)",
  },
  { name: "spaced_nested_brackets_5k", input: "[ ".repeat(5000) + " ]".repeat(5000) + " [](x)" },
  { name: "invalid_links_2000", input: "[a](invalid)".repeat(2000) },
  { name: "valid_links_1000", input: "[a](https://example.com/x)".repeat(1000) },
  { name: "image_hits_2000", input: "![a](https://example.com/x.png)".repeat(2000) },
  {
    name: "mixed_delimiter_soup",
    input:
      "[".repeat(1000) + "*".repeat(1000) + "`".repeat(1000) + "](".repeat(1000) + ")".repeat(1000),
  },
];

const timings = tortureCases.map(({ name, input }) => {
  const cpuStart = process.cpuUsage();
  ctx.renderInlineMarkdown(input);
  const cpuDelta = process.cpuUsage(cpuStart);
  return { name, ms: (cpuDelta.user + cpuDelta.system) / 1000 };
});

console.log(JSON.stringify({ timings }));
"""
    res = _run_node(harness, {"MD_SRC": md_region})
    for item in res["timings"]:
        assert item["ms"] < 250.0, (
            f"Torture case {item['name']} took {item['ms']:.1f}ms CPU (>= 250ms)"
        )
