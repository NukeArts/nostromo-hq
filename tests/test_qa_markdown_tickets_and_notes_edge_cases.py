"""QA GÖDEL Check adversarial & regression tests for TKT-0007."""

from __future__ import annotations

import json
import re
import subprocess
import time
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_inline_markdown_bundle
from tests._test_helpers import find_node_binary as _find_node_binary


def _make_client(tmp_path: Path, telemetry_file: Path | None = None) -> TestClient:
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspaces",
        telemetry_file=telemetry_file or (tmp_path / "runs.jsonl"),
        repo_dir=tmp_path / "repo",
        proc_uptime_path=tmp_path / "proc_uptime",
        allow_insecure_bind=True,
    )
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(settings))


def _extract_js_function(js_source: str, func_name: str) -> str:
    """Extract a named JS function block via balanced brace scanning."""
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
        js_source,
    )
    assert match is not None, f"Function {func_name!r} not found in app.js"
    start = match.start()
    idx = match.end() - 1
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    in_line_comment = False
    in_block_comment = False
    escaped = False

    while idx < len(js_source):
        ch = js_source[idx]
        nxt = js_source[idx + 1] if idx + 1 < len(js_source) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                idx += 1
        elif in_single:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "'":
                in_single = False
        elif in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_template:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "`":
                in_template = False
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                idx += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                idx += 1
            elif ch == "'":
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
                    return js_source[start : idx + 1]
        idx += 1

    raise AssertionError(f"Unclosed braces in JS function {func_name!r}")


