"""Deterministic unit, JS VM, and CSS contract tests for TKT-0320 bare http(s) URL autolinking."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import contrast_ratio, find_node_binary


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _extract_markdown_region(js: str) -> str:
    start = js.index("const MAX_MD_BLOCK_DEPTH")
    end = js.index("function createArtifactPreviewElement")
    return js[start:end]


def _run_markdown_vm(js: str, payload_js: str) -> dict:
    node_bin = find_node_binary()
    assert node_bin is not None, "Node binary required for JS VM markdown tests"
    md_src = _extract_markdown_region(js)

    harness = (
        r"""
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

const ctx = {
  Object, Array, String, Number, Boolean, Map, Set, RegExp, Math, URL, decodeURIComponent,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", String(t)),
    createElement: (tag) => mkNode(tag),
  },
  el: (tag, cls, txt) => mkNode(tag, cls || "", txt === undefined ? "" : String(txt)),
  setCustomTooltip: (node, tip) => { node.attrs["data-tooltip"] = String(tip || ""); },
};

vm.createContext(ctx);
vm.runInContext(process.env.MD_SRC, ctx);

function inspectInline(md) {
  const root = mkNode("div");
  root.appendChild(ctx.renderInlineMarkdown(md));
  const nodes = collectNodes(root);
  return {
    anchors: nodes
      .filter((n) => n.tagName === "A")
      .map((a) => ({
        className: a.className,
        href: a.href,
        target: a.target,
        rel: a.rel,
        text: collectText(a),
      })),
    codes: nodes.filter((n) => n.tagName === "CODE").map((c) => collectText(c)),
    ems: nodes.filter((n) => n.tagName === "EM").map((e) => collectText(e)),
    strongs: nodes.filter((n) => n.tagName === "STRONG").map((s) => collectText(s)),
    nestedAnchor: hasNestedAnchor(root),
    fullText: collectText(root),
  };
}

