"""Tests for TKT-0013: Run-history & telemetry table typography, hierarchy, and DOM tokens."""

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


class _AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])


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
    """Locate a local Node.js runtime (including Playwright's bundled driver)."""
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


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _extract_js_function(js: str, fn_name: str) -> str:
    marker = f"function {fn_name}("
    start = js.index(marker)
    brace_start = js.index("{", start)
    depth = 0
    for idx in range(brace_start, len(js)):
        ch = js[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js[start : idx + 1]
    raise AssertionError(f"Unbalanced braces in JS function {fn_name}")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _blend_rgba_over_hex(
    rgba: tuple[int, int, int, float], bg_hex: str
) -> tuple[float, float, float]:
    r, g, b, alpha = rgba
    br, bg, bb = _hex_to_rgb(bg_hex)
    return (
        alpha * r + (1.0 - alpha) * br,
        alpha * g + (1.0 - alpha) * bg,
        alpha * b + (1.0 - alpha) * bb,
    )


def _relative_luminance_rgb(rgb: tuple[float, float, float]) -> float:
    channels = []
    for raw in rgb:
        srgb = raw / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio_rgb(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    l1 = _relative_luminance_rgb(fg)
    l2 = _relative_luminance_rgb(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_static_v10_parity_cache_hygiene_and_security_invariants(tmp_path: Path) -> None:
    """AC-6: index.html references content-hash ?v=<sha256[:8]>, no-cache headers & byte parity."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    parser = _AssetParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert versioned == f"{plain}?v={hashlib.sha256(r_plain.content).hexdigest()[:8]}"
        assert r_plain.headers.get("cache-control") == "no-cache"
        assert r_ver.content == r_plain.content

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    assert css.count("{") == css.count("}") and css.count("{") > 0
    assert re.search(r"https?://", css) is None
    assert re.search(r"https?://", js) is None

    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "document.writeln",
        "DOMParser",
        "createContextualFragment",
        "new Function",
        "srcdoc",
    ):
        assert sink not in js, f"Forbidden sink {sink!r} found in app.js"
    assert re.search(r"\beval\s*\(", js) is None


def test_styles_css_table_typography_hierarchy_inline_tokens_and_wcag_aa(
    tmp_path: Path,
) -> None:
    """AC-1, AC-2, AC-5: Elevated NOTES, quiet TIMESTAMP/PROJECT, inline tokens & WCAG AA."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    # AC-1: NOTES summary text is Tier-1 primary at 0.88rem and line-height 1.55 with 78ch cap.
    cell_notes_block = _extract_css_rule_block(css, ".cell-notes")
    assert "color: var(--text-primary);" in cell_notes_block

    note_text_block = _extract_css_rule_block(css, ".note-text")
    assert "color: var(--text-primary);" in note_text_block
    assert "font-size: 0.88rem;" in note_text_block
    assert "line-height: 1.55;" in note_text_block
    assert "max-width: 78ch;" in note_text_block
    assert "overflow-wrap: anywhere;" in note_text_block
    assert "word-break: break-word;" in note_text_block

    note_struct_block = _extract_css_rule_block(css, ".note-structured")
    assert "color: var(--text-primary);" in note_struct_block
    assert "font-size: 0.88rem;" in note_struct_block
    assert "line-height: 1.55;" in note_struct_block

    note_lead_block = _extract_css_rule_block(css, ".note-structured-lead")
    assert "color: var(--text-primary);" in note_lead_block
    assert "line-height: 1.55;" in note_lead_block
    assert "max-width: 78ch;" in note_lead_block

    note_li_block = _extract_css_rule_block(css, ".note-structured-list li")
    assert "color: var(--text-primary);" in note_li_block
    assert "line-height: 1.55;" in note_li_block

    # Comfortable vertical row padding >= 10px on desktop and mobile.
    td_block = _extract_css_rule_block(css, ".data-table td")
    td_pad_match = re.search(r"padding:\s*(\d+)px\s+(\d+)px;", td_block)
    assert td_pad_match is not None and int(td_pad_match.group(1)) >= 10

    th_block = _extract_css_rule_block(css, ".data-table th")
    assert "color: var(--text-muted);" in th_block
    assert "font-size: 0.72rem;" in th_block

    # AC-2: Quiet TIMESTAMP and PROJECT metadata columns (never --text-primary),
    # with table-cell selectors that out-specify `.data-table td` (0, 1, 1) -> (0, 2, 1).
    ts_block = _extract_css_rule_block(css, ".cell-ts")
    assert "color: var(--text-muted);" in ts_block
    assert "font-variant-numeric: tabular-nums;" in ts_block
    assert "white-space: nowrap;" in ts_block
    ts_size_match = re.search(r"font-size:\s*([0-9.]+)rem;", ts_block)
    assert ts_size_match is not None and float(ts_size_match.group(1)) <= 0.78
    td_ts_block = _extract_css_rule_block(css, ".data-table td.cell-ts")
    assert "color: var(--text-muted);" in td_ts_block

    proj_block = _extract_css_rule_block(css, ".cell-project")
    assert "color: var(--text-secondary);" in proj_block
    assert "--text-primary" not in proj_block
    assert "white-space: nowrap;" in proj_block
    proj_size_match = re.search(r"font-size:\s*([0-9.]+)rem;", proj_block)
    assert proj_size_match is not None and float(proj_size_match.group(1)) <= 0.80
    td_proj_block = _extract_css_rule_block(css, ".data-table td.cell-project")
    assert "color: var(--text-secondary);" in td_proj_block
    assert "--text-primary" not in td_proj_block

    # Fallback note text stays muted cleanly.
    fallback_block = _extract_css_rule_block(
        css, ".note-text.is-fallback,\n.agent-latest-notes.note-text.is-fallback"
    )
    assert "color: var(--text-muted);" in fallback_block

    # AC-3: .note-token is strictly display: inline (never inline-block / inline-flex).
    token_block = _extract_css_rule_block(css, ".note-token")
    assert "display: inline;" in token_block
    assert "inline-block" not in token_block
    assert "inline-flex" not in token_block
    assert "font-family: var(--font-mono);" in token_block
    assert "padding: 1px 5px;" in token_block
    assert "border-radius: 4px;" in token_block

    for variant in (
        ".note-token-ticket",
        ".note-token-sha",
        ".note-token-tests",
        ".note-token-tests-partial",
    ):
        assert variant in css

    # AC-5 / DES-8: Mobile breakpoint preserves min-width: 220px on .cell-notes, >= 10px row
    # padding, and >= 34px touch targets on .badge-link clickable ROLE pills.
    mobile_css = css[css.index("@media (max-width: 640px)") :]
    assert "min-width: 220px;" in mobile_css
    assert "padding: 10px 10px;" in mobile_css
    assert ".badge-link" in mobile_css
    assert re.search(r"\.badge-link[^{]*\{[^}]*min-height:\s*34px;", mobile_css) is not None
    mobile_badge_link = _extract_css_rule_block(mobile_css, ".badge-link")
    assert "display: inline-flex;" in mobile_badge_link
    assert "align-items: center;" in mobile_badge_link
    assert "justify-content: center;" in mobile_badge_link

    # AC-2 WCAG AA contrast (>= 4.5:1) across --bg-input, --bg-hover, and --bg-card.
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    surfaces = [
        ("row default (--bg-input)", palette["--bg-input"]),
        ("row hover (--bg-hover)", palette["--bg-hover"]),
        ("latest card (--bg-card)", palette["--bg-card"]),
    ]

    plain_tiers = [
        ("NOTES (--text-primary)", palette["--text-primary"]),
        ("PROJECT (--text-secondary)", palette["--text-secondary"]),
        ("TIMESTAMP/fallback (--text-muted)", palette["--text-muted"]),
    ]
    for tier_label, fg_hex in plain_tiers:
        fg_rgb = tuple(float(c) for c in _hex_to_rgb(fg_hex))
        for surf_label, bg_hex in surfaces:
            bg_rgb = tuple(float(c) for c in _hex_to_rgb(bg_hex))
            ratio = _contrast_ratio_rgb(fg_rgb, bg_rgb)
            assert ratio >= 4.5, f"{tier_label} on {surf_label}: {ratio:.2f}:1 < 4.5:1"

    token_variants = [
        ("ticket token", palette["--info-text"], (56, 189, 248, 0.10)),
        ("sha token", palette["--neutral-text"], (148, 163, 184, 0.12)),
        ("tests pass token", palette["--ok-text"], (34, 197, 94, 0.10)),
        ("tests partial token", palette["--warn-text"], (234, 179, 8, 0.12)),
    ]
    for tok_label, fg_hex, bg_rgba in token_variants:
        fg_rgb = tuple(float(c) for c in _hex_to_rgb(fg_hex))
        for surf_label, bg_hex in surfaces:
            blended_bg = _blend_rgba_over_hex(bg_rgba, bg_hex)
            ratio = _contrast_ratio_rgb(fg_rgb, blended_bg)
            assert ratio >= 4.5, f"{tok_label} on {surf_label}: {ratio:.2f}:1 < 4.5:1"


def test_run_note_tokenizer_runtime_classification_traps_xss_and_redos(tmp_path: Path) -> None:
    """AC-3: Verify DOM tokenization, partial ratio safety, false-positive guards, XSS & ReDoS."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Structural check on DOM-only primitives.
    for fn_name in ("classifyRunNoteToken", "appendRunNoteTokens", "renderRunNoteTokens"):
        fn_src = _extract_js_function(js, fn_name)
        assert "fetch(" not in fn_src
    render_src = _extract_js_function(js, "renderRunNoteTokens")
    assert "document.createDocumentFragment()" in render_src
    append_src = _extract_js_function(js, "appendRunNoteTokens")
    assert "document.createTextNode(" in append_src
    assert 'el("code", tokenClass, tokenText)' in append_src

    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected local Node.js runtime for V8 tokenizer verification"

    token_slice = js[
        js.index("const RUN_NOTE_TOKEN_RE") : js.index("function appendTechnicalTokenChips")
    ]
    eval_script = r"""
const vm = require("vm");
function mk(tag, cls, txt) {
  return {
    tagName: tag, className: cls || "", textContent: txt || "", children: [],
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
const ctx = {
  RegExp, String, Array,
  document: {
    createDocumentFragment: () => mk("#frag"),
    createTextNode: (t) => mk("#text", "", t),
  },
  el: (tag, cls, txt) => mk(tag, cls, txt),
};
vm.createContext(ctx);
vm.runInContext(process.env.TOKEN_SLICE, ctx);

function inspectNote(input) {
  const frag = ctx.renderRunNoteTokens(input);
  const tokens = [];
  const tags = new Set();
  let nestedCode = false;
  function walk(node, inCode) {
    tags.add(node.tagName);
    const isToken = node.tagName === "code" || node.tagName === "button";
    if (isToken && inCode) nestedCode = true;
    if (isToken) tokens.push({ cls: node.className, text: node.textContent });
    if (node.children.length === 0) return node.textContent;
    return node.children.map((c) => walk(c, inCode || isToken)).join("");
  }
  const rebuilt = walk(frag, false);
  return {
    rebuilt,
    exactMatch: rebuilt === input,
    tokens,
    tags: Array.from(tags).sort(),
    nestedCode,
  };
}

const cases = {
  shortPass: inspectNote(
    "TKT-0011 Dev C1 (6ee9fe2): collapsed Screenshots, ?v=9; ruff & 164/164 pytest pass."
  ),
  shipMain: inspectNote(
    "TKT-0011 shipped to main (b7eaced): Cycle 1 QA+GÖDEL & UI PASS, ruff & 169/169 pytest pass."
  ),
  partialRatio: inspectNote(
    "TKT-0008 QA FAIL (Cycle 1): ruff ok, 52/54 pytest; also 137/139 passed and 0/5 tests."
  ),
  countForms: inspectNote(
    "Verified 151 tests, 154 tests pass, 23 pytest tests, 68 pytest tests pass, " +
    "51 tests, 47/47 tests pass, 140/140 pass."
  ),
  edgeRatios: inspectNote(
    "Edge ratios: 54/52 pytest, 0/0 tests, 0 tests, 9007199254740992/9007199254740993 tests."
  ),
  failingPhrases: inspectNote(
    "FAIL: 3 tests failed, 2 pytest tests failed, 5/5 tests failed, " +
    "2 tests failing, 1 test failed, 4 tests fail, 3 tests FAILED, 2 tests skipped."
  ),
  boundaries: inspectNote(
    "(b7eaced): [TKT-0013], TKT-0008, TKT-0013, b7eaced->12acdbc, " +
    "`TKT-0013`, 169/169 pytest., 52/54 pytest;"
  ),
  xss: inspectNote(
    "TKT-0013 <script>alert(1)</script> (b7eaced) 169/169 pytest <img src=x onerror=alert(1)>"
  ),
  traps: inspectNote(
    "checked defaced cabbage 1234567 abcdef01 1a2b3c #1a2b3c4 feat/1a2b3c4-slug " +
    "foo_1a2b3c4 foo-1a2b3c4 feat/TKT-0029-slug worktree/TKT-0091 foo-TKT-0092-bar " +
    "1440x900 5.95:1 1/3 0 errors 0 defects " +
    "TKT- MYTKT-0013 ?v=4 test assertions Cycle 1 PASS UI-8 PASS"
  ),
};

const redosInputs = [
  "TKT-".repeat(1500),
  "123/456 ".repeat(1000),
  "a1b2c3d".repeat(1000),
  "11111111111111111111/22222222222222222222 tests ".repeat(200),
];
const redosTimesMs = redosInputs.map((s) => {
  const cpuStart = process.cpuUsage();
  const frag = ctx.renderRunNoteTokens(s);
  const cpuDelta = process.cpuUsage(cpuStart);
  const elapsed = (cpuDelta.user + cpuDelta.system) / 1000;
  return { len: s.length, children: frag.children.length, elapsed };
});

console.log(JSON.stringify({ cases, redosTimesMs }));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"TOKEN_SLICE": token_slice},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    cases = out["cases"]

    for name, res in cases.items():
        assert res["exactMatch"] is True, f"textContent mismatch in {name}"
        assert res["nestedCode"] is False, f"Nested <code> detected in {name}"
        assert set(res["tags"]) <= {"#frag", "#text", "code", "button"}, (
            f"Unexpected tags in {name}"
        )

    assert cases["shortPass"]["tokens"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0011"},
        {"cls": "note-token note-token-sha", "text": "6ee9fe2"},
        {"cls": "note-token note-token-tests", "text": "164/164 pytest pass"},
    ]
    assert cases["shipMain"]["tokens"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0011"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest pass"},
    ]
    assert cases["partialRatio"]["tokens"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0008"},
        {"cls": "note-token note-token-tests-partial", "text": "52/54 pytest"},
        {"cls": "note-token note-token-tests-partial", "text": "137/139 passed"},
        {"cls": "note-token note-token-tests-partial", "text": "0/5 tests"},
    ]
    assert cases["countForms"]["tokens"] == [
        {"cls": "note-token note-token-tests", "text": "151 tests"},
        {"cls": "note-token note-token-tests", "text": "154 tests pass"},
        {"cls": "note-token note-token-tests", "text": "23 pytest tests"},
        {"cls": "note-token note-token-tests", "text": "68 pytest tests pass"},
        {"cls": "note-token note-token-tests", "text": "51 tests"},
        {"cls": "note-token note-token-tests", "text": "47/47 tests pass"},
        {"cls": "note-token note-token-tests", "text": "140/140 pass"},
    ]
    # All anomalous/zero/overflow ratios MUST get partial (amber), NEVER full-pass green.
    for tok in cases["edgeRatios"]["tokens"]:
        assert tok["cls"] == "note-token note-token-tests-partial", f"Unexpected class: {tok}"
    assert len(cases["edgeRatios"]["tokens"]) == 4

    # DEF-3: Failing / non-passing test-count phrases MUST get partial (amber), NEVER green.
    assert cases["failingPhrases"]["tokens"] == [
        {"cls": "note-token note-token-tests-partial", "text": "3 tests failed"},
        {"cls": "note-token note-token-tests-partial", "text": "2 pytest tests failed"},
        {"cls": "note-token note-token-tests-partial", "text": "5/5 tests failed"},
        {"cls": "note-token note-token-tests-partial", "text": "2 tests failing"},
        {"cls": "note-token note-token-tests-partial", "text": "1 test failed"},
        {"cls": "note-token note-token-tests-partial", "text": "4 tests fail"},
        {"cls": "note-token note-token-tests-partial", "text": "3 tests FAILED"},
        {"cls": "note-token note-token-tests-partial", "text": "2 tests skipped"},
    ]

    assert cases["boundaries"]["tokens"] == [
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0008"},
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-sha", "text": "12acdbc"},
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest"},
        {"cls": "note-token note-token-tests-partial", "text": "52/54 pytest"},
    ]
    assert cases["xss"]["tokens"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest"},
    ]
    assert cases["traps"]["tokens"] == [], f"False positives: {cases['traps']['tokens']}"

    for item in out["redosTimesMs"]:
        assert item["elapsed"] < 250.0, (
            f"Tokenizer slow on len={item['len']}: {item['elapsed']}ms CPU"
        )


def test_create_clampable_note_short_clamped_expanded_fallback_and_persistence(
    tmp_path: Path,
) -> None:
    """AC-3, AC-4: Short, clamped, expanded & fallback notes plus refresh persistence & tables."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Confirm interactive table features remain wired in renderTelemetry & renderAgentView.
    tel_fn = _extract_js_function(js, "renderTelemetry")
    assert "DEFAULT_OVERVIEW_TELEMETRY_LIMIT" in tel_fn
    assert "createClampableNote(" in tel_fn
    assert "badge-link" in tel_fn

    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert "DEFAULT_AGENT_RUNS_LIMIT" in agent_fn
    assert "run-row-latest" in agent_fn
    assert agent_fn.count("createClampableNote(") >= 2

    node_bin = _find_node_binary()
    assert node_bin is not None, "Expected local Node.js runtime for clampable note verification"

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_helpers_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_helpers_slice}\n{note_slice}"

    eval_script = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  const listeners = Object.create(null);
  const attrs = Object.create(null);
  return {
    tagName: tag,
    id: "",
    type: "",
    textContent: txt,
    children: [],
    attrs,
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
      toggle: (x, force) => {
        if (force === undefined) {
          if (classes.has(x)) { classes.delete(x); return false; }
          classes.add(x); return true;
        }
        if (force) classes.add(x); else classes.delete(x);
        return Boolean(force);
      },
    },
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    click() { (listeners.click || []).forEach((fn) => fn()); },
    appendChild(child) {
      if (child.tagName === "#frag") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}
function collectAll(node, predicate, out = []) {
  if (predicate(node)) out.push(node);
  for (const c of node.children) collectAll(c, predicate, out);
  return out;
}
function textOf(node) {
  if (node.children.length === 0) return node.textContent;
  return node.children.map(textOf).join("");
}

const state = { expandedNotes: new Set() };
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 140,
  MAX_EXPANDED_NOTES: 200,
  clampDomSeq: 0,
  state,
  setNoteExpanded(key, expanded) {
    if (expanded) state.expandedNotes.add(key);
    else state.expandedNotes.delete(key);
  },
  shortHash: () => "abc123",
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
vm.runInContext(process.env.COMBINED_JS, ctx);

// 1. Empty fallback note
const fallbackWrap = ctx.createClampableNote({ text: "   ", fallback: "—", key: "k-empty" });
const fallbackP = fallbackWrap.children[0];

// 2. Short note (<= 140 chars)
const shortText = "TKT-0013 Dev C1 (b7eaced): elevated notes, 169/169 pytest pass.";
const shortWrap = ctx.createClampableNote({ text: shortText, key: "k-short" });
const shortCodes = collectAll(
  shortWrap,
  (n) => n.tagName === "code" || (n.tagName === "button" && n.classList.contains("note-token"))
).map((n) => ({
  cls: n.className, text: n.textContent,
}));
const shortButtons = collectAll(shortWrap, (n) => n.classList.contains("btn-text-toggle"));

// 3. Long note (> 140 chars) collapsed -> expanded -> refresh persisted -> collapsed
const longText =
  "QA Cycle 1 review of TKT-0008 (dfa4995 vs main 12acdbc): FAIL " +
  "(52/54 pytest; verified uv run ruff check clean; #1a2b3c4 stayed plain; " +
  "reproduced clamp symmetry & stale detail mutation in src/nostromo_hq/static/app.js).";
const longWrap = ctx.createClampableNote({ text: longText, key: "k-long" });
const collapsedP = collectAll(longWrap, (n) => n.tagName === "p")[0];
const collapsedCodes = collectAll(
  collapsedP,
  (n) => n.tagName === "code" || (n.tagName === "button" && n.classList.contains("note-token"))
).map((n) => ({
  cls: n.className, text: n.textContent,
}));
const toggleBtn = collectAll(longWrap, (n) => n.classList.contains("btn-text-toggle"))[0];
const structuredDiv = collectAll(longWrap, (n) => n.classList.contains("note-structured"))[0];
const initialState = {
  collapsedClasses: collapsedP.className,
  structuredHidden: structuredDiv.classList.contains("hidden"),
  btnText: toggleBtn.textContent,
  ariaExpanded: toggleBtn.getAttribute("aria-expanded"),
  collapsedTextExact: textOf(collapsedP) === longText,
};

toggleBtn.click();
const expandedCodes = collectAll(
  structuredDiv,
  (n) => n.tagName === "code" || (n.tagName === "button" && n.classList.contains("note-token"))
).map((n) => ({
  cls: n.className, text: n.textContent,
}));
const expandedState = {
  collapsedHidden: collapsedP.classList.contains("hidden"),
  structuredHidden: structuredDiv.classList.contains("hidden"),
  btnText: toggleBtn.textContent,
  ariaExpanded: toggleBtn.getAttribute("aria-expanded"),
  persistedKey: state.expandedNotes.has("k-long"),
};

// Simulate auto-refresh re-render with persisted state
const rerenderWrap = ctx.createClampableNote({ text: longText, key: "k-long" });
const rerenderStructured = collectAll(
  rerenderWrap, (n) => n.classList.contains("note-structured")
)[0];
const rerenderBtn = collectAll(rerenderWrap, (n) => n.classList.contains("btn-text-toggle"))[0];
const refreshState = {
  structuredHidden: rerenderStructured.classList.contains("hidden"),
  btnText: rerenderBtn.textContent,
  ariaExpanded: rerenderBtn.getAttribute("aria-expanded"),
};

// Collapse back
rerenderBtn.click();
const collapsedAgainState = {
  structuredHidden: rerenderStructured.classList.contains("hidden"),
  btnText: rerenderBtn.textContent,
  ariaExpanded: rerenderBtn.getAttribute("aria-expanded"),
  persistedKey: state.expandedNotes.has("k-long"),
};

console.log(JSON.stringify({
  fallback: {
    cls: fallbackP.className,
    text: fallbackP.textContent,
    codeCount: collectAll(fallbackWrap, (n) => n.tagName === "code").length,
    btnCount: collectAll(fallbackWrap, (n) => n.tagName === "button").length,
  },
  short: {
    exactText: textOf(shortWrap) === shortText,
    codes: shortCodes,
    btnCount: shortButtons.length,
  },
  initialState,
  collapsedCodes,
  expandedState,
  expandedCodes,
  refreshState,
  collapsedAgainState,
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"COMBINED_JS": combined},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)

    # Fallback check
    assert out["fallback"] == {
        "cls": "note-text is-fallback",
        "text": "—",
        "codeCount": 0,
        "btnCount": 0,
    }

    # Short note check
    assert out["short"]["exactText"] is True
    assert out["short"]["btnCount"] == 0
    assert out["short"]["codes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0013"},
        {"cls": "note-token note-token-sha", "text": "b7eaced"},
        {"cls": "note-token note-token-tests", "text": "169/169 pytest pass"},
    ]

    # Long note collapsed preview check
    assert out["initialState"] == {
        "collapsedClasses": "note-text is-clamped-2",
        "structuredHidden": True,
        "btnText": "Show more",
        "ariaExpanded": "false",
        "collapsedTextExact": True,
    }
    assert out["collapsedCodes"] == [
        {"cls": "note-token note-token-ticket note-token-link", "text": "TKT-0008"},
        {"cls": "note-token note-token-sha", "text": "dfa4995"},
        {"cls": "note-token note-token-sha", "text": "12acdbc"},
        {"cls": "note-token note-token-tests-partial", "text": "52/54 pytest"},
    ]

    # Expanded structured note check (tokens + tech chips, #1a2b3c4 excluded)
    assert out["expandedState"] == {
        "collapsedHidden": True,
        "structuredHidden": False,
        "btnText": "Show less",
        "ariaExpanded": "true",
        "persistedKey": True,
    }
    assert {
        "cls": "note-token note-token-ticket note-token-link",
        "text": "TKT-0008",
    } in out["expandedCodes"]
    assert {"cls": "note-token note-token-sha", "text": "dfa4995"} in out["expandedCodes"]
    assert {"cls": "note-token note-token-sha", "text": "12acdbc"} in out["expandedCodes"]
    assert {
        "cls": "note-token note-token-tests-partial",
        "text": "52/54 pytest",
    } in out["expandedCodes"]
    assert {"cls": "md-inline-code", "text": "uv run ruff check"} in out["expandedCodes"]
    assert {
        "cls": "md-inline-code",
        "text": "src/nostromo_hq/static/app.js",
    } in out["expandedCodes"]
    assert all(c["text"] != "1a2b3c4" for c in out["expandedCodes"])

    # Refresh persistence & collapse back
    assert out["refreshState"] == {
        "structuredHidden": False,
        "btnText": "Show less",
        "ariaExpanded": "true",
    }
    assert out["collapsedAgainState"] == {
        "structuredHidden": True,
        "btnText": "Show more",
        "ariaExpanded": "false",
        "persistedKey": False,
    }