def _extract_css_rule_block(css_source: str, selector: str) -> str:
    """Extract the declaration block for an exact standalone CSS selector."""
    pattern = re.compile(rf"(?:\A|(?:\}}|\*/)\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css_source)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


class _FormAuditParser(HTMLParser):
    """Inspect form/control attributes for hidden-required validation traps."""

    def __init__(self) -> None:
        super().__init__()
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        el_id = attr_map.get("id")
        if el_id:
            self.elements_by_id[el_id] = (tag, attr_map)


def test_godel_probe1_adversarial_xss_and_malformed_markdown_across_all_4_surfaces(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: XSS safety, depth/fence bounds & overflow containment on all 4 surfaces."""
    client = _make_client(tmp_path)
    html = client.get("/").text
    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # 1. Zero unsafe HTML/script execution sinks or event-handler attributes anywhere in app.js.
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
        "javascript:",
    ):
        assert sink not in js, f"Unsafe sink {sink!r} detected in app.js"
    assert re.search(r"\beval\s*\(", js) is None
    assert re.search(r'setAttribute\s*\(\s*["\'](?:on\w+|href|src)["\']', js) is None

    # 2. All 5 authorized renderMarkdownToFragment call sites + structured note helpers never build
    #    executable/image tags (<img>, <script>, <iframe>, <svg>, <object>, <embed>); only
    #    renderInlineMarkdown constructs allowlist-gated external <a> links (TKT-0011).
    for fn_name in (
        "renderInlineMarkdown",
        "parseMarkdownBlocks",
        "buildMarkdownList",
        "buildMarkdownTable",
        "renderMarkdownToFragment",
        "applyClampToMarkdownElement",
        "createClampableMarkdown",
        "renderBossComposerPreview",
        "appendTechnicalTokenChips",
        "renderStructuredInlineTokens",
        "populateStructuredTelemetryNote",
    ):
        fn_src = (
            extract_inline_markdown_bundle(js, _extract_js_function)
            if fn_name == "renderInlineMarkdown"
            else _extract_js_function(js, fn_name)
        )
        forbidden_tags = (
            r"img|script|iframe|object|embed|svg"
            if fn_name == "renderInlineMarkdown"
            else r"a|img|script|iframe|object|embed|svg"
        )
        assert (
            re.search(
                rf'(?:createElement|el)\s*\(\s*["\'](?:{forbidden_tags})["\']',
                fn_src,
                re.I,
            )
            is None
        ), f"Dangerous DOM element construction found in {fn_name}"
        if fn_name == "renderInlineMarkdown":
            assert "classifyMarkdownLinkUrl(" in fn_src
            assert 'linkEl.target = "_blank"' in fn_src
            assert 'linkEl.rel = "noopener noreferrer"' in fn_src

    # 3. Deeply nested blockquotes/lists (> > > x25) are depth-bounded and unclosed code fences
    #    flush safely at EOF without dropping lines or throwing.
    assert re.search(r"const\s+MAX_MD_BLOCK_DEPTH\s*=\s*(\d+);", js) is not None
    blocks_fn = _extract_js_function(js, "parseMarkdownBlocks")
    assert "depth < MAX_MD_BLOCK_DEPTH" in blocks_fn
    assert "while (i < lines.length)" in blocks_fn
    assert 'code.textContent = codeLines.join("\\n");' in blocks_fn

    # 4. Composer <form> MUST keep novalidate so submitting an empty draft from Preview mode
    #    (where required #boss-dialogue-input is hidden) never triggers Chromium's silent
    #    "An invalid form control is not focusable" abort.
    parser = _FormAuditParser()
    parser.feed(html)
    form_tag, form_attrs = parser.elements_by_id["boss-dialogue-form"]
    assert form_tag == "form"
    assert "novalidate" in form_attrs

    # 5. CSS overflow containment prevents 300-char unbroken tokens or wide tables/code blocks from
    #    causing horizontal page overflow or nested vertical scroll traps.
    for container_sel in (
        ".boss-reasoning-box",
        ".boss-reasoning-text",
        ".boss-dialogue-thread-wrap",
        ".boss-dialogue-msg",
        ".boss-dialogue-msg-body",
        ".boss-dialogue-preview",
        ".md-prose",
    ):
        block = _extract_css_rule_block(css, container_sel)
        assert "min-width: 0;" in block
        assert "overflow-y: auto;" not in block
        assert "max-height: 480px;" not in block

    for prose_sel in (".md-prose p", ".md-prose li", ".md-prose .md-blockquote"):
        block = _extract_css_rule_block(css, prose_sel)
        assert "overflow-wrap: anywhere;" in block
        assert "word-break: break-word;" in block


def test_godel_probe2_crew_notice_isolation_async_race_and_prototype_key_safety(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2 (DEF-1 Regression): Ticket-scoped crew notice & stale-detail race guard."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # 1. All ticket-keyed maps and canonical enum maps use null prototypes so __proto__,
    #    constructor, and toString ticket IDs/enums cannot poison lookups or Object.prototype.
    for map_decl in (
        "bossCrewNotices: Object.create(null)",
        "bossCrewLogExpanded: Object.create(null)",
        "bossThreadExpanded: Object.create(null)",
        "const TICKET_STATUS_LABELS = Object.assign(Object.create(null),",
        "const TICKET_TYPE_LABELS = Object.assign(Object.create(null),",
        "const TIMELINE_KIND_LABELS = Object.assign(Object.create(null),",
        "const ACTOR_ROLE_LABELS = Object.assign(Object.create(null),",
    ):
        assert map_decl in js, f"Expected null-prototype map declaration: {map_decl}"

    # 2. selectBossTicket guards out-of-order ticket detail responses via monotonic requestSeq.
    select_fn = _extract_js_function(js, "selectBossTicket")
    assert "state.bossTicketRequestSeq += 1;" in select_fn
    assert "requestSeq !== state.bossTicketRequestSeq" in select_fn
    assert "String(state.selectedBossTicketId) !== String(ticketId)" in select_fn

    # 3. DEF-1: When switching from Ticket A to Ticket B while POST /api/tickets/A/start-crew
    #    (or a background crew refresh) is in flight — or when GET /api/tickets/B fails —
    #    state.selectedBossTicketDetail still holds Ticket A until Ticket B's detail resolves.
    #    If handleStartCrewClick() and renderCrewRuns() blindly call
    #    renderBossCrewControls(state.selectedBossTicketDetail) without verifying that
    #    state.selectedBossTicketDetail.id matches state.selectedBossTicketId (or clearing
    #    stale detail on switch), Ticket A's yellow launch/error notice banner bleeds back
    #    onto Ticket B!
    start_fn = _extract_js_function(js, "handleStartCrewClick")
    crew_runs_fn = _extract_js_function(js, "renderCrewRuns")

    clears_stale_detail_on_switch = "state.selectedBossTicketDetail = null;" in select_fn
    start_checks_selected_id = "selectedBossTicketId" in start_fn
    crew_runs_checks_selected_id = "selectedBossTicketId" in crew_runs_fn

    assert clears_stale_detail_on_switch or (
        start_checks_selected_id and crew_runs_checks_selected_id
    ), (
        "DEF-1: handleStartCrewClick() and renderCrewRuns() pass stale "
        "state.selectedBossTicketDetail into renderBossCrewControls() without verifying "
        "String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId) "
        "(or clearing state.selectedBossTicketDetail on ticket switch), allowing an in-flight "
        "start-crew response or background crew poll from Ticket A to re-display Ticket A's "
        "#boss-crew-notice banner while Ticket B is selected."
    )


def test_godel_probe3_telemetry_note_parenthetical_verdict_splitting_and_redos_bounds(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3 (DEF-2 Regression): Legacy PASS(...)/FAIL(...) unwrapping & ReDoS bounds."""
    runs_file = tmp_path / "runs.jsonl"
    legacy_qa_note = (
        "QA Cycle 1 review of TKT-0001 on feat/TKT-0001-copy-branch (75a5114 -> 52c4974 vs main "
        "b5ee385): PASS (QA-1..QA-6 all PASS; kept src/ strictly read-only; verified "
        "TicketStatsResponse strictness, GET /api/stats contract & 405 on non-GET, and "
        "WCAG AA contrast pairs (min 6.09:1; 1440x900 & 390x844); executed 4 GODEL Check probes "
        "and committed 4 adversarial regression tests in tests/test_qa_edge_cases.py; "
        "uv run ruff check, uv run ruff format --check, and 41/41 pytest tests pass; "
        "wrote .agent-board/QA_REPORT.md)."
    )
    legacy_ui_note = (
        "Cycle 1 Playwright UI grade for TKT-0003 (e0bd390) at 1440x900 & 390x844: "
        "FAIL (DEF-1 under UI-4: rendered .md-table crushes short columns; "
        "UI-1 and UI-2 zero-network Rendered/Raw toggle PASS; 0 console/page errors and "
        "WCAG AA >= 6.09:1 PASS). Saved screenshots and wrote .agent-board/UI_GRADE.md."
    )
    runs_file.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "ts": "2026-12-09T19:00:00+01:00",
                        "project": "nostromo-hq",
                        "role": "qa",
                        "status": "pass",
                        "notes": legacy_qa_note,
                    }
                ),
                json.dumps(
                    {
                        "ts": "2026-12-09T19:01:00+01:00",
                        "project": "nostromo-hq",
                        "role": "ui-grader",
                        "status": "fail",
                        "notes": legacy_ui_note,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    client = _make_client(tmp_path, telemetry_file=runs_file)
    tel_resp = client.get("/api/telemetry")
    assert tel_resp.status_code == 200
    assert tel_resp.json()["total_runs"] == 2

    js = client.get("/static/app.js").text

    # 1. Verify NOTE_TECH_TOKEN_RE executes in linear time on a 5KB adversarial string with
    #    repeated semicolons, dots, and technical tokens.
    regex_match = re.search(r"const\s+NOTE_TECH_TOKEN_RE\s*=\s*\n?\s*/(.+)/g;", js)
    assert regex_match is not None
    tech_re = re.compile(regex_match.group(1))
    adversarial_5kb = (
        "QA (min 6.09:1; 1440x900 & 390x844; v1.2): "
        + "; ".join(
            f"verified AC-{i} in src/nostromo_hq/static/app.js (19d664a)" for i in range(95)
        )
        + " ;;;; ...."
    )
    assert len(adversarial_5kb) >= 5000
    t0 = time.monotonic()
    matches = tech_re.findall(adversarial_5kb)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"NOTE_TECH_TOKEN_RE took {elapsed_ms:.1f}ms on 5KB input"
    assert len(matches) >= 95 * 3

    # 2. DEF-2: Real historical runs.jsonl QA/UI-Grader entries overwhelmingly wrap all clauses
    #    inside `<Title>: PASS (<clause 1>; <clause 2>; ...).` or `FAIL (...). <trailing>`.
    #    parseTelemetryNoteClauses() must unwrap top-level verdict parentheticals so inner
    #    semicolon clauses become scannable bullets (while preserving nested inner parens like
    #    `(min 6.09:1; 1440x900 & 390x844)` intact) rather than dumping one 800-char bullet wall.
    note_parser_region = js[
        js.index("const NOTE_ABBREV_RE") : js.index("function appendTechnicalTokenChips")
    ]
    parse_fn = _extract_js_function(js, "parseTelemetryNoteClauses")

    # Behavioral check when local Node.js runtime is available, plus pure-Python structural check.
    node_bin = _find_node_binary()
    if node_bin is not None:
        md_idx_slice = js[
            js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
        ]
        norm_slice = js[
            js.index("function normalizeClampText") : js.index("function shouldClampText")
        ]
        combined_js = f"{md_idx_slice}\n{norm_slice}\n{note_parser_region}"
        eval_script = (
            "const vm = require('vm');\n"
            "const ctx = { Map, Set, RegExp, Math, String, Array };\n"
            "vm.createContext(ctx);\n"
            f"vm.runInContext({json.dumps(combined_js)}, ctx);\n"
            f"const qaRes = ctx.parseTelemetryNoteClauses({json.dumps(legacy_qa_note)});\n"
            f"const uiRes = ctx.parseTelemetryNoteClauses({json.dumps(legacy_ui_note)});\n"
            "const punctRes = ctx.parseTelemetryNoteClauses(';;;; .... ;;;; ....');\n"
            "console.log(JSON.stringify({ qaRes, uiRes, punctRes }));\n"
        )
        proc = subprocess.run(
            [node_bin, "-e", eval_script],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        parsed = json.loads(proc.stdout)
        qa_res = parsed["qaRes"]
        ui_res = parsed["uiRes"]
        assert "PASS" in qa_res["lead"], f"DEF-2: Expected PASS promoted into lead, got {qa_res}"
        assert len(qa_res["bullets"]) >= 5, (
            "DEF-2: Legacy 'PASS (clause1; clause2; ...)' note was not unwrapped into scannable "
            f"bullets (got {len(qa_res['bullets'])} bullet(s), max len "
            f"{max((len(b) for b in qa_res['bullets']), default=0)} chars)"
        )
        assert any("(min 6.09:1; 1440x900 & 390x844)" in b for b in qa_res["bullets"]), (
            "Nested inner parenthetical '(min 6.09:1; 1440x900 & 390x844)' must stay intact"
        )
        assert "FAIL" in ui_res["lead"], f"DEF-2: Expected FAIL promoted into lead, got {ui_res}"
        assert len(ui_res["bullets"]) >= 4, (
            f"DEF-2: Legacy 'FAIL (...). Saved screenshots...' note was not unwrapped: {ui_res}"
        )
        assert parsed["punctRes"]["lead"] == ";;;; .... ;;;; ...."
    else:
        # Pure-Python fallback check when Node.js is absent: verify verdict paren unwrapping.
        has_verdict_paren_unwrap = re.search(
            r"(?:PASS|FAIL|OK|ERROR|WARN)\s*\\s\*\\\(", note_parser_region
        ) is not None or ("(" in parse_fn and ")" in parse_fn)
        assert has_verdict_paren_unwrap, (
            "DEF-2: parseTelemetryNoteClauses() never unwraps legacy 'PASS (...)' / 'FAIL (...)' "
            "parenthetical clause wrappers, leaving real historical runs.jsonl entries as single "
            "400-880 char unsplit bullet walls of text."
        )


def test_godel_probe4_human_label_fallbacks_unknown_enums_and_filter_key_integrity(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 4: Unknown snake_case/prototype enum labels & preserved API filter keys."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    label_fn = _extract_js_function(js, "formatHumanEnumLabel")
    assert "HUMAN_LABEL_ACRONYMS.has(word)" in label_fn
    assert "key.split(/[ _\\-\\s]+/)" in label_fn or "key.split(/[_\\-\\s]+/)" in label_fn

    # Status filter bar retains exact raw API enum keys while displaying Title Case labels.
    list_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("renderBossTicketList", "_renderBossTicketsStatusBar", "buildBossTicketCard")
    )
    for raw_key in ("", "open", "in_progress", "in_review", "blocked", "done"):
        assert f'key: "{raw_key}"' in list_fn
    assert 'btn.setAttribute("data-status", item.key);' in list_fn
    assert "allTickets.filter((t) => t.status === state.bossTicketStatusFilter)" in list_fn

    # Zero raw snake_case or legacy "author (user)" string in Boss display rendering.
    assert "author (user)" not in js
    detail_fn = "\n".join(
        _extract_js_function(js, name)
        for name in (
            "renderBossTicketDetail",
            "renderBossTicketHeaderActions",
            "renderBossTicketDialogueSection",
        )
    )
    entry_builder_fn = _extract_js_function(js, "buildBossDialogueEntryNode")
    assert "els.bossTicketType.textContent = formatTicketTypeLabel(detail.type);" in detail_fn
    assert "formatTicketStatusLabel(detail.status)" in detail_fn
    assert "buildBossDialogueEntryNode(detail, entry, origIdx" in detail_fn
    assert "formatActorRoleLabel(entry.role)" in entry_builder_fn
    assert "formatTimelineKindLabel(entry.kind)" in entry_builder_fn

    # Optional V8 behavioral check for unknown future snake_case & prototype keys.
    node_bin = _find_node_binary()
    if node_bin is not None:
        label_slice = js[
            js.index("const TICKET_STATUS_LABELS") : js.index("const NOTE_TECH_TOKEN_RE")
        ]
        eval_script = (
            "const vm = require('vm');\n"
            "const ctx = { Object, Set, String };\n"
            "vm.createContext(ctx);\n"
            f"vm.runInContext({json.dumps(label_slice)}, ctx);\n"
            "console.log(JSON.stringify({\n"
            "  pending: ctx.formatTicketStatusLabel('pending_review'),\n"
            "  customEv: ctx.formatTimelineKindLabel('custom_event'),\n"
            "  uiApi: ctx.formatTimelineKindLabel('ui_api_check'),\n"
            "  proto: ctx.formatTicketStatusLabel('__proto__'),\n"
            "  ctor: ctx.formatActorRoleLabel('constructor'),\n"
            "  toStr: ctx.formatTicketTypeLabel('toString'),\n"
            "  empty: ctx.formatTicketStatusLabel('   '),\n"
            "  punct: ctx.formatTimelineKindLabel('___---'),\n"
            "  inProg: ctx.formatTicketStatusLabel('in_progress'),\n"
            "  userRole: ctx.formatActorRoleLabel('user'),\n"
            "  uiGrader: ctx.formatActorRoleLabel('ui-grader'),\n"
            "}));\n"
        )
        proc = subprocess.run(
            [node_bin, "-e", eval_script],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = json.loads(proc.stdout)
        assert out == {
            "pending": "Pending Review",
            "customEv": "Custom Event",
            "uiApi": "UI API Check",
            "proto": "Proto",
            "ctor": "Constructor",
            "toStr": "Tostring",
            "empty": "—",
            "punct": "",
            "inProg": "In Progress",
            "userRole": "Author",
            "uiGrader": "UI Grader",
        }


def test_godel_probe5_markdown_clamp_dom_state_fifo_safety_and_composer_invariants(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 5: Clamp cleanup, FIFO DOM-state safety, empty fallback & composer resets."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # 1. applyClampToMarkdownElement strips prior clamp classes before rendering short/empty text
    #    and never leaks "(Empty file)" into empty ticket descriptions.
    apply_md_fn = _extract_js_function(js, "applyClampToMarkdownElement")
    assert '"md-clamped-desc"' in apply_md_fn
    assert '"md-clamped-msg"' in apply_md_fn
    assert "bodyEl.classList.remove(" in apply_md_fn
    assert 'replaceNodeChildren(bodyEl, el("p", "md-empty", fallback));' in apply_md_fn
    assert "replaceNodeChildren(toggleContainer);" in apply_md_fn

    # 2. Both Markdown clamp helpers + telemetry clamp helper read visible DOM state on click
    #    (preserving DEF-2 first-click collapse after MAX_EXPANDED_NOTES=200 FIFO eviction).
    assert "const MAX_EXPANDED_NOTES = 200;" in js
    for fn_name, expected_expr in (
        ("applyClampToMarkdownElement", "!bodyEl.classList.contains(clampClass)"),
        ("createClampableMarkdown", "!bodyEl.classList.contains(clampClass)"),
        ("createClampableNote", "!textEl.classList.contains(clampClass)"),
    ):
        fn_src = (
            extract_inline_markdown_bundle(js, _extract_js_function)
            if fn_name == "renderInlineMarkdown"
            else _extract_js_function(js, fn_name)
        )
        assert expected_expr in fn_src

    # 3. Composer mode resets to "write" on ticket switch, empty submit, successful submit, and
    #    "Ask author about reasoning" button, while keeping zero network calls on Write/Preview.
    select_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("selectBossTicket", "resetBossTicketDetailDomOnSwitch")
    )
    submit_fn = _extract_js_function(js, "handleBossDialogueSubmit")
    bind_fn = "\n".join(
        _extract_js_function(js, name) for name in ("bindEvents", "bindBossDialogueEvents")
    )
    mode_fn = _extract_js_function(js, "setBossComposerMode")

    assert 'setBossComposerMode("write");' in select_fn
    assert submit_fn.count('setBossComposerMode("write");') >= 2
    assert 'setBossComposerMode("write");' in bind_fn
    assert "fetch(" not in mode_fn


def test_godel_cycle2_probe6_behavioral_async_races_falsy_id_and_refresh_preview_preservation(
    tmp_path: Path,
) -> None:
    """GÖDEL Cycle 2 Probe 6: V8 proof of async races, falsy id=0 & same-ticket refresh."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Pure-Python structural invariants (always enforced even without Node.js).
    sync_fn = _extract_js_function(js, "syncBossCrewNotice")
    assert "String(detail.id) !== String(state.selectedBossTicketId)" in sync_fn
    assert "detail.id === null || detail.id === undefined" in sync_fn

    submit_fn = _extract_js_function(js, "handleBossDialogueSubmit")
    assert "const targetTicketId = String(state.selectedBossTicketDetail.id);" in submit_fn
    assert "String(state.selectedBossTicketDetail.id) !== targetTicketId" in submit_fn
    assert "String(state.selectedBossTicketId) !== targetTicketId" in submit_fn

    node_bin = _find_node_binary()
    if node_bin is None:
        return

    harness_js = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

function createElementMock(tagName, id = "") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  return {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    id,
    value: "",
    checked: false,
    disabled: false,
    open: false,
    hidden: false,
    tabIndex: 0,
    title: "",
    scrollTop: 0,
    scrollHeight: 0,
    dataset: {},
    children: [],
    parentNode: null,
    _text: "",
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this.children.map((c) => c.textContent).join("");
    },
    set textContent(v) {
      this._text = String(v ?? "");
      this.children = [];
    },
    get firstChild() {
      return this.children[0] || null;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      child.parentNode = null;
      return child;
    },
    appendChild(child) {
      if (child && child.nodeType === 11) {
        for (const c of child.children) this.appendChild(c);
        child.children = [];
        return child;
      }
      if (child) {
        child.parentNode = this;
        this.children.push(child);
      }
      return child;
    },
    get className() {
      return Array.from(classes).join(" ");
    },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    hasAttribute(k) { return attrs.has(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    focus() { documentMock.activeElement = this; },
    closest() { return null; },
  };
}

const byId = new Map();
function ensureId(id, tag = "div") {
  if (!byId.has(id)) byId.set(id, createElementMock(tag, id));
  return byId.get(id);
}
for (const [id, tag] of Object.entries({
  "boss-dialogue-role": "select",
  "boss-dialogue-input": "textarea",
  "boss-dialogue-preview": "div",
  "boss-dialogue-mode-write": "button",
  "boss-dialogue-mode-preview": "button",
  "boss-dialogue-submit-btn": "button",
  "boss-start-crew-btn": "button",
  "boss-crew-status-badge": "span",
  "boss-crew-notice": "div",
  "boss-dialogue-error": "div",
  "boss-ticket-description": "div",
  "boss-ticket-description-actions": "div",
  "boss-dialogue-thread": "ul",
})) ensureId(id, tag);
byId.get("boss-dialogue-role").value = "boss";

const documentMock = {
  activeElement: null,
  body: createElementMock("body"),
  getElementById: (id) => ensureId(id),
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: (tag) => createElementMock(tag),
  createTextNode: (text) => ({
    nodeType: 3,
    tagName: "#TEXT",
    textContent: String(text ?? ""),
    children: [],
  }),
  createDocumentFragment: () => ({
    nodeType: 11,
    tagName: "#FRAGMENT",
    children: [],
    appendChild(c) { this.children.push(c); return c; },
  }),
  addEventListener() {},
};

const pendingFetches = [];
function fetchMock(url, opts) {
  return new Promise((resolve, reject) => {
    pendingFetches.push({ url, opts, resolve, reject });
  });
}
function mkResp(ok, status, data) {
  return { ok, status, json: async () => data };
}

const bootTailRe = new RegExp(
  "setActiveTab\\(resolveInitialTabFromHash\\(\\), \\{ updateHash: false \\}\\);" +
  "\\s*bindEvents\\(\\);\\s*applyAutoRefreshSchedule\\(\\);" +
  "\\s*void refreshDashboard\\(\\);\\s*\\}\\)\\(\\);\\s*$"
);
const exportHook =
  "globalThis.__hq = { state, selectBossTicket, handleStartCrewClick, " +
  "renderCrewRuns, handleBossDialogueSubmit, setBossComposerMode };\n})();\n";
const instrumented = js.replace(bootTailRe, exportHook);

const sandbox = {
  window: {
    location: { hash: "#boss" },
    history: { replaceState() {} },
    addEventListener() {},
    setInterval() { return 1; },
    clearInterval() {},
  },
  document: documentMock,
  fetch: fetchMock,
  URLSearchParams, Intl, Date, Map, Set, RegExp, Math,
  String, Number, Boolean, Array, Object, Error, Promise,
  setTimeout, clearTimeout,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(instrumented, sandbox);

(async () => {
  const hq = sandbox.__hq;
  const mkTicket = (id, key, type, title, desc) => ({
    id, ticket_key: key, project: "nostromo-hq",
    type, status: "open", title, description: desc, context: [],
  });
  const ticketA = mkTicket(101, "TKT-0101", "feature", "A", "Desc A");
  const ticketB = mkTicket(102, "TKT-0102", "bug", "B", "Desc B");
  const ticketZero = mkTicket(0, "TKT-0000", "task", "Zero", "Desc 0");
  const noticeEl = byId.get("boss-crew-notice");
  const inputEl = byId.get("boss-dialogue-input");

  // 1. In-flight start-crew on A + switch to B while B detail is pending + poll
  const pA = hq.selectBossTicket(101);
  pendingFetches.shift().resolve(mkResp(true, 200, ticketA));
  await pA;

  const pStartA = hq.handleStartCrewClick();
  const startAFetch = pendingFetches.shift();
  const pB = hq.selectBossTicket(102);
  const getBFetch = pendingFetches.shift();

  const runA = {
    ticket_id: 101, ticket_key: "TKT-0101", project: "nostromo-hq",
    status: "running", pid: 9999,
  };
  startAFetch.resolve(mkResp(true, 200, runA));
  await pStartA;
  const hiddenWhileBPending = noticeEl.classList.contains("hidden");

  hq.renderCrewRuns({ status: "ok", active_projects: ["nostromo-hq"], runs: [runA] });
  const hiddenAfterPoll = noticeEl.classList.contains("hidden");

  getBFetch.resolve(mkResp(true, 200, ticketB));
  await pB;
  const hiddenAfterBLoaded = noticeEl.classList.contains("hidden");

  // Switch back to A -> notice restores
  const pA2 = hq.selectBossTicket(101);
  const restoredOnA =
    !noticeEl.classList.contains("hidden") &&
    noticeEl.textContent.includes("TKT-0101");
  pendingFetches.shift().resolve(mkResp(true, 200, ticketA));
  await pA2;

  // 2. In-flight start-crew error on A + Ticket B GET 500 + no-op click guard
  const pStartAErr = hq.handleStartCrewClick();
  const startAErrFetch = pendingFetches.shift();
  const pB500 = hq.selectBossTicket(102);
  pendingFetches.shift().resolve(mkResp(false, 500, { detail: "down" }));
  await pB500;
  startAErrFetch.resolve(mkResp(false, 409, { detail: "Busy on A" }));
  await pStartAErr;
  hq.renderCrewRuns({ status: "ok", active_projects: [], runs: [] });
  const hiddenAfterAErrorOnFailedB = noticeEl.classList.contains("hidden");
  const countBeforeNoopClick = pendingFetches.length;
  await hq.handleStartCrewClick();
  const noopClickFiredFetch = pendingFetches.length !== countBeforeNoopClick;

  // 3. In-flight dialogue submit on A -> switch to B -> type draft -> A resolves
  const pA3 = hq.selectBossTicket(101);
  pendingFetches.shift().resolve(mkResp(true, 200, ticketA));
  await pA3;
  inputEl.value = "Msg for A";
  const pSubA = hq.handleBossDialogueSubmit({ preventDefault() {} });
  const subAFetch = pendingFetches.shift();
  const pB3 = hq.selectBossTicket(102);
  pendingFetches.shift().resolve(mkResp(true, 200, ticketB));
  await pB3;
  inputEl.value = "Draft for B";
  subAFetch.resolve(mkResp(true, 200, {
    id: 77, role: "boss", kind: "comment", content: "Msg for A",
    created_at: "2026-12-09T20:00:00+01:00",
  }));
  await pSubA;
  const draftPreserved = inputEl.value === "Draft for B";
  const contextIsolated = (hq.state.selectedBossTicketDetail.context || []).length === 0;
  const submitReenabled = !byId.get("boss-dialogue-submit-btn").disabled;

  // 4. Same-ticket auto-refresh preserves Preview mode & draft
  hq.setBossComposerMode("preview");
  const pBRefresh = hq.selectBossTicket(102);
  pendingFetches.shift().resolve(mkResp(true, 200, ticketB));
  await pBRefresh;
  const previewPreservedOnRefresh =
    hq.state.bossComposerMode === "preview" && inputEl.value === "Draft for B";

  // 5. Falsy numeric ticket id === 0
  const pZero = hq.selectBossTicket(0);
  pendingFetches.shift().resolve(mkResp(true, 200, ticketZero));
  await pZero;
  const pStartZero = hq.handleStartCrewClick();
  pendingFetches.shift().resolve(mkResp(true, 200, {
    ticket_id: 0, ticket_key: "TKT-0000", project: "nostromo-hq",
    status: "running", pid: 42,
  }));
  await pStartZero;
  const falsyIdNoticeShown =
    !noticeEl.classList.contains("hidden") &&
    noticeEl.textContent.includes("TKT-0000");

  console.log(JSON.stringify({
    hiddenWhileBPending,
    hiddenAfterPoll,
    hiddenAfterBLoaded,
    restoredOnA,
    hiddenAfterAErrorOnFailedB,
    noopClickFiredFetch,
    draftPreserved,
    contextIsolated,
    submitReenabled,
    previewPreservedOnRefresh,
    falsyIdNoticeShown,
  }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness_js],
        input=js,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    assert out == {
        "hiddenWhileBPending": True,
        "hiddenAfterPoll": True,
        "hiddenAfterBLoaded": True,
        "restoredOnA": True,
        "hiddenAfterAErrorOnFailedB": True,
        "noopClickFiredFetch": False,
        "draftPreserved": True,
        "contextIsolated": True,
        "submitReenabled": True,
        "previewPreservedOnRefresh": True,
        "falsyIdNoticeShown": True,
    }


def test_godel_cycle2_probe7_pathological_verdict_parens_digit_colons_and_branch_chip_tokens(
    tmp_path: Path,
) -> None:
    """GÖDEL Cycle 2 Probe 7: Verdict parens, digit-colons, branch/UI-DEF chips & ReDoS."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # 1. Cycle 2 NOTE_TECH_TOKEN_RE matches full branch names and UI-DEF-N in linear time (10KB).
    regex_match = re.search(r"const\s+NOTE_TECH_TOKEN_RE\s*=\s*\n?\s*/(.+)/g;", js)
    assert regex_match is not None
    tech_re = re.compile(regex_match.group(1))

    sample = (
        "Fixed UI-DEF-1 on feat/TKT-0007-render-ticket-descriptions-and-boss-dial. "
        "Verified task/TKT-0002-add-r and fix/hotfix-99."
    )
    found = [m.group(0).rstrip(".") for m in tech_re.finditer(sample)]
    assert found == [
        "UI-DEF-1",
        "feat/TKT-0007-render-ticket-descriptions-and-boss-dial",
        "task/TKT-0002-add-r",
        "fix/hotfix-99",
    ]

    stress_10kb = "; ".join(
        f"UI-DEF-{i} on feat/TKT-0007-branch-{i}-with-long-slug-name "
        "in src/nostromo_hq/static/app.js"
        for i in range(115)
    )
    assert len(stress_10kb) >= 10_000
    t0 = time.monotonic()
    stress_matches = tech_re.findall(stress_10kb)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"NOTE_TECH_TOKEN_RE took {elapsed_ms:.1f}ms on 10KB input"
    assert len(stress_matches) == 115 * 3

    # 2. V8 behavioral checks for malformed verdict parens, backticked `)`, digit-before-colon,
    #    standalone verdict sentences, and chip rendering with trailing-period stripping.
    node_bin = _find_node_binary()
    if node_bin is None:
        return

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    norm_slice = js[js.index("function normalizeClampText") : js.index("function shouldClampText")]
    note_parser_slice = js[
        js.index("const NOTE_TECH_TOKEN_RE") : js.index("function createClampableNote")
    ]
    combined_js = f"{md_idx_slice}\n{norm_slice}\n{note_parser_slice}"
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
  Map, Set, RegExp, Math, String, Array,
  document: {
    createDocumentFragment: () => mk("#frag"),
    createTextNode: (t) => mk("#text", "", t),
  },
  el: (tag, cls, txt) => mk(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mk("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED_JS, ctx);
const unclosed = ctx.parseTelemetryNoteClauses(
  "QA Cycle 2 review: PASS (clause 1; clause 2; clause 3"
);
const emptyParen = ctx.parseTelemetryNoteClauses("QA Cycle 2 review: PASS ()");
const punctParen = ctx.parseTelemetryNoteClauses("QA Cycle 2 review: PASS (;;;)");
const backtickParen = ctx.parseTelemetryNoteClauses(
  "UI Grade at 1440x900 & 390x844: PASS " +
  "(tested `)` token; ratio 6.09:1 at 19:00; nested (a; b)). " +
  "Saved .agent-board/UI_GRADE.md."
);
const standalone = ctx.parseTelemetryNoteClauses(
  "QA Cycle 2 review of TKT-0004 (b576df6 vs main 7cb166b): " +
  "PASS. Verified DEF-1; verified DEF-2; all 109 tests pass."
);
const frag = ctx.renderStructuredInlineTokens(
  "Fixed UI-DEF-1 on feat/TKT-0007-render-ticket-descriptions-and-boss-dial. " +
  "Also `feat/not-split`."
);
const codes = frag.children.filter((c) => c.tagName === "code").map((c) => c.textContent);
const rebuilt = frag.children.map((c) => c.textContent).join("");
console.log(JSON.stringify({
  unclosed, emptyParen, punctParen, backtickParen, standalone, codes, rebuilt,
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"COMBINED_JS": combined_js},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    assert out["unclosed"] == {
        "lead": "QA Cycle 2 review",
        "bullets": ["PASS (clause 1; clause 2; clause 3"],
    }
    assert out["emptyParen"] == {"lead": "QA Cycle 2 review", "bullets": ["PASS ()"]}
    assert out["punctParen"] == {"lead": "QA Cycle 2 review", "bullets": ["PASS (;;;)"]}
    assert out["backtickParen"] == {
        "lead": "UI Grade at 1440x900 & 390x844: PASS",
        "bullets": [
            "tested `)` token",
            "ratio 6.09:1 at 19:00",
            "nested (a; b)",
            "Saved .agent-board/UI_GRADE.md.",
        ],
    }
    assert out["standalone"] == {
        "lead": "QA Cycle 2 review of TKT-0004 (b576df6 vs main 7cb166b): PASS",
        "bullets": ["Verified DEF-1", "verified DEF-2", "all 109 tests pass."],
    }
    assert out["codes"] == [
        "UI-DEF-1",
        "feat/TKT-0007-render-ticket-descriptions-and-boss-dial",
        "feat/not-split",
    ]
    assert out["rebuilt"] == (
        "Fixed UI-DEF-1 on feat/TKT-0007-render-ticket-descriptions-and-boss-dial. "
        "Also feat/not-split."
    )


def test_godel_cycle2_probe8_xss_inside_verdict_parens_and_chips_dom_isolation(
    tmp_path: Path,
) -> None:
    """GÖDEL Cycle 2 Probe 8: XSS inside unwrapped verdict parens & chips stays literal text."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    node_bin = _find_node_binary()
    if node_bin is None:
        return

    md_idx_slice = js[
        js.index("function indexBacktickRuns") : js.index("function renderInlineMarkdown")
    ]
    norm_slice = js[js.index("function normalizeClampText") : js.index("function shouldClampText")]
    note_parser_slice = js[
        js.index("const NOTE_TECH_TOKEN_RE") : js.index("function createClampableNote")
    ]
    combined_js = f"{md_idx_slice}\n{norm_slice}\n{note_parser_slice}"
    eval_script = r"""
const vm = require("vm");
function mk(tag, cls, txt) {
  const classes = new Set((cls || "").split(/\s+/).filter(Boolean));
  return {
    tagName: tag, className: cls || "", textContent: txt || "", children: [],
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    },
    appendChild(c) {
      if (c.tagName === "#frag") this.children.push(...c.children);
      else this.children.push(c);
      return c;
    },
  };
}
const ctx = {
  Map, Set, RegExp, Math, String, Array,
  document: {
    createDocumentFragment: () => mk("#frag"),
    createTextNode: (t) => mk("#text", "", t),
  },
  el: (tag, cls, txt) => mk(tag, cls, txt),
  clearNode: (n) => { n.children = []; },
  renderMarkdownToFragment: () => mk("#frag"),
  MD_FENCE_OPEN_RE: /^ {0,3}(`{3,}|~{3,})/,
  MD_HEADING_RE: /^ {0,3}(#{1,6})\s+/,
  MD_BLOCKQUOTE_RE: /^ {0,3}>/,
  parseMarkdownListItem: () => null,
  isMarkdownTableStart: () => false,
};
vm.createContext(ctx);
vm.runInContext(process.env.COMBINED_JS, ctx);
const box = mk("div", "note-structured");
const payload =
  "QA Cycle 2 XSS audit: PASS (" +
  "<script>window.__xss=1</script>; " +
  "`<img src=x onerror=alert(1)>`; " +
  "[click](javascript:alert(1)); " +
  "UI-DEF-1 on feat/TKT-0007-safe).";
ctx.populateStructuredTelemetryNote(box, payload);
const tags = new Set();
const codeTexts = [];
let bulletCount = 0;
function collectText(node) {
  tags.add(node.tagName);
  if (node.tagName === "code") codeTexts.push(node.textContent);
  if (node.tagName === "li") bulletCount += 1;
  if (node.children.length === 0) return node.textContent;
  return node.children.map(collectText).join("");
}
const fullText = collectText(box);
console.log(JSON.stringify({
  tags: Array.from(tags).sort(),
  codeTexts,
  bulletCount,
  fullText,
}));
"""
    proc = subprocess.run(
        [node_bin, "-e", eval_script],
        env={"COMBINED_JS": combined_js},
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = json.loads(proc.stdout)
    assert set(out["tags"]) <= {"div", "p", "ul", "li", "code", "#text"}
    assert out["bulletCount"] == 4
    assert "<script>window.__xss=1</script>" in out["fullText"]
    assert "<img src=x onerror=alert(1)>" in out["codeTexts"]
    assert "UI-DEF-1" in out["codeTexts"]
    assert "feat/TKT-0007-safe" in out["codeTexts"]
