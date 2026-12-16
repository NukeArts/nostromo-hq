"""Regression tests for TKT-0364 shared inline backtick-span lexer refactor."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from tests._test_helpers import REPO_ROOT, make_settings, run_node_js

JS_DIR = REPO_ROOT / "src" / "nostromo_hq" / "static" / "js"


def _extract_js_function(source: str, fn_name: str) -> str:
    """Extract a brace-balanced top-level function declaration by name."""
    match = re.search(rf"function\s+{re.escape(fn_name)}\s*\(", source)
    assert match is not None, f"Function {fn_name} not found"
    brace_start = source.index("{", match.end())
    depth = 0
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[match.start() : idx + 1]
    raise AssertionError(f"Unclosed braces for function {fn_name}")


def test_shared_backtick_helpers_deduplicate_all_four_callers_and_stay_modular() -> None:
    """Verify helper placement, caller delegation, and <= 800-line file budgets."""
    note_parsing = (JS_DIR / "note-text-parsing.js").read_text(encoding="utf-8")
    verdict_format = (JS_DIR / "verdict-format.js").read_text(encoding="utf-8")
    boss_friction = (JS_DIR / "boss-friction-helpers.js").read_text(encoding="utf-8")

    assert len(note_parsing.splitlines()) <= 800
    assert len(verdict_format.splitlines()) <= 800
    assert len(boss_friction.splitlines()) <= 800

    assert "function forEachInlineBacktickSpan(" in note_parsing
    assert "function buildJumpOrFallbackNode(" in verdict_format

    for source, fn_name, uses_jump_helper in (
        (verdict_format, "buildInteractiveJumpFragment", True),
        (verdict_format, "renderRunNoteTokens", True),
        (verdict_format, "renderStructuredInlineTokens", True),
        (boss_friction, "renderBossFrictionTokens", False),
    ):
        fn_src = _extract_js_function(source, fn_name)
        assert "forEachInlineBacktickSpan(" in fn_src
        assert "indexBacktickRuns(" not in fn_src
        assert "findNextBacktickRun(" not in fn_src
        if uses_jump_helper:
            assert "buildJumpOrFallbackNode(" in fn_src


def test_shared_backtick_span_lexer_and_four_callers_runtime_parity(tmp_path) -> None:
    """Verify CommonMark backtick matching, space stripping, and all four callers in Node."""
    client = TestClient(create_app(make_settings(tmp_path)))
    app_js = client.get("/static/app.js").text

    md_idx_slice = app_js[
        app_js.index("function indexBacktickRuns(") : app_js.index("function findClosingBold(")
    ]
    note_parsing_src = (JS_DIR / "note-text-parsing.js").read_text(encoding="utf-8")
    verdict_format_src = (JS_DIR / "verdict-format.js").read_text(encoding="utf-8")
    boss_friction_src = (JS_DIR / "boss-friction-helpers.js").read_text(encoding="utf-8")

    bundle_src = "\n".join(
        [
            md_idx_slice,
            note_parsing_src,
            verdict_format_src,
            boss_friction_src,
        ]
    )

    script = f"""
const assert = require("assert");
const vm = require("vm");

function mkNode(tag, cls = "", txt = "") {{
  const attrs = Object.create(null);
  return {{
    tagName: tag,
    className: cls || "",
    textContent: String(txt ?? ""),
    type: "",
    attrs,
    children: [],
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; }},
    addEventListener() {{}},
    appendChild(c) {{
      if (c && c.tagName === "#frag") this.children.push(...c.children);
      else if (c) this.children.push(c);
      return c;
    }},
  }};
}}

const ctx = {{
  Map,
  Set,
  RegExp,
  Math,
  String,
  Array,
  Boolean,
  Object,
  document: {{
    createDocumentFragment: () => mkNode("#frag"),
    createTextNode: (t) => mkNode("#text", "", t),
  }},
  el: (tag, cls, txt) => mkNode(tag, cls, txt),
}};

vm.runInNewContext({bundle_src!r}, ctx);