function inspectDoc(md) {
  const root = mkNode("div");
  root.appendChild(ctx.renderMarkdownToFragment(md));
  const nodes = collectNodes(root);
  return {
    anchors: nodes
      .filter((n) => n.tagName === "A")
      .map((a) => ({
        className: a.className,
        href: a.href,
        target: a.target,
        rel: a.rel,
        text: collectText(a),
      })),
    nestedAnchor: hasNestedAnchor(root),
    fullText: collectText(root),
  };
}
"""
        + payload_js
    )

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"MD_SRC": md_src},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return json.loads(proc.stdout)


def test_bare_urls_http_https_ipv4_tailscale_and_punctuation(tmp_path: Path) -> None:
    """AC-1 & AC-2: Bare http(s) URLs autolink with safe attrs and strip trailing punctuation."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    res = _run_markdown_vm(
        js,
        r"""
console.log(JSON.stringify({
  ipv4: inspectInline("Open http://192.168.1.101:8080/api/v1 now"),
  tailscale: inspectInline("https://nostromo.tail1234.ts.net:8443/logs?tail=50#live"),
  ipv6: inspectInline("Check http://[2001:db8::1]:8080/health."),
  upperScheme: inspectInline("HTTPS://Example.COM/Path"),
  trailingPeriod: inspectInline("See http://example.com/path."),
  trailingMultiPunct: inspectInline("Check https://example.com/a, https://example.com/b; and https://example.com/c?!"),
  trailingColon: inspectInline("Link https://example.com/docs: read it"),
  wrappedParens: inspectInline("See (https://example.com/page)."),
  wrappedBrackets: inspectInline("Ref [https://example.com/ref]."),
  wrappedAngles: inspectInline("Visit <https://example.com/angle>."),
  prefixColon: inspectInline("URL:https://example.com/colon"),
  prefixDash: inspectInline("-https://example.com/dash"),
  balancedWiki: inspectInline("See https://en.wikipedia.org/wiki/Foo_(bar)."),
  nestedBalancedWiki: inspectInline("(See https://en.wikipedia.org/wiki/Foo_(bar))"),
  balancedBrackets: inspectInline("[https://example.com/arr[0]]"),
  adjacentSpace: inspectInline("https://a.example/1 https://b.example/2"),
  adjacentParens: inspectInline("(https://a.example/1)(https://b.example/2)"),
}));
""",
    )

    assert res["ipv4"]["anchors"] == [
        {
            "className": "md-link",
            "href": "http://192.168.1.101:8080/api/v1",
            "target": "_blank",
            "rel": "noopener noreferrer",
            "text": "http://192.168.1.101:8080/api/v1",
        }
    ]
    assert res["tailscale"]["anchors"] == [
        {
            "className": "md-link",
            "href": "https://nostromo.tail1234.ts.net:8443/logs?tail=50#live",
            "target": "_blank",
            "rel": "noopener noreferrer",
            "text": "https://nostromo.tail1234.ts.net:8443/logs?tail=50#live",
        }
    ]
    assert res["ipv6"]["anchors"][0]["href"] == "http://[2001:db8::1]:8080/health"
    assert res["ipv6"]["anchors"][0]["text"] == "http://[2001:db8::1]:8080/health"
    assert res["ipv6"]["fullText"] == "Check http://[2001:db8::1]:8080/health."

    assert res["upperScheme"]["anchors"][0]["href"] == "https://example.com/Path"
    assert res["upperScheme"]["anchors"][0]["text"] == "HTTPS://Example.COM/Path"

    assert res["trailingPeriod"]["anchors"][0]["text"] == "http://example.com/path"
    assert res["trailingPeriod"]["fullText"] == "See http://example.com/path."

    assert [a["text"] for a in res["trailingMultiPunct"]["anchors"]] == [
        "https://example.com/a",
        "https://example.com/b",
        "https://example.com/c",
    ]
    assert res["trailingColon"]["anchors"][0]["text"] == "https://example.com/docs"
    assert res["wrappedParens"]["anchors"][0]["text"] == "https://example.com/page"
    assert res["wrappedParens"]["fullText"] == "See (https://example.com/page)."
    assert res["wrappedBrackets"]["anchors"][0]["text"] == "https://example.com/ref"
    assert res["wrappedAngles"]["anchors"][0]["text"] == "https://example.com/angle"
    assert res["prefixColon"]["anchors"][0]["text"] == "https://example.com/colon"
    assert res["prefixDash"]["anchors"][0]["text"] == "https://example.com/dash"

    assert res["balancedWiki"]["anchors"][0]["text"] == "https://en.wikipedia.org/wiki/Foo_(bar)"
    assert res["balancedWiki"]["fullText"] == "See https://en.wikipedia.org/wiki/Foo_(bar)."
    assert (
        res["nestedBalancedWiki"]["anchors"][0]["text"] == "https://en.wikipedia.org/wiki/Foo_(bar)"
    )
    assert res["nestedBalancedWiki"]["fullText"] == "(See https://en.wikipedia.org/wiki/Foo_(bar))"
    assert res["balancedBrackets"]["anchors"][0]["text"] == "https://example.com/arr[0]"
    assert res["balancedBrackets"]["fullText"] == "[https://example.com/arr[0]]"

    assert [a["text"] for a in res["adjacentSpace"]["anchors"]] == [
        "https://a.example/1",
        "https://b.example/2",
    ]
    assert [a["text"] for a in res["adjacentParens"]["anchors"]] == [
        "https://a.example/1",
        "https://b.example/2",
    ]


def test_bare_urls_exclusions_security_emphasis_and_blocks(tmp_path: Path) -> None:
    """AC-3 & AC-6: Code spans, fences, nested links, unsafe schemes, stubs, emphasis & blocks."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    res = _run_markdown_vm(
        js,
        r"""
const jsScheme = "java" + "script:";
const doc = [
  "# Release https://example.com/release",
  "",
  "> Quote with http://192.168.1.101:8080/status.",
  "",
  "- Bullet https://example.com/list-item",
  "- [x] Task https://example.com/task-item",
  "",
  "| Service | URL |",
  "| --- | --- |",
  "| HQ | http://192.168.1.101:8080/api/v1 |",
  "",
  "```bash",
  "curl http://192.168.1.101:8080/not-linked",
  "```",
].join("\n");

