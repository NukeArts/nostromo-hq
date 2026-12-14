"""QA GÖDEL Check adversarial & regression tests for TKT-0013."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_styles_css_path,
)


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
    raise AssertionError("Node.js runtime not found for V8 QA verification")


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _iter_top_level_css_rules(css: str) -> list[tuple[int, str, str]]:
    """Return (order_index, selector, declaration_body) for non-@media top-level rules."""
    text = _strip_css_comments(css)
    rules: list[tuple[int, str, str]] = []
    i = 0
    n = len(text)
    order = 0
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        if text[i] == "@":
            brace = text.find("{", i)
            semi = text.find(";", i)
            if semi != -1 and (brace == -1 or semi < brace):
                i = semi + 1
                continue
            if brace == -1:
                break
            depth = 0
            j = brace
            while j < n:
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                    if depth == 0:
                        i = j + 1
                        break
                j += 1
            else:
                break
            continue
        brace = text.find("{", i)
        if brace == -1:
            break
        sel_group = text[i:brace].strip()
        end = text.find("}", brace)
        if end == -1:
            break
        body = text[brace + 1 : end].strip()
        for sel in sel_group.split(","):
            cleaned = " ".join(sel.strip().split())
            if cleaned:
                rules.append((order, cleaned, body))
                order += 1
        i = end + 1
    return rules


def _css_specificity(selector: str) -> tuple[int, int, int]:
    """Compute W3C Selectors Level 3 specificity (IDs, classes/attrs/pseudos, type selectors)."""
    cleaned = re.sub(r"::[a-zA-Z-]+", "", selector)
    ids = len(re.findall(r"#[A-Za-z0-9_-]+", cleaned))
    classes = len(re.findall(r"\.[A-Za-z0-9_-]+|\[[^\]]+\]|:[A-Za-z-]+(?:\([^)]*\))?", cleaned))
    remainder = re.sub(
        r"#[A-Za-z0-9_-]+|\.[A-Za-z0-9_-]+|\[[^\]]+\]|:[A-Za-z-]+(?:\([^)]*\))?",
        " ",
        cleaned,
    )
    elems = len([tok for tok in re.split(r"[\s>+~]+", remainder.strip()) if tok and tok != "*"])
    return (ids, classes, elems)


def _selector_matches_chain(selector: str, element_chain: list[tuple[str, set[str]]]) -> bool:
    """Match simple descendant/compound selectors against an ancestor-to-target DOM chain.

    Each item in element_chain is (tag_name, set_of_classes), ending with the target element.
    """
    if any(ch in selector for ch in (":", "[", ">", "+", "~", "#")):
        return False
    parts = selector.split()
    if not parts:
        return False

    def _matches_compound(compound: str, tag: str, classes: set[str]) -> bool:
        tag_match = re.match(r"^([a-zA-Z0-9-]+)", compound)
        req_tag = tag_match.group(1).lower() if tag_match else None
        req_classes = set(re.findall(r"\.([A-Za-z0-9_-]+)", compound))
        if req_tag and req_tag != tag:
            return False
        return req_classes <= classes

    # Rightmost compound selector MUST match the target element.
    target_tag, target_classes = element_chain[-1]
    if not _matches_compound(parts[-1], target_tag, target_classes):
        return False

    # Remaining ancestor parts must match earlier elements in order.
    part_idx = len(parts) - 2
    chain_idx = len(element_chain) - 2
    while part_idx >= 0 and chain_idx >= 0:
        if _matches_compound(
            parts[part_idx], element_chain[chain_idx][0], element_chain[chain_idx][1]
        ):
            part_idx -= 1
        chain_idx -= 1
    return part_idx < 0


def _resolve_winning_color(
    css: str, element_chain: list[tuple[str, set[str]]]
) -> tuple[str | None, str | None, tuple[int, int, int] | None]:
    """Resolve the winning direct `color` declaration by CSS specificity + source order."""
    candidates: list[tuple[int, tuple[int, int, int], int, str, str]] = []
    for order, sel, body in _iter_top_level_css_rules(css):
        if not _selector_matches_chain(sel, element_chain):
            continue
        color_matches = re.findall(r"(?<![a-z-])color\s*:\s*([^;]+);", body)
        if not color_matches:
            continue
        raw_val = color_matches[-1].strip()
        important = 1 if raw_val.endswith("!important") else 0
        val = re.sub(r"\s*!important$", "", raw_val).strip()
        candidates.append((important, _css_specificity(sel), order, sel, val))
    if not candidates:
        return None, None, None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _, spec, _, sel, val = candidates[-1]
    return val, sel, spec


def test_godel_probe1_css_specificity_cascade_for_table_metadata_cells(tmp_path: Path) -> None:
    """GÖDEL Probe 1 (DEF-1): .cell-ts & .cell-project color must not be shadowed by .data-table td.

    Reproduces DEF-1: `.data-table td` has specificity (0, 1, 1) and sets
    `color: var(--text-primary)`, which overrides single-class `.cell-ts` (0, 1, 0)
    and `.cell-project` (0, 1, 0) in every browser regardless of source order.
    """
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    ts_chain = [
        ("table", {"data-table"}),
        ("tbody", set()),
        ("tr", set()),
        ("td", {"cell-ts", "mono"}),
    ]
    ts_color, ts_sel, ts_spec = _resolve_winning_color(css, ts_chain)
    assert ts_color == "var(--text-muted)", (
        f"AC-2 specificity defect: <td class='cell-ts mono'> resolved to {ts_color!r} "
        f"(won by {ts_sel!r} {ts_spec}) instead of 'var(--text-muted)'"
    )

    project_chain = [
        ("table", {"data-table"}),
        ("tbody", set()),
        ("tr", set()),
        ("td", {"cell-project", "mono"}),
    ]
    proj_color, proj_sel, proj_spec = _resolve_winning_color(css, project_chain)
    assert proj_color in {"var(--text-secondary)", "var(--text-muted)"}, (
        f"AC-2 specificity defect: <td class='cell-project mono'> resolved to {proj_color!r} "
        f"(won by {proj_sel!r} {proj_spec}) instead of secondary/muted metadata color"
    )

    # Fallback note text must also win over base .note-text and .agent-latest-notes rules.
    fallback_chain = [
        ("div", {"agent-latest-box"}),
        ("div", {"clampable-block"}),
        ("p", {"agent-latest-notes", "note-text", "is-fallback"}),
    ]
    fb_color, fb_sel, fb_spec = _resolve_winning_color(css, fallback_chain)
    assert fb_color == "var(--text-muted)", (
        f"Fallback note resolved to {fb_color!r} (won by {fb_sel!r} {fb_spec})"
    )


def test_godel_probe2_failing_test_count_phrases_never_styled_green(tmp_path: Path) -> None:
    """GÖDEL Probe 2 (DEF-3): Failing test-count phrases must NEVER get green .note-token-tests.

    Reproduces DEF-3: phrases like '3 tests failed', '2 pytest tests failed',
    '5/5 tests failed', and '2 tests failing' currently highlight the count/ratio
    prefix in green (.note-token-tests) instead of warning/amber (.note-token-tests-partial).
    """
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, textContent: txt, children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
function inspect(node) {
  const tokens = [];
  function walk(n) {
    if (n.tagName === "code") tokens.push({ cls: n.className, text: n.textContent });
    if (n.children.length === 0) return n.textContent;
    return n.children.map(walk).join("");
  }
  return { text: walk(node), tokens };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED, ctx);

const failingNotes = [
  "QA FAIL: 3 tests failed and 2 pytest tests failed",
  "Regression: 5/5 tests failed, 2 tests failing, 1 test failed",
  "CI failure: 4 tests fail on main",
];
const out = failingNotes.map((note) => {
  const collapsed = inspect(ctx.renderRunNoteTokens(note));
  const structDiv = mkNode("div", "note-structured");
  ctx.populateStructuredTelemetryNote(structDiv, note);
  const expanded = inspect(structDiv);
  return { note, collapsed, expanded };
});
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"COMBINED": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    results = json.loads(proc.stdout)
    for item in results:
        assert item["collapsed"]["text"] == item["note"]
        for surface in ("collapsed", "expanded"):
            green_tokens = [
                tok
                for tok in item[surface]["tokens"]
                if "note-token-tests" in tok["cls"].split()
                and "note-token-tests-partial" not in tok["cls"].split()
            ]
            assert green_tokens == [], (
                f"Failing note {item['note']!r} ({surface}) produced green success tokens: "
                f"{green_tokens!r}"
            )


def test_godel_probe3_live_runs_jsonl_corpus_replay_and_expanded_parity(tmp_path: Path) -> None:
    """GÖDEL Probe 3: Replay ~/.agent-telemetry/runs.jsonl in collapsed & expanded views."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

    runs_path = Path.home() / ".agent-telemetry" / "runs.jsonl"
    if runs_path.is_file():
        notes = [
            str(json.loads(line).get("notes") or "")
            for line in runs_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    else:
        notes = []

    # Always include representative historical entries for deterministic checks on fresh hosts.
    synthetic_baseline = [
        "TKT-0005 QA Cycle 1 FAIL: 119/123 passed; 7 GÖDEL probes found DEF-1..DEF-4.",
        "TKT-0007 QA Cycle 1 FAIL: 137/139 passed (ruff clean); 5 GÖDEL probes found DEF-1.",
        "TKT-0008 QA FAIL (Cycle 1): ruff ok, 52/54 pytest; 4 GÖDEL probes found clamp desync.",
        "TKT-0011 shipped (b7eaced): Cycle 1 QA+GÖDEL & UI PASS, ruff & 169/169 pytest pass.",
    ]
    corpus = notes + synthetic_baseline

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, textContent: txt, children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
function walkTree(node, inCode = false) {
  let nested = false;
  const codes = [];
  const tags = new Set();
  function walk(n, inside) {
    tags.add(n.tagName);
    const isCode = n.tagName === "code";
    if (isCode && inside) nested = true;
    if (isCode) codes.push({ cls: n.className, text: n.textContent });
    if (n.children.length === 0) return n.textContent;
    return n.children.map((c) => walk(c, inside || isCode)).join("");
  }
  const text = walk(node, inCode);
  return { text, codes, nested, tags: Array.from(tags) };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
const payload = JSON.parse(require("fs").readFileSync(0, "utf8"));
vm.createContext(ctx);
vm.runInContext(payload.combined, ctx);

const corpus = payload.corpus;
let textMismatches = 0;
let nestedCollapsed = 0;
let nestedExpanded = 0;
let partialMatches = [];
let greenPartials = [];
for (const raw of corpus) {
  const normalized = ctx.normalizeClampText(raw);
  const cRes = walkTree(ctx.renderRunNoteTokens(normalized));
  if (cRes.text !== normalized) textMismatches++;
  if (cRes.nested) nestedCollapsed++;
  for (const tok of cRes.codes) {
    if (tok.cls.includes("note-token-tests-partial")) partialMatches.push(tok.text);
    const rm = /^(\d+)\/(\d+)\s+/.exec(tok.text);
    if (rm && rm[1] !== rm[2] && !tok.cls.includes("note-token-tests-partial")) {
      greenPartials.push(tok);
    }
  }
  const structDiv = mkNode("div", "note-structured");
  ctx.populateStructuredTelemetryNote(structDiv, normalized);
  const eRes = walkTree(structDiv);
  if (eRes.nested) nestedExpanded++;
}
console.log(JSON.stringify({
  count: corpus.length,
  textMismatches,
  nestedCollapsed,
  nestedExpanded,
  partialMatches,
  greenPartials,
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=json.dumps({"combined": combined, "corpus": corpus}),
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["count"] >= 4
    assert out["textMismatches"] == 0
    assert out["nestedCollapsed"] == 0
    assert out["nestedExpanded"] == 0
    assert out["greenPartials"] == []
    assert "52/54 pytest" in out["partialMatches"]
    assert "137/139 passed" in out["partialMatches"]
    assert "119/123 passed" in out["partialMatches"]


def test_godel_probe4_adversarial_xss_unicode_prototype_and_boundary_matrix(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: XSS, Unicode/emoji, prototype keywords, date/decimal traps & ranges."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, textContent: txt, children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
function inspect(node) {
  const codes = [];
  const tags = new Set();
  let nested = false;
  function walk(n, inCode) {
    tags.add(n.tagName);
    const isToken = n.tagName === "code" || n.tagName === "button";
    if (isToken && inCode) nested = true;
    if (isToken) codes.push({ cls: n.className, text: n.textContent });
    if (n.children.length === 0) return n.textContent;
    return n.children.map((c) => walk(c, inCode || isToken)).join("");
  }
  const text = walk(node, false);
  return { text, codes, tags: Array.from(tags).sort(), nested };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED, ctx);

function both(s) {
  const c = inspect(ctx.renderRunNoteTokens(s));
  const div = mkNode("div", "note-structured");
  ctx.populateStructuredTelemetryNote(div, s);
  const e = inspect(div);
  return { c, e };
}

console.log(JSON.stringify({
  xss: both("TKT-0013 <script>alert(1)</script> <svg onload=alert(1)> (b7eaced) 169/169 pytest"),
  unicode: both("🚀 TKT-0013 (b7eaced) — 169/169 pytest pass — GÖDEL ✓"),
  proto: both("constructor __proto__ toString valueOf hasOwnProperty TKT-0013"),
  decimalsAndDates: both(
    "Decimal 1.5 tests, 3.14/3.14 tests, 2026/12/09 tests, a/5/5 tests, #1a2b3c4"
  ),
  leadingZeros: both("007/007 tests and 00/00 tests and 05/07 pytest"),
  ranges: both("b7eaced..12acdbc and b7eaced...12acdbc and b7eaced->12acdbc"),
  caseGuards: both("B7EACED b7eAced tkt-0013 TKT-0013a X_TKT-0013"),
  newlineNoCrossMatch: both("169/169\npytest and 151\ntests"),
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"COMBINED": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)

    # Zero XSS tags, zero nested code, exact collapsed text fidelity
    for key, res in out.items():
        assert res["c"]["nested"] is False, f"Nested code in collapsed {key}"
        assert res["e"]["nested"] is False, f"Nested code in expanded {key}"
        assert set(res["c"]["tags"]) <= {"#frag", "#text", "code", "button"}, (
            f"Bad collapsed tags in {key}"
        )
        assert not (set(res["e"]["tags"]) & {"script", "svg", "img", "iframe"}), (
            f"XSS tag in expanded {key}: {res['e']['tags']}"
        )

    assert out["xss"]["c"]["codes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest"},
    ]
    assert out["unicode"]["c"]["codes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest pass"},
    ]
    assert out["proto"]["c"]["codes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
    ]
    assert out["decimalsAndDates"]["c"]["codes"] == []
    assert out["decimalsAndDates"]["e"]["codes"] == []
    assert out["leadingZeros"]["c"]["codes"] == [
        {"cls": "note-token note-token-tests", "text": "007/007 tests"},
        {"cls": "note-token note-token-tests-partial", "text": "00/00 tests"},
        {"cls": "note-token note-token-tests-partial", "text": "05/07 pytest"},
    ]
    assert [c["text"] for c in out["ranges"]["c"]["codes"]] == [
        "b7eaced",
        "12acdbc",
        "b7eaced",
        "12acdbc",
        "b7eaced",
        "12acdbc",
    ]
    assert out["caseGuards"]["c"]["codes"] == []
    assert out["newlineNoCrossMatch"]["c"]["codes"] == []


def test_godel_probe5_redos_torture_and_extended_invariants(tmp_path: Path) -> None:
    """GÖDEL Probe 5: Linear-time ReDoS torture across collapsed & expanded tokenizers + hygiene."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, textContent: txt, children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED, ctx);

const payloads = [
  "TKT-".repeat(2000),
  "123/456 ".repeat(1200),
  "a1b2c3d".repeat(1200),
  "11111111111111111111/22222222222222222222 tests ".repeat(250),
  "#1a2b3c4 ".repeat(1200),
  "0/0 pytest tests passing ".repeat(400),
  "169/169" + " ".repeat(4000) + "pytest",
];

const timings = payloads.map((payload, idx) => {
  const cpu0 = process.cpuUsage();
  const frag = ctx.renderRunNoteTokens(payload);
  const d0 = process.cpuUsage(cpu0);
  const collapsedMs = (d0.user + d0.system) / 1000;

  const cpu1 = process.cpuUsage();
  const frag2 = mkNode("#frag");
  ctx.appendTechnicalTokenChips(frag2, payload);
  const d1 = process.cpuUsage(cpu1);
  const expandedMs = (d1.user + d1.system) / 1000;

  return { idx, len: payload.length, collapsedMs, expandedMs, cNodes: frag.children.length };
});
console.log(JSON.stringify(timings));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"COMBINED": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    timings = json.loads(proc.stdout)
    for item in timings:
        assert item["collapsedMs"] < 250.0, f"Slow collapsed tokenizer: {item}"
        assert item["expandedMs"] < 250.0, f"Slow expanded tokenizer: {item}"


def _extract_media_block(css: str, media_query_prefix: str) -> str:
    """Return the inner CSS text of a matching @media block."""
    text = _strip_css_comments(css)
    start = text.index(media_query_prefix)
    brace = text.index("{", start)
    depth = 0
    for idx in range(brace, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[brace + 1 : idx]
    raise AssertionError(f"Unclosed @media block for {media_query_prefix!r}")


def _resolve_winning_property(
    rules: list[tuple[int, str, str]],
    element_chain: list[tuple[str, set[str]]],
    prop: str,
) -> tuple[str | None, str | None, tuple[int, int, int] | None]:
    """Resolve the winning CSS declaration for `prop` by !important, specificity, and order."""
    prop_re = re.compile(rf"(?<![a-z-]){re.escape(prop)}\s*:\s*([^;]+);")
    candidates: list[tuple[int, tuple[int, int, int], int, str, str]] = []
    for order, sel, body in rules:
        if not _selector_matches_chain(sel, element_chain):
            continue
        matches = prop_re.findall(body)
        if not matches:
            continue
        raw_val = matches[-1].strip()
        important = 1 if raw_val.endswith("!important") else 0
        val = re.sub(r"\s*!important$", "", raw_val).strip()
        candidates.append((important, _css_specificity(sel), order, sel, val))
    if not candidates:
        return None, None, None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _, spec, _, sel, val = candidates[-1]
    return val, sel, spec


def test_godel_probe6_full_table_cascade_and_mobile_badge_link_touch_target(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 6 (Cycle 2): Full table-cell cascade & mobile .badge-link >= 34px resolution."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    desktop_rules = _iter_top_level_css_rules(css)
    mobile_css = _extract_media_block(css, "@media (max-width: 640px)")
    mobile_only_rules = _iter_top_level_css_rules(mobile_css)
    offset = len(desktop_rules)
    mobile_rules = desktop_rules + [
        (offset + order, sel, body) for order, sel, body in mobile_only_rules
    ]

    table_prefix: list[tuple[str, set[str]]] = [
        ("table", {"data-table"}),
        ("tbody", set()),
        ("tr", set()),
    ]

    # Every cell & inline token in .data-table resolves to its intended contrast-ladder color.
    expected_colors: list[tuple[list[tuple[str, set[str]]], str]] = [
        ([*table_prefix, ("td", {"cell-ts", "mono"})], "var(--text-muted)"),
        ([*table_prefix, ("td", {"cell-project", "mono"})], "var(--text-secondary)"),
        ([*table_prefix, ("td", {"cell-notes"})], "var(--text-primary)"),
        ([*table_prefix, ("td", {"table-empty"})], "var(--text-secondary)"),
        ([*table_prefix, ("td", {"cell-notes"}), ("p", {"note-text"})], "var(--text-primary)"),
        (
            [*table_prefix, ("td", {"cell-notes"}), ("p", {"note-text", "is-fallback"})],
            "var(--text-muted)",
        ),
        (
            [
                *table_prefix,
                ("td", {"cell-notes"}),
                ("p", {"note-text"}),
                ("code", {"note-token", "note-token-ticket"}),
            ],
            "var(--info-text)",
        ),
        (
            [
                *table_prefix,
                ("td", {"cell-notes"}),
                ("p", {"note-text"}),
                ("code", {"note-token", "note-token-sha"}),
            ],
            "var(--neutral-text)",
        ),
        (
            [
                *table_prefix,
                ("td", {"cell-notes"}),
                ("p", {"note-text"}),
                ("code", {"note-token", "note-token-tests"}),
            ],
            "var(--ok-text)",
        ),
        (
            [
                *table_prefix,
                ("td", {"cell-notes"}),
                ("p", {"note-text"}),
                ("code", {"note-token", "note-token-tests-partial"}),
            ],
            "var(--warn-text)",
        ),
    ]
    for chain, expected in expected_colors:
        val, sel, spec = _resolve_winning_property(desktop_rules, chain, "color")
        assert val == expected, (
            f"Cascade mismatch for {chain[-1]}: got {val!r} (via {sel!r} {spec}), "
            f"expected {expected!r}"
        )

    # UI-DEF-2: Desktop .badge-link remains compact; mobile (<=640px) wins >=34px touch target.
    badge_link_chain = [
        *table_prefix,
        ("td", set()),
        ("button", {"badge", "badge-info", "badge-link"}),
    ]
    desk_min_h, _, _ = _resolve_winning_property(desktop_rules, badge_link_chain, "min-height")
    desk_pad, _, _ = _resolve_winning_property(desktop_rules, badge_link_chain, "padding")
    assert desk_min_h is None, f"Desktop .badge-link leaked min-height: {desk_min_h!r}"
    assert desk_pad == "2px 9px"

    mob_min_h, _, _ = _resolve_winning_property(mobile_rules, badge_link_chain, "min-height")
    mob_disp, _, _ = _resolve_winning_property(mobile_rules, badge_link_chain, "display")
    mob_align, _, _ = _resolve_winning_property(mobile_rules, badge_link_chain, "align-items")
    mob_justify, _, _ = _resolve_winning_property(mobile_rules, badge_link_chain, "justify-content")
    mob_pad, _, _ = _resolve_winning_property(mobile_rules, badge_link_chain, "padding")
    assert mob_min_h == "34px", f"Mobile .badge-link min-height resolved to {mob_min_h!r}"
    assert mob_disp == "inline-flex"
    assert mob_align == "center"
    assert mob_justify == "center"
    assert mob_pad == "6px 10px"

    # Mobile table cell padding & notes min-width (upgraded to 240px in TKT-0023) stay intact.
    mob_td_pad, _, _ = _resolve_winning_property(
        mobile_rules, [*table_prefix, ("td", {"cell-notes"})], "padding"
    )
    mob_notes_min_w, _, _ = _resolve_winning_property(
        mobile_rules, [*table_prefix, ("td", {"cell-notes"})], "min-width"
    )
    assert mob_td_pad == "10px 10px"
    assert mob_notes_min_w == "240px"


def test_godel_probe7_clampable_note_lifecycle_state_persistence_and_duplicate_keys(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 7 (Cycle 2): Full createClampableNote expand/poll/collapse & duplicate keys."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    helpers_slice = js[js.index("function shortHash") : js.index("const TICKET_STATUS_LABELS")]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{helpers_slice}\n{note_slice}"

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  const node = {
    tagName: tag,
    textContent: txt,
    children: [],
    attrs: {},
    listeners: {},
    get className() { return Array.from(classes).join(" "); },
    get firstChild() { return this.children[0] || null; },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
      toggle: (x, force) => {
        const next = force === undefined ? !classes.has(x) : Boolean(force);
        if (next) classes.add(x); else classes.delete(x);
        return next;
      },
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn) { this.listeners[ev] = fn; },
    removeChild(c) {
      const idx = this.children.indexOf(c);
      if (idx >= 0) this.children.splice(idx, 1);
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
  return node;
}
function inspect(node) {
  const codes = [];
  let nested = false;
  function walk(n, inCode) {
    const isToken = n.tagName === "code" || n.tagName === "button";
    if (isToken && inCode) nested = true;
    if (isToken) codes.push({ cls: n.className, text: n.textContent });
    if (n.children.length === 0) return n.textContent;
    return n.children.map((c) => walk(c, inCode || isToken)).join("");
  }
  return { text: walk(node, false), codes, nested };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 140,
  MAX_EXPANDED_NOTES: 200,
  clampDomSeq: 0,
  state: { expandedNotes: new Set() },
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED, ctx);

const longText =
  "TKT-0013 QA Cycle 2 audit (b5e5f6f): verified 3 tests failed stays amber while " +
  "178/178 pytest pass stays green; confirmed mobile .badge-link >=34px and zero overflow.";
const run = {
  ts: "2026-12-09T23:42:38+01:00",
  project: "nostromo-hq",
  role: "dev",
  status: "ok",
  notes: longText,
};
const seen = new Map();
const sig = ctx.buildRunSignature(run);
const key0 = ctx.buildRunNoteKey("overview", run, ctx.nextDuplicateIndex(seen, sig));
const key1 = ctx.buildRunNoteKey("overview", run, ctx.nextDuplicateIndex(seen, sig));

// 1. Initial collapsed render
const wrap0 = ctx.createClampableNote({ text: longText, key: key0 });
const region0 = wrap0.children[0];
const p0 = region0.children[0];
const struct0 = region0.children[1];
const btn0 = wrap0.children[1];
const initial = {
  pClass: p0.className,
  structClass: struct0.className,
  structChildren: struct0.children.length,
  btnText: btn0.textContent,
  ariaExpanded: btn0.attrs["aria-expanded"],
  collapsed: inspect(p0),
};

// 2. Click "Show more"
btn0.listeners.click();
const expanded = {
  pClass: p0.className,
  structClass: struct0.className,
  btnText: btn0.textContent,
  ariaExpanded: btn0.attrs["aria-expanded"],
  expandedKeySaved: ctx.state.expandedNotes.has(key0),
  otherKeyUnaffected: !ctx.state.expandedNotes.has(key1),
  structured: inspect(struct0),
};

// 3. Simulated 15s polling re-render with same key0 & sibling key1
const wrap0Poll = ctx.createClampableNote({ text: longText, key: key0 });
const wrap1Poll = ctx.createClampableNote({ text: longText, key: key1 });
const polled = {
  row0StructClass: wrap0Poll.children[0].children[1].className,
  row0BtnText: wrap0Poll.children[1].textContent,
  row0Aria: wrap0Poll.children[1].attrs["aria-expanded"],
  row0Structured: inspect(wrap0Poll.children[0].children[1]),
  row1BtnText: wrap1Poll.children[1].textContent,
  row1StructClass: wrap1Poll.children[0].children[1].className,
};

// 4. Click "Show less" on polled row0
wrap0Poll.children[1].listeners.click();
const recollapsed = {
  pClass: wrap0Poll.children[0].children[0].className,
  structClass: wrap0Poll.children[0].children[1].className,
  btnText: wrap0Poll.children[1].textContent,
  ariaExpanded: wrap0Poll.children[1].attrs["aria-expanded"],
  expandedKeyCleared: !ctx.state.expandedNotes.has(key0),
};

// 5. Short note, fallback placeholders, and numeric 0 edge case
const shortWrap = ctx.createClampableNote({ text: "TKT-0013 (b5e5f6f): 178/178 pytest pass." });
const emptyWrap = ctx.createClampableNote({ text: "   ", fallback: "—" });
const nullWrap = ctx.createClampableNote({
  text: null,
  fallback: "No notes recorded for this run.",
});
const zeroWrap = ctx.createClampableNote({ text: 0 });
const zeroTokens = inspect(ctx.renderRunNoteTokens(0));

console.log(JSON.stringify({
  keysDistinct: key0 !== key1,
  initial,
  expanded,
  polled,
  recollapsed,
  shortChildCount: shortWrap.children.length,
  shortInspect: inspect(shortWrap.children[0]),
  emptyClass: emptyWrap.children[0].className,
  emptyText: emptyWrap.children[0].textContent,
  nullClass: nullWrap.children[0].className,
  nullText: nullWrap.children[0].textContent,
  zeroWrapText: inspect(zeroWrap.children[0]).text,
  zeroTokensText: zeroTokens.text,
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"COMBINED": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)

    assert out["keysDistinct"] is True
    assert "is-clamped-2" in out["initial"]["pClass"].split()
    assert "hidden" in out["initial"]["structClass"].split()
    assert out["initial"]["structChildren"] == 0  # lazy build until expanded
    assert out["initial"]["btnText"] == "Show more"
    assert out["initial"]["ariaExpanded"] == "false"
    assert out["initial"]["collapsed"]["nested"] is False
    assert out["initial"]["collapsed"]["codes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b5e5f6f"},
        {"cls": "note-token note-token-tests-partial", "text": "3 tests failed"},
        {"cls": "note-token note-token-tests", "text": "178/178 pytest pass"},
    ]

    assert "hidden" in out["expanded"]["pClass"].split()
    assert "hidden" not in out["expanded"]["structClass"].split()
    assert out["expanded"]["btnText"] == "Show less"
    assert out["expanded"]["ariaExpanded"] == "true"
    assert out["expanded"]["expandedKeySaved"] is True
    assert out["expanded"]["otherKeyUnaffected"] is True
    assert out["expanded"]["structured"]["nested"] is False
    assert {
        "cls": "note-token note-token-tests-partial",
        "text": "3 tests failed",
    } in out["expanded"]["structured"]["codes"]
    assert {
        "cls": "note-token note-token-tests",
        "text": "178/178 pytest pass",
    } in out["expanded"]["structured"]["codes"]

    assert "hidden" not in out["polled"]["row0StructClass"].split()
    assert out["polled"]["row0BtnText"] == "Show less"
    assert out["polled"]["row0Aria"] == "true"
    assert out["polled"]["row0Structured"]["nested"] is False
    assert out["polled"]["row1BtnText"] == "Show more"
    assert "hidden" in out["polled"]["row1StructClass"].split()

    assert "is-clamped-2" in out["recollapsed"]["pClass"].split()
    assert "hidden" in out["recollapsed"]["structClass"].split()
    assert out["recollapsed"]["btnText"] == "Show more"
    assert out["recollapsed"]["ariaExpanded"] == "false"
    assert out["recollapsed"]["expandedKeyCleared"] is True

    assert out["shortChildCount"] == 1
    assert len(out["shortInspect"]["codes"]) == 3
    assert "is-fallback" in out["emptyClass"].split()
    assert out["emptyText"] == "—"
    assert "is-fallback" in out["nullClass"].split()
    assert out["nullText"] == "No notes recorded for this run."
    assert out["zeroWrapText"] == "0"
    assert out["zeroTokensText"] == "0"


def test_godel_probe8_cycle2_nonpass_variants_mixed_notes_and_static_security_hygiene(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 8 (Cycle 2): Mixed pass/fail/skip/error tokens + security & cache hygiene."""
    client = _make_client(tmp_path)
    index_res = client.get("/")
    css_match = re.search(r"/static/styles\.css\?v=([0-9a-f]{8})", index_res.text)
    js_match = re.search(r"/static/app\.js\?v=([0-9a-f]{8})", index_res.text)
    assert css_match is not None
    assert js_match is not None

    css_res = client.get(css_match.group(0))
    js_res = client.get(js_match.group(0))

    assert index_res.status_code == 200
    assert css_res.status_code == 200
    assert js_res.status_code == 200
    assert index_res.headers.get("cache-control") == "no-cache"
    assert css_res.headers.get("cache-control") == "no-cache"
    assert js_res.headers.get("cache-control") == "no-cache"

    assert css_res.content == (materialized_styles_css_path()).read_bytes()
    assert js_res.content == (materialized_app_js_path()).read_bytes()
    assert css_match.group(1) == hashlib.sha256(css_res.content).hexdigest()[:8]
    assert js_match.group(1) == hashlib.sha256(js_res.content).hexdigest()[:8]

    # Zero forbidden DOM/eval sinks in app.js, zero external URLs in index.html/styles.css.
    js = js_res.text
    css = css_res.text
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "DOMParser",
        "eval(",
        "new Function",
    ):
        assert sink not in js, f"Forbidden sink {sink!r} found in app.js"
    external_urls_html = [
        url
        for url in re.findall(r"https?://[^\s'\"<>]+", index_res.text)
        if url != "http://www.w3.org/2000/svg"
    ]
    assert external_urls_html == [], f"Unexpected external URLs in index.html: {external_urls_html}"
    assert re.search(r"https?://", css) is None
    stripped_css = _strip_css_comments(css)
    assert stripped_css.count("{") == stripped_css.count("}"), "Unbalanced braces in styles.css"

    # Mixed pass + fail/error/skip tokens in a single note (collapsed & expanded) with zero bleed.
    node_bin = _find_node_binary()
    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

    harness = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, textContent: txt, children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
function inspect(node) {
  const codes = [];
  let nested = false;
  function walk(n, inCode) {
    const isToken = n.tagName === "code" || n.tagName === "button";
    if (isToken && inCode) nested = true;
    if (isToken) codes.push({ cls: n.className, text: n.textContent });
    if (n.children.length === 0) return n.textContent;
    return n.children.map((c) => walk(c, inCode || isToken)).join("");
  }
  return { text: walk(node, false), codes, nested };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: {
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  },
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mkNode("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED, ctx);

const mixedNote =
  "TKT-0013 (b5e5f6f): 3 tests failed, 2 tests skipped, 2 pytest error, " +
  "5/5 tests FAILED, 3 tests Fail, 0 tests failed, 175/178 pytest; " +
  "after fix -> 178/178 pytest pass.";
const collapsed = inspect(ctx.renderRunNoteTokens(mixedNote));
const div = mkNode("div", "note-structured");
ctx.populateStructuredTelemetryNote(div, mixedNote);
const expanded = inspect(div);
console.log(JSON.stringify({ mixedNote, collapsed, expanded }));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"COMBINED": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    expected_tokens = [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b5e5f6f"},
        {"cls": "note-token note-token-tests-partial", "text": "3 tests failed"},
        {"cls": "note-token note-token-tests-partial", "text": "2 tests skipped"},
        {"cls": "note-token note-token-tests-partial", "text": "2 pytest error"},
        {"cls": "note-token note-token-tests-partial", "text": "5/5 tests FAILED"},
        {"cls": "note-token note-token-tests-partial", "text": "3 tests Fail"},
        {"cls": "note-token note-token-tests-partial", "text": "0 tests failed"},
        {"cls": "note-token note-token-tests-partial", "text": "175/178 pytest"},
        {"cls": "note-token note-token-tests", "text": "178/178 pytest pass"},
    ]
    assert out["collapsed"]["text"] == out["mixedNote"]
    assert out["collapsed"]["nested"] is False
    assert out["collapsed"]["codes"] == expected_tokens
    assert out["expanded"]["nested"] is False
    assert out["expanded"]["codes"] == expected_tokens
