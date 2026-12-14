"""Tests for TKT-0023: Full-width 14px table notes & two-zone structured chip layout."""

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


class _StaticAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []
        self.external_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map:
            self.native_titles.append((tag, attr_map.get("title") or ""))
        for val in attr_map.values():
            if val and re.match(r"^\s*(?:https?:)?//", val):
                self.external_urls.append(val)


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
    raise AssertionError("Node.js runtime not found for V8 runtime verification")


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


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _extract_media_block(css: str, media_header: str) -> str:
    cleaned = _strip_css_comments(css)
    idx = cleaned.index(media_header)
    brace = cleaned.index("{", idx)
    depth = 0
    for pos in range(brace, len(cleaned)):
        if cleaned[pos] == "{":
            depth += 1
        elif cleaned[pos] == "}":
            depth -= 1
            if depth == 0:
                return cleaned[brace + 1 : pos]
    raise AssertionError(f"Unclosed media block {media_header}")


def _iter_top_level_css_rules(css: str) -> list[tuple[int, str, str]]:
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

    target_tag, target_classes = element_chain[-1]
    if not _matches_compound(parts[-1], target_tag, target_classes):
        return False

    part_idx = len(parts) - 2
    chain_idx = len(element_chain) - 2
    while part_idx >= 0 and chain_idx >= 0:
        if _matches_compound(
            parts[part_idx], element_chain[chain_idx][0], element_chain[chain_idx][1]
        ):
            part_idx -= 1
        chain_idx -= 1
    return part_idx < 0


def _resolve_winning_property(
    rules: list[tuple[int, str, str]],
    element_chain: list[tuple[str, set[str]]],
    prop_name: str,
) -> tuple[str | None, str | None, tuple[int, int, int] | None]:
    prop_re = re.compile(rf"(?<![a-z-]){re.escape(prop_name)}\s*:\s*([^;]+);")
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


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    cleaned = hex_color.lstrip("#")
    return float(int(cleaned[0:2], 16)), float(int(cleaned[2:4], 16)), float(int(cleaned[4:6], 16))