console.log(JSON.stringify({
  inlineCode: inspectInline("Run `curl http://192.168.1.101:8080/api/v1` first"),
  insideMdLink: inspectInline("[https://inner.example/a](https://outer.example/b)"),
  unsafeSchemes: inspectInline(
    `${jsScheme}alert(1) data:text/html,hi file:///etc/passwd ` +
    "blob:https://example.com/uuid view-source:https://example.com " +
    "ftp://example.com/a mailto:test@example.com"
  ),
  bareDomains: inspectInline("Visit example.com or www.example.com"),
  wordPrefix: inspectInline("foohttps://example.com bar/http://example.com"),
  stubs: inspectInline("Bad stubs: http:// https:// http://. http://.. http://./foo http://:8080"),
  followedByItalic: inspectInline("See https://example.com*note*"),
  followedByBold: inspectInline("See https://example.com**important**"),
  wrappedItalic: inspectInline("*https://example.com/em*"),
  wrappedBold: inspectInline("**https://example.com/strong**"),
  doc: inspectDoc(doc),
}));
""",
    )

    assert res["inlineCode"]["anchors"] == []
    assert res["inlineCode"]["codes"] == ["curl http://192.168.1.101:8080/api/v1"]

    assert res["insideMdLink"]["nestedAnchor"] is False
    assert res["insideMdLink"]["anchors"] == [
        {
            "className": "md-link",
            "href": "https://outer.example/b",
            "target": "_blank",
            "rel": "noopener noreferrer",
            "text": "https://inner.example/a",
        }
    ]

    assert res["unsafeSchemes"]["anchors"] == []
    assert res["bareDomains"]["anchors"] == []
    assert res["wordPrefix"]["anchors"] == []
    assert res["stubs"]["anchors"] == []
    assert (
        res["stubs"]["fullText"]
        == "Bad stubs: http:// https:// http://. http://.. http://./foo http://:8080"
    )

    assert res["followedByItalic"]["anchors"][0]["text"] == "https://example.com"
    assert res["followedByItalic"]["ems"] == ["note"]
    assert res["followedByBold"]["anchors"][0]["text"] == "https://example.com"
    assert res["followedByBold"]["strongs"] == ["important"]
    assert res["wrappedItalic"]["anchors"][0]["text"] == "https://example.com/em"
    assert res["wrappedItalic"]["ems"] == ["https://example.com/em"]
    assert res["wrappedBold"]["anchors"][0]["text"] == "https://example.com/strong"
    assert res["wrappedBold"]["strongs"] == ["https://example.com/strong"]

    # Block contexts: heading, blockquote, list, task, table linked; fenced code skipped.
    assert [a["text"] for a in res["doc"]["anchors"]] == [
        "https://example.com/release",
        "http://192.168.1.101:8080/status",
        "https://example.com/list-item",
        "https://example.com/task-item",
        "http://192.168.1.101:8080/api/v1",
    ]
    assert res["doc"]["nestedAnchor"] is False


def test_md_link_css_wrapping_contrast_and_uber_chat_wiring(tmp_path: Path) -> None:
    """AC-4 & DES-3/DES-4: Verify .md-link wrapping, WCAG AA contrast, and Uber Chat wiring."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Uber Chat assistant replies render via renderMarkdownToFragment into .md-prose.
    assert "renderMarkdownToFragment(msg.content" in js
    assert "renderMarkdownToFragment(partial" in js

    # .md-link wrapping, underline, and focus-visible rules
    link_block = re.search(
        r"\.md-prose\s+\.md-link[^{]*\{([^}]+)\}",
        css,
        re.S,
    )
    assert link_block is not None
    link_rules = link_block.group(1)
    assert "overflow-wrap: anywhere" in link_rules
    assert "word-break: break-word" in link_rules
    assert "text-decoration: underline" in link_rules
    assert "color: var(--accent)" in link_rules

    focus_block = re.search(
        r"\.md-prose\s+\.md-link:focus-visible[^{]*\{([^}]+)\}",
        css,
        re.S,
    )
    assert focus_block is not None
    assert "outline: 2px solid var(--accent)" in focus_block.group(1)

    # Verify WCAG AA (>= 4.5:1) contrast in both Dark and Light themes
    light_section = css.split('html[data-theme="light"] {', 1)[1].split("}", 1)[0]
    dark_section = css.split(":root {", 1)[1].split("}", 1)[0]

    def _token(section: str, name: str) -> str:
        match = re.search(rf"{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}})\b", section)
        assert match is not None, f"Missing token {name}"
        return match.group(1)

    for section_name, section in (("dark", dark_section), ("light", light_section)):
        accent = _token(section, "--accent")
        info_text = _token(section, "--info-text")
        for surface_token in ("--bg-panel", "--bg-card", "--blockquote-bg"):
            bg = _token(section, surface_token)
            assert contrast_ratio(accent, bg) >= 4.5, (
                f"{section_name} --accent on {surface_token} failed WCAG AA"
            )
            assert contrast_ratio(info_text, bg) >= 4.5, (
                f"{section_name} --info-text hover on {surface_token} failed WCAG AA"
            )