// 1. Direct tests of forEachInlineBacktickSpan
const events = [];
ctx.forEachInlineBacktickSpan(
  "pre `` `inner` `` mid `   ` tail `unclosed",
  {{
    onPlain(p) {{ events.push(["plain", p]); }},
    onCode(c, raw) {{ events.push(["code", c, raw]); }},
  }}
);
assert.deepStrictEqual(events, [
  ["plain", "pre "],
  ["code", "`inner`", "`` `inner` ``"],
  ["plain", " mid "],
  ["code", "   ", "`   `"],
  ["plain", " tail `unclosed"],
]);

// Empty / null / undefined produce zero callbacks; 0 produces "0"
const emptyEvents = [];
ctx.forEachInlineBacktickSpan("", {{ onPlain: (p) => emptyEvents.push(p) }});
ctx.forEachInlineBacktickSpan(null, {{ onPlain: (p) => emptyEvents.push(p) }});
ctx.forEachInlineBacktickSpan(undefined, {{ onPlain: (p) => emptyEvents.push(p) }});
assert.deepStrictEqual(emptyEvents, []);

const zeroEvents = [];
ctx.forEachInlineBacktickSpan(0, {{ onPlain: (p) => zeroEvents.push(p) }});
assert.deepStrictEqual(zeroEvents, ["0"]);

// 2. buildInteractiveJumpFragment: non-jump code returns null; jump code returns buttons
assert.strictEqual(ctx.buildInteractiveJumpFragment("only `plain code` here"), null);

const jumpFrag = ctx.buildInteractiveJumpFragment(
  "See ` TKT-0364 ` and ``.agent-board/SPEC.md`` plus `not_jump`",
  {{ project: "nostromo-hq" }}
);
assert.ok(jumpFrag !== null);
assert.deepStrictEqual(
  jumpFrag.children.map((n) => [n.tagName, n.className, n.textContent]),
  [
    ["#text", "", "See "],
    ["button", "note-token note-token-ticket note-token-link", "TKT-0364"],
    ["#text", "", " and "],
    ["button", "note-token note-token-artifact note-token-link", ".agent-board/SPEC.md"],
    ["#text", "", " plus "],
    ["#text", "", "`not_jump`"],
  ]
);

// 3. renderRunNoteTokens: backtick jump -> button, non-jump -> raw text, bare ratio -> code chip
const runFrag = ctx.renderRunNoteTokens(
  "Shipped `TKT-0364` with `raw_code` (12/12 pytest passed)",
  {{ project: "nostromo-hq" }}
);
assert.deepStrictEqual(
  runFrag.children.map((n) => [n.tagName, n.className, n.textContent]),
  [
    ["#text", "", "Shipped "],
    ["button", "note-token note-token-ticket note-token-link", "TKT-0364"],
    ["#text", "", " with "],
    ["#text", "", "`raw_code`"],
    ["#text", "", " ("],
    ["code", "note-token note-token-tests", "12/12 pytest passed"],
    ["#text", "", ")"],
  ]
);

// 4. renderStructuredInlineTokens: backtick jump -> button, non-jump -> md-inline-code
const structFrag = ctx.renderStructuredInlineTokens(
  "Ref `QA_REPORT.md` and `` `code` ``",
  {{ project: "nostromo-hq" }}
);
assert.deepStrictEqual(
  structFrag.children.map((n) => [n.tagName, n.className, n.textContent]),
  [
    ["#text", "", "Ref "],
    ["button", "note-token note-token-artifact note-token-link", "QA_REPORT.md"],
    ["#text", "", " and "],
    ["code", "md-inline-code", "`code`"],
  ]
);

// 5. renderBossFrictionTokens: backtick span -> md-inline-code, bare ticket/sha -> code chips
const frictionFrag = ctx.renderBossFrictionTokens(
  "Conflict in `` `file.js` `` for TKT-0364 at 1a2b3c4"
);
assert.deepStrictEqual(
  frictionFrag.children.map((n) => [n.tagName, n.className, n.textContent]),
  [
    ["#text", "", "Conflict in "],
    ["code", "md-inline-code", "`file.js`"],
    ["#text", "", " for "],
    ["code", "note-token note-token-ticket", "TKT-0364"],
    ["#text", "", " at "],
    ["code", "note-token note-token-sha", "1a2b3c4"],
  ]
);

console.log("OK");
"""
    result = run_node_js(script, timeout=30)
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    assert "OK" in result.stdout