def _blend_rgba_over_rgb(
    rgba: tuple[int, int, int, float], bg_rgb: tuple[float, float, float]
) -> tuple[float, float, float]:
    r, g, b, alpha = rgba
    br, bg, bb = bg_rgb
    return (
        alpha * r + (1.0 - alpha) * br,
        alpha * g + (1.0 - alpha) * bg,
        alpha * b + (1.0 - alpha) * bb,
    )


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    channels = []
    for raw in rgb:
        srgb = raw / 255.0
        channels.append(srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_static_v18_cache_hygiene_security_and_zero_native_titles(tmp_path: Path) -> None:
    """AC-4 & DES-8: hash parity, no-cache headers, zero unsafe sinks, zero native titles."""
    client = _make_client(tmp_path)
    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.headers.get("cache-control") == "no-cache"
    html = root_resp.text

    parser = _StaticAuditParser()
    parser.feed(html)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_titles == []
    assert parser.external_urls == []

    for versioned, plain in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_ver = client.get(versioned)
        r_plain = client.get(plain)
        assert r_ver.status_code == 200
        assert r_plain.status_code == 200
        assert r_ver.headers.get("cache-control") == "no-cache"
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
        assert sink not in js, f"Forbidden DOM/script sink {sink!r} in app.js"
    assert re.search(r"\beval\s*\(", js) is None
    assert re.search(r'\.setAttribute\(\s*["\']title["\']', js) is None


def test_css_full_width_14px_table_notes_cascade_prose_boundary_and_wcag_aa(
    tmp_path: Path,
) -> None:
    """AC-1, AC-4 & DES-1..DES-8: Cascade resolution, 78ch prose boundary, mobile stack & WCAG."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    desktop_rules = _iter_top_level_css_rules(css)
    mobile_css = _extract_media_block(css, "@media (max-width: 640px)")
    mobile_only_rules = _iter_top_level_css_rules(mobile_css)
    mobile_rules = desktop_rules + [
        (len(desktop_rules) + order, sel, body) for order, sel, body in mobile_only_rules
    ]

    # Table column rebalancing shrinks non-notes metadata columns cleanly (excluding .table-empty).
    assert re.search(
        r"\.data-table th:not\(:last-child\)\s*\{[^}]*width:\s*1%;[^}]*white-space:\s*nowrap;",
        css,
        re.S,
    )
    assert re.search(
        r"\.data-table td:not\(\.cell-notes\):not\(\.table-empty\)\s*\{[^}]*width:\s*1%;",
        css,
        re.S,
    )

    table_prefix: list[tuple[str, set[str]]] = [
        ("table", {"data-table"}),
        ("tbody", set()),
        ("tr", set()),
    ]
    notes_cell_chain = [*table_prefix, ("td", {"cell-notes"})]
    activity_row_chain = [
        *notes_cell_chain,
        ("div", {"clampable-block"}),
        ("div", {"note-activity-row"}),
    ]
    prose_chain = [
        *activity_row_chain,
        ("div", {"note-activity-main"}),
        ("p", {"note-text", "note-activity-prose"}),
    ]
    fallback_chain = [
        *notes_cell_chain,
        ("div", {"clampable-block"}),
        ("p", {"note-text", "is-fallback"}),
    ]
    structured_chain = [
        *notes_cell_chain,
        ("div", {"clampable-block"}),
        ("div", {"note-structured"}),
    ]
    structured_lead_chain = [*structured_chain, ("p", {"note-structured-lead"})]
    structured_list_chain = [*structured_chain, ("ul", {"note-structured-list"})]
    meta_rail_chain = [*activity_row_chain, ("div", {"note-activity-meta"})]
    meta_only_rail_chain = [
        *notes_cell_chain,
        ("div", {"clampable-block"}),
        ("div", {"note-activity-row", "is-meta-only"}),
        ("div", {"note-activity-meta"}),
    ]

    # AC-1 & DES-1/DES-2: Table NOTES cell and summary prose resolve to full width & 1rem (14px).
    assert _resolve_winning_property(desktop_rules, notes_cell_chain, "width")[0] == "100%"
    assert _resolve_winning_property(desktop_rules, notes_cell_chain, "max-width")[0] == "none"

    assert _resolve_winning_property(desktop_rules, prose_chain, "max-width")[0] == "none"
    assert _resolve_winning_property(desktop_rules, prose_chain, "width")[0] == "100%"
    assert _resolve_winning_property(desktop_rules, prose_chain, "font-size")[0] == "1rem"
    assert _resolve_winning_property(desktop_rules, prose_chain, "line-height")[0] == "1.55"
    assert _resolve_winning_property(desktop_rules, prose_chain, "letter-spacing")[0] == "0.01em"
    assert (
        _resolve_winning_property(desktop_rules, prose_chain, "color")[0] == "var(--text-primary)"
    )
    assert _resolve_winning_property(desktop_rules, prose_chain, "overflow-wrap")[0] == "anywhere"
    assert _resolve_winning_property(desktop_rules, prose_chain, "word-break")[0] == "break-word"

    # Fallback dash stays muted even inside .data-table td.cell-notes.
    assert (
        _resolve_winning_property(desktop_rules, fallback_chain, "color")[0] == "var(--text-muted)"
    )

    # Expanded .note-structured inside table notes also gets full width & 1rem.
    assert _resolve_winning_property(desktop_rules, structured_chain, "max-width")[0] == "none"
    assert _resolve_winning_property(desktop_rules, structured_chain, "font-size")[0] == "1rem"
    assert _resolve_winning_property(desktop_rules, structured_chain, "line-height")[0] == "1.55"
    assert _resolve_winning_property(desktop_rules, structured_lead_chain, "max-width")[0] == "none"
    assert _resolve_winning_property(desktop_rules, structured_list_chain, "max-width")[0] == "none"

    # DES-3: Two-zone flex row & right-aligned chip rail on desktop; left-aligned when meta-only.
    assert _resolve_winning_property(desktop_rules, activity_row_chain, "display")[0] == "flex"
    assert (
        _resolve_winning_property(desktop_rules, meta_rail_chain, "justify-content")[0]
        == "flex-end"
    )
    assert _resolve_winning_property(desktop_rules, meta_rail_chain, "margin-left")[0] == "auto"
    assert _resolve_winning_property(desktop_rules, meta_rail_chain, "max-width")[0] == "34%"
    assert (
        _resolve_winning_property(desktop_rules, meta_only_rail_chain, "justify-content")[0]
        == "flex-start"
    )
    assert _resolve_winning_property(desktop_rules, meta_only_rail_chain, "margin-left")[0] == "0"

    # DES-6: Long multi-paragraph prose documents & .agent-latest-box retain 78ch cap.
    for prose_doc_chain in (
        [("div", {"md-prose"}), ("p", set())],
        [("div", {"md-prose"}), ("ul", set()), ("li", set())],
        [("div", {"md-prose"}), ("blockquote", {"md-blockquote"})],
        [
            ("div", {"agent-latest-box"}),
            ("div", {"clampable-block"}),
            ("p", {"agent-latest-notes", "note-text"}),
        ],
    ):
        assert _resolve_winning_property(desktop_rules, prose_doc_chain, "max-width")[0] == "78ch"

    # Quiet metadata columns stay visually quieter than NOTES.
    ts_chain = [*table_prefix, ("td", {"cell-ts", "mono"})]
    proj_chain = [*table_prefix, ("td", {"cell-project", "mono"})]
    assert _resolve_winning_property(desktop_rules, ts_chain, "color")[0] == "var(--text-muted)"
    assert (
        _resolve_winning_property(desktop_rules, proj_chain, "color")[0] == "var(--text-secondary)"
    )

    # DES-7: Mobile (<= 640px) stacks cleanly, min-width 240px, touch target >= 34px.
    assert _resolve_winning_property(mobile_rules, notes_cell_chain, "min-width")[0] == "240px"
    assert (
        _resolve_winning_property(mobile_rules, activity_row_chain, "flex-direction")[0] == "column"
    )
    assert _resolve_winning_property(mobile_rules, meta_rail_chain, "margin-left")[0] == "0"
    assert (
        _resolve_winning_property(mobile_rules, meta_rail_chain, "justify-content")[0]
        == "flex-start"
    )
    assert _resolve_winning_property(mobile_rules, meta_rail_chain, "max-width")[0] == "100%"
    mob_toggle_chain = [
        *notes_cell_chain,
        ("div", {"clampable-block"}),
        ("button", {"btn-text-toggle"}),
    ]
    assert _resolve_winning_property(mobile_rules, mob_toggle_chain, "min-height")[0] == "34px"

    # DES-8: WCAG AA contrast (>= 4.5:1) across all 4 table surface states.
    palette = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    bg_input = _hex_to_rgb(palette["--bg-input"])
    surfaces = [
        ("--bg-input", bg_input),
        ("--bg-hover", _hex_to_rgb(palette["--bg-hover"])),
        ("--bg-card", _hex_to_rgb(palette["--bg-card"])),
        (".run-row-latest", _blend_rgba_over_rgb((92, 184, 255, 0.07), bg_input)),
    ]
    for label, fg_token in (
        ("summary", "--text-primary"),
        ("project", "--text-secondary"),
        ("timestamp", "--text-muted"),
        ("toggle", "--accent"),
    ):
        fg_rgb = _hex_to_rgb(palette[fg_token])
        for surf_name, surf_rgb in surfaces:
            ratio = _contrast_ratio(fg_rgb, surf_rgb)
            assert ratio >= 4.5, f"{label} on {surf_name}: {ratio:.2f}:1 < 4.5:1"

    for label, fg_token, chip_rgba in (
        ("ticket", "--info-text", (56, 189, 248, 0.10)),
        ("sha", "--neutral-text", (148, 163, 184, 0.12)),
        ("tests", "--ok-text", (34, 197, 94, 0.10)),
        ("tests-partial", "--warn-text", (234, 179, 8, 0.12)),
    ):
        fg_rgb = _hex_to_rgb(palette[fg_token])
        for surf_name, surf_rgb in surfaces:
            blended = _blend_rgba_over_rgb(chip_rgba, surf_rgb)
            ratio = _contrast_ratio(fg_rgb, blended)
            assert ratio >= 4.5, f"{label} chip on {surf_name}: {ratio:.2f}:1 < 4.5:1"


def test_parse_activity_note_parts_spec_examples_debris_traps_xss_unicode_and_redos(
    tmp_path: Path,
) -> None:
    """AC-2 & AC-5: Runtime parser verification for SPEC examples, guards, XSS, Unicode & ReDoS."""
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

    eval_script = r"""
const vm = require("vm");
function mkNode(tag, cls = "", txt = "") {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag,
    textContent: txt,
    children: [],
    get className() { return Array.from(classes).join(" "); },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      contains: (x) => classes.has(x),
    },
    appendChild(child) {
      if (child.tagName === "#frag") this.children.push(...child.children);
      else this.children.push(child);
      return child;
    },
  };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 140,
  clampDomSeq: 0,
  state: { expandedNotes: new Set() },
  setNoteExpanded: () => {},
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