def test_godel_rejected_links_images_and_nested_emphasis_invariants(tmp_path: Path) -> None:
    """GÖDEL Probe 1: Rejected links, images, and emphasis inside links never leak or nest."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    res = _run_markdown_vm(
        js,
        r"""
const jsScheme = "java" + "script:";
console.log(JSON.stringify({
  rejectedMdLinkWithBare: inspectInline(`[check https://inner.example](${jsScheme}alert(1))`),
  rejectedMdLinkThenSafe: inspectInline(`[bad](${jsScheme}alert(1)) then https://safe.example/ok`),
  mdImage: inspectInline("![alt](https://example.com/img.png)"),
  emptyMdLink: inspectInline("[   ](https://example.com/empty)"),
  boldInsideLink: inspectInline("[**https://inner.example**](https://outer.example)"),
  italicInsideLink: inspectInline("[*https://inner.example*](https://outer.example)"),
  tripleStarWrapped: inspectInline("***https://example.com/bolditalic***"),
}));
""",
    )

    assert res["rejectedMdLinkWithBare"]["anchors"] == []
    assert res["rejectedMdLinkWithBare"]["fullText"] == (
        "[check https://inner.example](javascript:alert(1))"
    )
    assert [a["text"] for a in res["rejectedMdLinkThenSafe"]["anchors"]] == [
        "https://safe.example/ok"
    ]
    assert res["mdImage"]["anchors"] == []
    assert res["mdImage"]["fullText"] == "![alt](https://example.com/img.png)"
    assert res["emptyMdLink"]["anchors"] == []
    assert res["boldInsideLink"]["nestedAnchor"] is False
    assert [a["href"] for a in res["boldInsideLink"]["anchors"]] == ["https://outer.example/"]
    assert res["boldInsideLink"]["strongs"] == ["https://inner.example"]
    assert res["italicInsideLink"]["nestedAnchor"] is False
    assert [a["href"] for a in res["italicInsideLink"]["anchors"]] == ["https://outer.example/"]
    assert res["italicInsideLink"]["ems"] == ["https://inner.example"]
    assert [a["text"] for a in res["tripleStarWrapped"]["anchors"]] == [
        "https://example.com/bolditalic"
    ]
    assert res["tripleStarWrapped"]["strongs"] == ["https://example.com/bolditalic"]
    assert res["tripleStarWrapped"]["ems"] == ["https://example.com/bolditalic"]


def test_godel_xss_delimiters_unicode_and_asterisk_boundaries(tmp_path: Path) -> None:
    """GÖDEL Probe 2: XSS delimiters, control chars, Unicode paths, and wildcard asterisks."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    res = _run_markdown_vm(
        js,
        r"""
console.log(JSON.stringify({
  xssAngles: inspectInline("https://example.com/<script>alert(1)</script>"),
  xssDoubleQuote: inspectInline('https://example.com/"onclick="alert(1)'),
  xssSingleQuote: inspectInline("https://example.com/'onmouseover='alert(1)"),
  controlChars: inspectInline("https://example.com/a\u0000b and https://example.com/c\u001fd"),
  unicodePath: inspectInline("https://example.com/café/über?q=🚀"),
  singleStarWildcard: inspectInline("Download https://example.com/files/*.tar.gz now"),
  pairedStarsInPath: inspectInline("See https://example.com/a*b*c"),
}));
""",
    )

    for key in ("xssAngles", "xssDoubleQuote", "xssSingleQuote"):
        assert len(res[key]["anchors"]) == 1
        anchor = res[key]["anchors"][0]
        assert anchor["href"] == "https://example.com/"
        assert anchor["text"] == "https://example.com/"
        assert anchor["target"] == "_blank"
        assert anchor["rel"] == "noopener noreferrer"

    assert [a["text"] for a in res["controlChars"]["anchors"]] == [
        "https://example.com/a",
        "https://example.com/c",
    ]
    assert res["unicodePath"]["anchors"][0]["text"] == "https://example.com/café/über?q=🚀"
    assert (
        res["unicodePath"]["anchors"][0]["href"]
        == "https://example.com/caf%C3%A9/%C3%BCber?q=%F0%9F%9A%80"
    )
    assert [a["text"] for a in res["singleStarWildcard"]["anchors"]] == [
        "https://example.com/files/*.tar.gz"
    ]
    assert [a["text"] for a in res["pairedStarsInPath"]["anchors"]] == ["https://example.com/a"]
    assert res["pairedStarsInPath"]["ems"] == ["b"]