const cases = {
  ex1: ctx.parseActivityNoteParts(
    "[TKT-0014] [cce59e8] : full-width agent reports ; 185/185 pytest + ruff pass."
  ),
  ex2: ctx.parseActivityNoteParts(
    "TKT-0028 C1 (d9732f4): PATCH proxy, ?v=17; 309 tests pass."
  ),
  ex3: ctx.parseActivityNoteParts(
    "TKT-0031 C2 PASS (afc82e7+63b95b2): 66/66 pytest, ruff clean; 4 probes pass."
  ),
  ex4: ctx.parseActivityNoteParts(
    "TKT-0008 QA FAIL (Cycle 1): ruff ok, 52/54 pytest; 4 probes found desync."
  ),
  tokenOnly: ctx.parseActivityNoteParts("TKT-0023 cce59e8 185/185 pytest"),
  metaOnly: ctx.parseActivityNoteParts("cce59e8 185/185 pytest"),
  emptyWs: ctx.parseActivityNoteParts("   \t\n  "),
  debrisBracket: ctx.parseActivityNoteParts("[TKT-0014] [cce59e8] : ; 52/54 pytest + "),
  arrowZero: ctx.parseActivityNoteParts("TKT-0023 (afc82e7+63b95b2) -> 0/0 tests"),
  baseSha: ctx.parseActivityNoteParts("Planned TKT-0028 (base f929bfc): PATCH status proxy."),
  vsMain: ctx.parseActivityNoteParts(
    "QA review of TKT-0008 (dfa4995 vs main 12acdbc): FAIL (52/54 pytest; verified ruff)."
  ),
  branchSlug: ctx.parseActivityNoteParts(
    "Planned TKT-0001 (feat/TKT-0001-add-ticket-status-summary-bar-and-copy-b) " +
    "from main b5ee385: inspected."
  ),
  branchOnly: ctx.parseActivityNoteParts(
    "Worked on task/TKT-0023-use-full-row-width and MYTKT-0023 and tkt-0023."
  ),
  traps: ctx.parseActivityNoteParts(
    "Checked #1a2b3c4 feat/1a2b3c4-slug foo_1a2b3c4 defaced 1234567 1440x900 " +
    "5.95:1 1/3 MYTKT-0023 tkt-0023."
  ),
  dedupAndSecondTkt: ctx.parseActivityNoteParts(
    "TKT-0023 cce59e8 cce59e8 follow-up to TKT-0013 (185/185 pytest, 185/185 pytest)."
  ),
  partialFails: ctx.parseActivityNoteParts(
    "TKT-0099 FAIL: 52/54 pytest, 0/0 tests, 54/52 pytest, 3 tests failed, " +
    "5/5 tests failed, 63/65 pass."
  ),
  xssAndProto: ctx.parseActivityNoteParts(
    "TKT-0023 <script>alert(1)</script> <svg onload=alert(1)> __proto__ " +
    "constructor (cce59e8) 10/10 tests"
  ),
  unicodeEmoji: ctx.parseActivityNoteParts(
    "TKT-0023 (cce59e8): GÖDEL checks verified 🚀"
  ),
};

// Verify DOM construction for XSS & meta-only row
const xssBuilt = ctx.buildActivityNoteRow(
  "TKT-0023 <script>alert(1)</script> <svg onload=alert(1)> (cce59e8) 10/10 tests"
);
const metaOnlyBuilt = ctx.buildActivityNoteRow("cce59e8 185/185 pytest");
const tokenOnlyBuilt = ctx.buildActivityNoteRow("TKT-0023 cce59e8 185/185 pytest");

function collectTags(node, set = new Set()) {
  set.add(node.tagName);
  for (const c of node.children) collectTags(c, set);
  return Array.from(set).sort();
}

const tortures = [
  "(".repeat(5000) + "a1b2c3d" + ")".repeat(5000),
  "[TKT-0014] ".repeat(1000),
  "a1b2c3d + ".repeat(1000),
  "123/456 ".repeat(1500),
  "(((".repeat(1000) + "base " + ")))".repeat(1000),
  "a1b2c3d" + " + ".repeat(5000) + "b2c3d4e",
];
const redosTimesMs = tortures.map((s) => {
  const cpuStart = process.cpuUsage();
  ctx.parseActivityNoteParts(s);
  const cpuDelta = process.cpuUsage(cpuStart);
  return { len: s.length, elapsed: (cpuDelta.user + cpuDelta.system) / 1000 };
});