def test_godel_streaming_prefixes_malformed_stubs_and_perf_guard(tmp_path: Path) -> None:
    """GÖDEL Probe 3 & 4: Streaming prefixes, malformed stubs, mixed punct, and adversarial perf."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    res = _run_markdown_vm(
        js,
        r"""
const prefixes = [
  "h", "ht", "htt", "http", "http:", "http:/", "http://",
  "http://192.168.1.101:", "http://192.168.1.101:8080/api",
];
const t0 = Date.now();
const manyStubs = inspectInline("http:// ".repeat(400));
const manyStars = inspectInline("https://example.com/" + "a".repeat(2000) + "*".repeat(200));
const deepEm = inspectInline("*".repeat(20) + "https://example.com/deep" + "*".repeat(20));
const elapsedMs = Date.now() - t0;

console.log(JSON.stringify({
  prefixes: prefixes.map((p) => ({
    input: p,
    anchors: inspectInline(p).anchors.map((a) => a.text),
  })),
  malformed: inspectInline("http:/// http://?a=1 http://#frag http://192.168.1.101:99999/api"),
  mixedPunct: {
    parensDot: inspectInline("See (https://example.com/foo.)"),
    dotParens: inspectInline("See https://example.com/foo)."),
    ellipsis: inspectInline("See https://example.com/foo..."),
    wikiNested: inspectInline("See (https://en.wikipedia.org/wiki/Foo_(bar).:)!"),
  },
  manyStubsCount: manyStubs.anchors.length,
  manyStarsCount: manyStars.anchors.length,
  deepEmFullText: deepEm.fullText,
  elapsedMs,
}));
""",
    )

    for item in res["prefixes"][:7]:
        assert item["anchors"] == [], f"Unexpected anchor for prefix {item['input']!r}"
    assert res["prefixes"][7]["anchors"] == ["http://192.168.1.101"]
    assert res["prefixes"][8]["anchors"] == ["http://192.168.1.101:8080/api"]

    assert res["malformed"]["anchors"] == []
    assert res["malformed"]["fullText"] == (
        "http:/// http://?a=1 http://#frag http://192.168.1.101:99999/api"
    )

    assert res["mixedPunct"]["parensDot"]["anchors"][0]["text"] == "https://example.com/foo"
    assert res["mixedPunct"]["parensDot"]["fullText"] == "See (https://example.com/foo.)"
    assert res["mixedPunct"]["dotParens"]["anchors"][0]["text"] == "https://example.com/foo"
    assert res["mixedPunct"]["ellipsis"]["anchors"][0]["text"] == "https://example.com/foo"
    assert (
        res["mixedPunct"]["wikiNested"]["anchors"][0]["text"]
        == "https://en.wikipedia.org/wiki/Foo_(bar)"
    )
    assert res["mixedPunct"]["wikiNested"]["fullText"] == (
        "See (https://en.wikipedia.org/wiki/Foo_(bar).:)!"
    )

    assert res["manyStubsCount"] == 0
    assert res["manyStarsCount"] == 1
    assert "https://example.com/deep" in res["deepEmFullText"]
    assert res["elapsedMs"] < 1500