console.log(JSON.stringify({
  cases,
  xssTags: collectTags(xssBuilt.rowEl),
  metaOnlyRowClass: metaOnlyBuilt.rowEl.className,
  metaOnlyHasProse: Boolean(metaOnlyBuilt.proseEl),
  tokenOnlySummarySpans: tokenOnlyBuilt.proseEl.children.filter(
    (c) => c.className === "note-summary-text"
  ).length,
  redosTimesMs,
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
    c = out["cases"]

    assert c["ex1"] == {
        "leadTicket": "TKT-0014",
        "summary": "full-width agent reports; ruff pass.",
        "shas": ["cce59e8"],
        "tests": [{"text": "185/185 pytest", "cls": "note-token note-token-tests"}],
    }
    assert c["ex2"] == {
        "leadTicket": "TKT-0028",
        "summary": "C1: PATCH proxy, ?v=17.",
        "shas": ["d9732f4"],
        "tests": [{"text": "309 tests pass", "cls": "note-token note-token-tests"}],
    }
    assert c["ex3"] == {
        "leadTicket": "TKT-0031",
        "summary": "C2 PASS: ruff clean; 4 probes pass.",
        "shas": ["afc82e7", "63b95b2"],
        "tests": [{"text": "66/66 pytest", "cls": "note-token note-token-tests"}],
    }
    assert c["ex4"] == {
        "leadTicket": "TKT-0008",
        "summary": "QA FAIL (Cycle 1): ruff ok; 4 probes found desync.",
        "shas": [],
        "tests": [{"text": "52/54 pytest", "cls": "note-token note-token-tests-partial"}],
    }
    assert c["tokenOnly"] == {
        "leadTicket": "TKT-0023",
        "summary": "",
        "shas": ["cce59e8"],
        "tests": [{"text": "185/185 pytest", "cls": "note-token note-token-tests"}],
    }
    assert c["metaOnly"] == {
        "leadTicket": None,
        "summary": "",
        "shas": ["cce59e8"],
        "tests": [{"text": "185/185 pytest", "cls": "note-token note-token-tests"}],
    }
    assert c["emptyWs"] == {"leadTicket": None, "summary": "", "shas": [], "tests": []}
    assert c["debrisBracket"]["summary"] == ""
    assert c["debrisBracket"]["tests"] == [
        {"text": "52/54 pytest", "cls": "note-token note-token-tests-partial"}
    ]
    assert c["arrowZero"] == {
        "leadTicket": "TKT-0023",
        "summary": "",
        "shas": ["afc82e7", "63b95b2"],
        "tests": [{"text": "0/0 tests", "cls": "note-token note-token-tests-partial"}],
    }
    assert c["baseSha"] == {
        "leadTicket": "TKT-0028",
        "summary": "Planned: PATCH status proxy.",
        "shas": ["f929bfc"],
        "tests": [],
    }
    assert c["vsMain"] == {
        "leadTicket": "TKT-0008",
        "summary": "QA review: FAIL (verified ruff).",
        "shas": ["dfa4995", "12acdbc"],
        "tests": [{"text": "52/54 pytest", "cls": "note-token note-token-tests-partial"}],
    }
    # Branch slug intact (not ripped), standalone TKT-0001 extracted cleanly.
    assert c["branchSlug"]["leadTicket"] == "TKT-0001"
    assert "(feat/TKT-0001-add-ticket-status-summary-bar-and-copy-b)" in c["branchSlug"]["summary"]
    assert c["branchSlug"]["shas"] == ["b5ee385"]

    assert c["branchOnly"]["leadTicket"] is None
    assert "task/TKT-0023-use-full-row-width" in c["branchOnly"]["summary"]

    # False-positive guards remain 100% intact.
    assert c["traps"]["leadTicket"] is None
    assert c["traps"]["shas"] == []
    assert c["traps"]["tests"] == []

    # Deduplication & secondary ticket preservation.
    assert c["dedupAndSecondTkt"]["leadTicket"] == "TKT-0023"
    assert "TKT-0013" in c["dedupAndSecondTkt"]["summary"]
    assert c["dedupAndSecondTkt"]["shas"] == ["cce59e8"]
    assert c["dedupAndSecondTkt"]["tests"] == [
        {"text": "185/185 pytest", "cls": "note-token note-token-tests"}
    ]

    # Every partial/zero/overflow/failing test token gets amber partial class.
    assert len(c["partialFails"]["tests"]) == 6
    for tok in c["partialFails"]["tests"]:
        assert tok["cls"] == "note-token note-token-tests-partial", f"Non-amber partial: {tok}"

    # XSS stays strictly inert text nodes (no script/svg elements created) & Unicode preserved.
    assert "<script>alert(1)</script>" in c["xssAndProto"]["summary"]
    assert "__proto__" in c["xssAndProto"]["summary"]
    assert set(out["xssTags"]) <= {"div", "p", "code", "span", "button"}
    assert c["unicodeEmoji"]["summary"] == "GÖDEL checks verified 🚀"

    # Layout classes for meta-only and token-only rows.
    assert "is-meta-only" in out["metaOnlyRowClass"]
    assert out["metaOnlyHasProse"] is False
    assert out["tokenOnlySummarySpans"] == 0

    # ReDoS timing budget (< 250ms process CPU time for 10k+ char torture inputs).
    for item in out["redosTimesMs"]:
        assert item["elapsed"] < 250.0, f"Parser slow on len={item['len']}: {item['elapsed']}ms CPU"


def test_activity_row_clamp_expand_collapse_refresh_persistence_and_table_wiring(
    tmp_path: Path,
) -> None:
    """AC-3 & DES-5: Wiring in Overview/Run History, 2-line clamp, expand/collapse & persistence."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()

    # Verify renderTelemetry and renderAgentView Run History enable activityRow: true,
    # while .agent-latest-box leaves activityRow disabled.
    tel_fn = _extract_js_function(js, "renderTelemetry")
    assert "activityRow: true" in tel_fn
    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert agent_fn.count("activityRow: true") == 1

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    clamp_slice = js[
        js.index("function normalizeClampText") : js.index("function formatHumanEnumLabel")
    ]
    note_slice = js[js.index("const NOTE_TECH_TOKEN_RE") : js.index("function shouldClampMarkdown")]
    combined = f"{md_idx_slice}\n{clamp_slice}\n{note_slice}"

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
function findAll(node, pred, out = []) {
  if (pred(node)) out.push(node);
  for (const c of node.children) findAll(c, pred, out);
  return out;
}

const state = { expandedNotes: new Set() };
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  NOTE_CLAMP_2_LINES: 2,
  NOTE_CLAMP_2_CHARS: 140,
  clampDomSeq: 0,
  state,
  setNoteExpanded(key, expanded) {
    if (expanded) state.expandedNotes.add(key);
    else state.expandedNotes.delete(key);
  },
  shortHash: () => "h12345",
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

// 1. Concise note with chips -> zero Show more button, SHA left of test chip
const conciseWrap = ctx.createClampableNote({
  text: "TKT-0031 C2 PASS (afc82e7+63b95b2): 66/66 pytest, ruff clean; 4 probes pass.",
  key: "ov:concise",
  activityRow: true,
});
const conciseMetaChips = findAll(
  findAll(conciseWrap, (n) => n.classList.contains("note-activity-meta"))[0],
  (n) => n.tagName === "code"
).map((n) => ({ cls: n.className, text: n.textContent }));

// 2. Concise note with zero SHA/test chips -> .note-activity-meta omitted completely
const noMetaWrap = ctx.createClampableNote({
  text: "TKT-0023 DESIGN.md: full-width 14px two-zone activity rows, AA>=5.95:1.",
  key: "ov:nometa",
  activityRow: true,
});

// 3. Long legacy note (> 140 chars) -> clamped <p>, expand, persist on refresh, FIFO collapse
const longNote =
  "QA Cycle 1 review of TKT-0008 (dfa4995 vs main 12acdbc): FAIL " +
  "(52/54 pytest; verified uv run ruff check clean; #1a2b3c4 stayed plain; " +
  "reproduced clamp symmetry & stale detail mutation in src/nostromo_hq/static/app.js).";
const longWrap = ctx.createClampableNote({
  text: longNote,
  key: "ov:long",
  noteIdPrefix: "ov-note",
  activityRow: true,
});
const region = findAll(longWrap, (n) => n.classList.contains("note-content-region"))[0];
const rowEl = findAll(longWrap, (n) => n.classList.contains("note-activity-row"))[0];
const proseEl = findAll(longWrap, (n) => n.classList.contains("note-activity-prose"))[0];
const structEl = findAll(longWrap, (n) => n.classList.contains("note-structured"))[0];
const btn = findAll(longWrap, (n) => n.classList.contains("btn-text-toggle"))[0];

const beforeExpand = {
  proseTag: proseEl.tagName,
  proseClamped: proseEl.classList.contains("is-clamped-2"),
  rowHidden: rowEl.classList.contains("hidden"),
  structHidden: structEl.classList.contains("hidden"),
  btnText: btn.textContent,
  ariaExpanded: btn.getAttribute("aria-expanded"),
  ariaControlsMatchesRegion:
    btn.getAttribute("aria-controls") === region.id && region.id.length > 0,
};

btn.click();
const afterExpand = {
  proseClamped: proseEl.classList.contains("is-clamped-2"),
  rowHidden: rowEl.classList.contains("hidden"),
  structHidden: structEl.classList.contains("hidden"),
  btnText: btn.textContent,
  ariaExpanded: btn.getAttribute("aria-expanded"),
  persisted: state.expandedNotes.has("ov:long"),
  structChildCount: structEl.children.length,
};

// Re-render after auto-refresh while expanded
const refreshWrap = ctx.createClampableNote({
  text: longNote,
  key: "ov:long",
  noteIdPrefix: "ov-note",
  activityRow: true,
});
const refreshRow = findAll(refreshWrap, (n) => n.classList.contains("note-activity-row"))[0];
const refreshProse = findAll(refreshWrap, (n) => n.classList.contains("note-activity-prose"))[0];
const refreshStruct = findAll(refreshWrap, (n) => n.classList.contains("note-structured"))[0];
const refreshBtn = findAll(refreshWrap, (n) => n.classList.contains("btn-text-toggle"))[0];
const afterRefresh = {
  rowHidden: refreshRow.classList.contains("hidden"),
  structHidden: refreshStruct.classList.contains("hidden"),
  btnText: refreshBtn.textContent,
  ariaExpanded: refreshBtn.getAttribute("aria-expanded"),
};

// Simulate FIFO eviction from state.expandedNotes before clicking Show less
state.expandedNotes.delete("ov:long");
refreshBtn.click();
const afterFifoCollapse = {
  proseClamped: refreshProse.classList.contains("is-clamped-2"),
  rowHidden: refreshRow.classList.contains("hidden"),
  structHidden: refreshStruct.classList.contains("hidden"),
  btnText: refreshBtn.textContent,
  ariaExpanded: refreshBtn.getAttribute("aria-expanded"),
};

// 4. Degenerate >140-char meta-only note does not throw on toggle
const metaManyShas = Array.from(
  { length: 22 },
  (_, i) => `a1b2c${String(i).padStart(2, "0")}`
).join(" ");
const metaLongWrap = ctx.createClampableNote({
  text: metaManyShas,
  key: "ov:meta-long",
  activityRow: true,
});
const metaLongBtn = findAll(metaLongWrap, (n) => n.classList.contains("btn-text-toggle"))[0];
metaLongBtn.click();
const metaLongExpanded = metaLongBtn.getAttribute("aria-expanded");
metaLongBtn.click();
const metaLongCollapsed = metaLongBtn.getAttribute("aria-expanded");

console.log(JSON.stringify({
  conciseBtns: findAll(conciseWrap, (n) => n.classList.contains("btn-text-toggle")).length,
  conciseMetaChips,
  noMetaCount: findAll(noMetaWrap, (n) => n.classList.contains("note-activity-meta")).length,
  beforeExpand,
  afterExpand,
  afterRefresh,
  afterFifoCollapse,
  metaLongExpanded,
  metaLongCollapsed,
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

    assert out["conciseBtns"] == 0
    assert out["conciseMetaChips"] == [
        {"cls": "note-token note-token-sha", "text": "afc82e7"},
        {"cls": "note-token note-token-sha", "text": "63b95b2"},
        {"cls": "note-token note-token-tests", "text": "66/66 pytest"},
    ]
    assert out["noMetaCount"] == 0

    assert out["beforeExpand"] == {
        "proseTag": "p",
        "proseClamped": True,
        "rowHidden": False,
        "structHidden": True,
        "btnText": "Show more",
        "ariaExpanded": "false",
        "ariaControlsMatchesRegion": True,
    }
    assert out["afterExpand"]["proseClamped"] is False
    assert out["afterExpand"]["rowHidden"] is True
    assert out["afterExpand"]["structHidden"] is False
    assert out["afterExpand"]["btnText"] == "Show less"
    assert out["afterExpand"]["ariaExpanded"] == "true"
    assert out["afterExpand"]["persisted"] is True
    assert out["afterExpand"]["structChildCount"] >= 1

    assert out["afterRefresh"] == {
        "rowHidden": True,
        "structHidden": False,
        "btnText": "Show less",
        "ariaExpanded": "true",
    }
    assert out["afterFifoCollapse"] == {
        "proseClamped": True,
        "rowHidden": False,
        "structHidden": True,
        "btnText": "Show more",
        "ariaExpanded": "false",
    }
    assert out["metaLongExpanded"] == "true"
    assert out["metaLongCollapsed"] == "false"


def test_deterministic_real_world_corpus_replay_zero_debris_and_safe_ratios(
    tmp_path: Path,
) -> None:
    """AC-2 & AC-5: Deterministic replay of real-world corpus note shapes yields zero debris."""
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

    corpus_notes = [
        (
            "Planned delta-only SPEC.md for TKT-0020 (fixed-height workloads, "
            "60s ring buffer, ?v=14) on 86750ed."
        ),
        (
            "TKT-0019 d955623: added UI-Designer tab, DESIGN.md viewer, "
            "pre-cycle stage mapping & ?v=14; 247/247 pytest + ruff pass."
        ),
        "TKT-0019 C1 PASS: 252/252 pytest + ruff clean; 5 GÖDEL probes passed; 0 defects.",
        (
            "TKT-0019 shipped to main (9085869): Cycle 1 PASS "
            "(QA+GÖDEL + UI-Grader), 252/252 pytest + ruff clean."
        ),
        (
            "UI Grade C1 PASS (TKT-0026, e4f027d): DES-1..9 ok on 1440/390, "
            "0px overflow, AA>=8.51:1, ?v=15."
        ),
        (
            "TKT-0026 C1 FAIL: 264/265 pytest (ruff clean), 5/6 GODEL probes pass; "
            "DEF-1 corrupts __init__.py."
        ),
        (
            "Planned TKT-0028 delta-only SPEC.md (base f929bfc): PATCH status proxy, "
            "quiet Reopen Ticket CTA, ?v=17."
        ),
        (
            "TKT-0028 C1 (d9732f4): PATCH /api/tickets/{id}/status proxy + "
            "quiet Reopen Ticket CTA, ?v=17; 309 tests pass."
        ),
        (
            "TKT-0031 C1 FAIL (a1e7e82): 63/65 pass; 5 GODEL probes found 2 flaws: "
            "tooltip drift & mobile error DOM."
        ),
        "TKT-0031 C2 PASS (afc82e7+63b95b2): 66/66 pytest, ruff clean; 4 C2 GODEL probes pass.",
        (
            "Planned TKT-0031 in .agent-board/SPEC.md "
            "(de-dup filters, ghost refresh, dark tooltips, ?v=4)."
        ),
        (
            "Cycle 1 for TKT-0001 on feat/TKT-0001-add-ticket-status-summary-bar "
            "(75a5114): TicketDatabase.get_stats() + 37 tests."
        ),
        (
            "QA Cycle 1 review of TKT-0001 on feat/TKT-0001-add-ticket-status-summary-bar "
            "(75a5114 -> 52c4974 vs main b5ee385): PASS (22/22 pytest)."
        ),
        (
            "TKT-0028 DESIGN.md: quiet Reopen Ticket in .boss-crew-controls "
            "(+0px height), alert-ok confirm, DES-1..8."
        ),
        (
            "Planned TKT-0023 delta-only SPEC.md (base bb83459): full-width 14px "
            "table notes, clean chip alignment, ?v=18."
        ),
    ]

    eval_script = r"""
const vm = require("vm");
const ctx = {
  Map, Set, RegExp, Math, String, Array, Boolean, Object,
  document: { createDocumentFragment: () => ({}), createTextNode: (t) => ({ t }) },
  el: (tag, cls, txt) => ({
    tag, cls, txt, children: [], appendChild(c) { this.children.push(c); },
  }),
  clearNode: () => {},
  renderMarkdownToFragment: () => ({}),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED_JS, ctx);
const notes = JSON.parse(process.env.CORPUS_JSON);
const results = notes.map((n) => ({ input: n, parsed: ctx.parseActivityNoteParts(n) }));
console.log(JSON.stringify(results));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"COMBINED_JS": combined, "CORPUS_JSON": json.dumps(corpus_notes)},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    results = json.loads(proc.stdout)

    debris_re = re.compile(
        r"(?<![A-Za-z0-9_])\(\s*\)|\[\s*\]|\(\s*[+,;/&\-–—/]+\s*\)"
        r"|(?:^|\n)\s*[:;,+&—–]\s|[:;,+&—–]\s*$"
        r"|:\s*,|;\s*;|,\s*,"
        r"|\(\s*base\s*\)|\(\s*vs\s*\)|\(\s*->\s*\)"
        r"|(?<=[a-z])\?v=|(?<=[a-z])\.agent-board|(?<=[a-z])\.boss-crew-controls"
    )
    for row in results:
        parsed = row["parsed"]
        summary = parsed["summary"]
        assert summary, f"Summary unexpectedly empty for {row['input']!r}"
        assert debris_re.search(summary) is None, (
            f"Orphan punctuation debris in {summary!r} (from {row['input']!r})"
        )
        # Verify partial ratios are NEVER green.
        for tok in parsed["tests"]:
            if tok["text"] in {"264/265 pytest", "63/65 pass"}:
                assert tok["cls"] == "note-token note-token-tests-partial"

    # Specific preservation checks for tricky prose constructs.
    by_input = {r["input"]: r["parsed"] for r in results}
    assert ".agent-board/SPEC.md" in by_input[corpus_notes[10]]["summary"]
    assert ", ?v=4)" in by_input[corpus_notes[10]]["summary"]
    assert "TicketDatabase.get_stats()" in by_input[corpus_notes[11]]["summary"]
    assert "feat/TKT-0001-add-ticket-status-summary-bar" in by_input[corpus_notes[11]]["summary"]
    assert "(+0px height)" in by_input[corpus_notes[13]]["summary"]
    assert ".boss-crew-controls" in by_input[corpus_notes[13]]["summary"]


def test_node_parser_strips_filler_prefix_in_mixed_wrappers_without_harming_plain_prose(
    tmp_path: Path,
) -> None:
    """Filler words like commit/base before extracted SHAs inside mixed wrappers are stripped."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    combined = js[
        js.index("const RUN_NOTE_TOKEN_RE =") : js.index("function buildActivityNoteRow(")
    ]
    cases = [
        "TKT-0023 (commit d9732f4, ruff clean): ready for QA.",
        "TKT-0023 (base f929bfc, Cycle 1): full-width notes.",
        "TKT-0023 (base main, ruff clean): untouched non-token wrapper.",
    ]
    eval_script = r"""
const vm = require("vm");
const ctx = { Map, Set, RegExp, Math, String, Array, Boolean, Object };
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED_JS, ctx);
const inputs = JSON.parse(process.env.CASES_JSON);
console.log(JSON.stringify(inputs.map((s) => ctx.parseActivityNoteParts(s))));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"COMBINED_JS": combined, "CASES_JSON": json.dumps(cases)},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    parsed = json.loads(proc.stdout)
    assert parsed[0] == {
        "leadTicket": "TKT-0023",
        "summary": "(ruff clean): ready for QA.",
        "shas": ["d9732f4"],
        "tests": [],
    }
    assert parsed[1] == {
        "leadTicket": "TKT-0023",
        "summary": "(Cycle 1): full-width notes.",
        "shas": ["f929bfc"],
        "tests": [],
    }
    assert parsed[2] == {
        "leadTicket": "TKT-0023",
        "summary": "(base main, ruff clean): untouched non-token wrapper.",
        "shas": [],
        "tests": [],
    }
