"""Deterministic tests for TKT-0007: Markdown descriptions/dialogue, composer & notes."""

from __future__ import annotations

import hashlib
import re
import time
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle
from tests._test_helpers import contrast_ratio as _contrast_ratio


def _make_client(tmp_path: Path) -> TestClient:
    settings = DashboardSettings(
        workspace_dir=tmp_path / "workspaces",
        telemetry_file=tmp_path / "runs.jsonl",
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
    depth = 0
    for idx in range(match.end() - 1, len(js_source)):
        ch = js_source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return js_source[match.start() : idx + 1]
    raise AssertionError(f"Unbalanced braces while parsing JS function {func_name!r}")


def _extract_css_rule_block(css_source: str, selector: str) -> str:
    """Extract the declaration block for an exact standalone CSS selector."""
    pattern = re.compile(rf"(?:\A|(?:\}}|\*/)\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css_source)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


def _srgb_channel(hex_component: str) -> float:
    c = int(hex_component, 16) / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


class _DomStructureParser(HTMLParser):
    """Collect IDs, tags, classes, ancestor stacks, and static asset URLs."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.all_ids: list[str] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None]]] = {}
        self.ancestors_by_id: dict[str, list[tuple[str, str]]] = {}
        self.textareas: list[str] = []
        self.classes: set[str] = set()
        self.external_urls: list[str] = []
        self._stack: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls_attr = attr_map.get("class") or ""
        for cls in cls_attr.split():
            self.classes.add(cls)

        for key in ("href", "src"):
            val = attr_map.get(key) or ""
            if val.startswith(("http://", "https://", "//")):
                self.external_urls.append(val)

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"] or "")
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"] or "")

        el_id = attr_map.get("id")
        if el_id:
            self.all_ids.append(el_id)
            self.elements_by_id[el_id] = (tag, attr_map)
            self.ancestors_by_id[el_id] = list(self._stack)
        if tag == "textarea":
            self.textareas.append(el_id or "")

        if tag not in {"meta", "link", "input", "br", "hr", "img"}:
            self._stack.append((tag, cls_attr))

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                del self._stack[idx:]
                break


def test_html_semantic_description_div_composer_gap_fix_and_v6_parity(tmp_path: Path) -> None:
    """AC-1, AC-5, AC-9: Semantic div description, tightened composer markup, and hash parity."""
    client = _make_client(tmp_path)
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"
    html = index_resp.text

    parser = _DomStructureParser()
    parser.feed(html)

    assert parser.external_urls == []
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert len(parser.all_ids) == len(set(parser.all_ids)), "Duplicate DOM IDs found in index.html"

    # Byte parity and Cache-Control: no-cache for content-hashed assets.
    for versioned_url, bare_url in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned_url)
        b_resp = client.get(bare_url)
        assert v_resp.status_code == 200
        assert b_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert versioned_url == f"{bare_url}?v={hashlib.sha256(b_resp.content).hexdigest()[:8]}"
        assert b_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == b_resp.content

    # AC-1: #boss-ticket-description upgraded from <p> to <div class="boss-reasoning-text md-prose">
    desc_tag, desc_attrs = parser.elements_by_id["boss-ticket-description"]
    assert desc_tag == "div"
    desc_classes = set((desc_attrs.get("class") or "").split())
    assert {"boss-reasoning-text", "md-prose"}.issubset(desc_classes)
    assert "boss-ticket-description-actions" in parser.elements_by_id

    # AC-5: Composer textarea in .boss-dialogue-field, plus Design Studio & Uber Agent inputs.
    assert parser.textareas == [
        "boss-dialogue-input",
        "ds-brand-edit-textarea",
        "uber-agent-input",
    ]
    ta_tag, ta_attrs = parser.elements_by_id["boss-dialogue-input"]
    assert ta_tag == "textarea"
    assert ta_attrs.get("rows") == "2"

    ta_ancestor_classes = [cls for _, cls in parser.ancestors_by_id["boss-dialogue-input"]]
    assert any("boss-dialogue-field" in cls.split() for cls in ta_ancestor_classes)
    assert not any("filter-field" in cls.split() for cls in ta_ancestor_classes)

    assert "Markdown supported" in html
    assert "boss-composer-hint" in parser.classes
    assert "boss-composer-header" in parser.classes

    write_tag, write_attrs = parser.elements_by_id["boss-dialogue-mode-write"]
    preview_btn_tag, preview_btn_attrs = parser.elements_by_id["boss-dialogue-mode-preview"]
    preview_box_tag, preview_box_attrs = parser.elements_by_id["boss-dialogue-preview"]

    assert write_tag == "button"
    assert write_attrs.get("type") == "button"
    assert write_attrs.get("aria-pressed") == "true"
    assert preview_btn_tag == "button"
    assert preview_btn_attrs.get("type") == "button"
    assert preview_btn_attrs.get("aria-pressed") == "false"
    assert preview_box_tag == "div"
    preview_classes = set((preview_box_attrs.get("class") or "").split())
    assert {"boss-dialogue-preview", "md-prose", "hidden"}.issubset(preview_classes)

    # Every getElementById in app.js resolves to an ID in index.html.
    js = client.get("/static/app.js").text
    js_ids = set(re.findall(r'document\.getElementById\("([^"]+)"\)', js))
    assert js_ids - set(parser.all_ids) == set()


def test_markdown_rendering_in_description_and_dialogue_with_xss_safety(tmp_path: Path) -> None:
    """AC-1, AC-2, AC-4: DOM Markdown rendering, empty fallback, collapse/expand & XSS safety."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Zero unsafe DOM/script sinks across the entire JS bundle.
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
        assert sink not in js
    assert re.search(r"\beval\s*\(", js) is None

    # renderMarkdownToFragment accepts optional custom emptyFallback defaulting to "(Empty file)".
    root_md_fn = _extract_js_function(js, "renderMarkdownToFragment")
    assert "emptyFallback" in root_md_fn
    assert '"(Empty file)"' in root_md_fn

    # #boss-ticket-description uses applyClampToMarkdownElement with author-friendly empty fallback.
    detail_fn = "\n".join(
        _extract_js_function(js, name)
        for name in (
            "renderBossTicketDetail",
            "renderBossTicketDescription",
            "renderBossTicketDialogueSection",
        )
    )
    assert "applyClampToMarkdownElement(els.bossTicketDescription" in detail_fn
    assert '"No initial description provided by the ticket author."' in detail_fn
    assert 'clampClass: "md-clamped-desc"' in detail_fn
    assert "key: `ticket-desc|${detail.id}`" in detail_fn

    # #boss-dialogue-thread delegates to buildBossDialogueEntryNode (createClampableMarkdown).
    assert "buildBossDialogueEntryNode(detail, entry, origIdx" in detail_fn
    entry_builder_fn = _extract_js_function(js, "buildBossDialogueEntryNode")
    assert "createClampableMarkdown({" in entry_builder_fn
    assert 'clampClass: "md-clamped-msg"' in entry_builder_fn
    assert (
        "ticket-msg|${detail.id}|${entry.id ?? origIdx}|${entry.created_at ||" in entry_builder_fn
    )

    # shouldClampMarkdown detects length, line count, code fences, tables, lists & multi-blocks.
    should_md_fn = _extract_js_function(js, "shouldClampMarkdown")
    assert "shouldClampText(normalized, maxChars, maxLines)" in should_md_fn
    assert "MD_FENCE_OPEN_RE.test(line)" in should_md_fn
    assert "isMarkdownTableStart(lines, i)" in should_md_fn
    assert "parseMarkdownListItem(line)" in should_md_fn

    # Markdown clamp helpers use native buttons, ARIA, DOM-state safety, and zero network calls.
    for fn_name in ("applyClampToMarkdownElement", "createClampableMarkdown"):
        fn_src = _extract_js_function(js, fn_name)
        assert "renderMarkdownToFragment(normalized, fallback)" in fn_src
        assert "shouldClampMarkdown(normalized, maxChars, maxLines)" in fn_src
        assert 'el("button", "btn-text-toggle"' in fn_src
        assert 'toggleBtn.type = "button"' in fn_src
        assert 'setAttribute("aria-expanded"' in fn_src
        assert 'setAttribute("aria-controls"' in fn_src
        assert "const currentlyExpanded = !bodyEl.classList.contains(clampClass);" in fn_src
        assert "setNoteExpanded(key, nextExpanded)" in fn_src
        assert "fetch(" not in fn_src


def test_composer_write_preview_toggle_and_submission_contract(tmp_path: Path) -> None:
    """AC-5: Zero-network Write/Preview toggle, empty preview fallback, and submission flow."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    assert 'bossComposerMode: "write",' in js

    preview_fn = _extract_js_function(js, "renderBossComposerPreview")
    assert 'renderMarkdownToFragment(draft, "Nothing to preview yet.")' in preview_fn
    assert "fetch(" not in preview_fn

    mode_fn = _extract_js_function(js, "setBossComposerMode")
    assert 'const resolved = mode === "preview" ? "preview" : "write";' in mode_fn
    assert 'els.bossDialogueModeWrite.setAttribute("aria-pressed", String(!isPreview));' in mode_fn
    assert 'els.bossDialogueModePreview.setAttribute("aria-pressed", String(isPreview));' in mode_fn
    assert 'els.bossDialogueInput.classList.toggle("hidden", isPreview);' in mode_fn
    assert 'els.bossDialoguePreview.classList.toggle("hidden", !isPreview);' in mode_fn
    assert "renderBossComposerPreview();" in mode_fn
    assert "fetch(" not in mode_fn

    submit_fn = _extract_js_function(js, "handleBossDialogueSubmit")
    assert 'setBossComposerMode("write");' in submit_fn
    assert "const content = els.bossDialogueInput.value;" in submit_fn

    bind_fn = "\n".join(
        _extract_js_function(js, name) for name in ("bindEvents", "bindBossDialogueEvents")
    )
    assert "els.bossDialogueModeWrite.addEventListener" in bind_fn
    assert "els.bossDialogueModePreview.addEventListener" in bind_fn
    assert 'setBossComposerMode("write");' in bind_fn
    assert 'setBossComposerMode("preview");' in bind_fn

    # Global R shortcut stays suppressed on form fields and active on Write/Preview buttons.
    editable_fn = _extract_js_function(js, "isEditableElement")
    assert '"TEXTAREA"' in editable_fn
    assert '"BUTTON"' not in editable_fn


def test_ticket_scoped_boss_crew_notice_and_async_selection_race_guard(tmp_path: Path) -> None:
    """AC-6: Per-ticket Object.create(null) crew notices and monotonic selectBossTicket guard."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    assert "bossCrewNotices: Object.create(null)," in js
    assert "bossTicketRequestSeq: 0," in js

    sync_fn = _extract_js_function(js, "syncBossCrewNotice")
    assert "state.bossCrewNotices[String(detail.id)]" in sync_fn
    assert "setNotice(els.bossCrewNotice, null);" in sync_fn

    crew_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("renderBossCrewControls", "_resetBossCrewControlsEmpty")
    )
    assert "syncBossCrewNotice(null);" in crew_fn
    assert "syncBossCrewNotice(detail);" in crew_fn

    start_fn = _extract_js_function(js, "handleStartCrewClick")
    assert "const ticketIdKey = String(detail.id);" in start_fn
    assert "delete state.bossCrewNotices[ticketIdKey];" in start_fn
    assert "state.bossCrewNotices[ticketIdKey] = {" in start_fn
    assert "renderBossCrewControls(state.selectedBossTicketDetail);" in start_fn

    select_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("selectBossTicket", "resetBossTicketDetailDomOnSwitch")
    )
    assert "state.bossTicketRequestSeq += 1;" in select_fn
    assert "const requestSeq = state.bossTicketRequestSeq;" in select_fn
    assert 'setBossComposerMode("write");' in select_fn
    assert "syncBossCrewNotice({ id: ticketId });" in select_fn
    assert "requestSeq !== state.bossTicketRequestSeq" in select_fn
    assert "String(state.selectedBossTicketId) !== String(ticketId)" in select_fn

    overview_fn = _extract_js_function(js, "renderBossTicketsOverview")
    assert "state.bossTicketRequestSeq += 1;" in overview_fn


def test_structured_expanded_telemetry_notes_parser_and_dom_chipizer(tmp_path: Path) -> None:
    """AC-7: Dual-state compact/structured telemetry notes across Overview & Agent views."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    for fn_name in (
        "hasMultilineMarkdownStructure",
        "findFirstTopLevelColon",
        "splitTopLevelClauses",
        "parseTelemetryNoteClauses",
        "appendTechnicalTokenChips",
        "renderStructuredInlineTokens",
        "populateStructuredTelemetryNote",
        "createClampableNote",
    ):
        fn_body = _extract_js_function(js, fn_name)
        assert "fetch(" not in fn_body

    # Verify createClampableNote is invoked on Overview + Agent Latest + Agent Earlier Runs.
    assert "createClampableNote(" in _extract_js_function(js, "buildTelemetryRunRow")
    agent_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert agent_fn.count("createClampableNote(") >= 2

    # Compact 2-line preview when collapsed; lazily populated structured view when expanded.
    clamp_note_fn = _extract_js_function(js, "createClampableNote")
    assert "note-content-region" in clamp_note_fn
    assert "note-structured" in clamp_note_fn
    assert "populateStructuredTelemetryNote(structuredEl, normalized" in clamp_note_fn
    assert "const currentlyExpanded = !textEl.classList.contains(clampClass);" in clamp_note_fn
    assert 'textEl.classList.toggle("hidden", nextExpanded);' in clamp_note_fn
    assert 'structuredEl.classList.toggle("hidden", !nextExpanded);' in clamp_note_fn

    # Balanced-parenthesis & matched-backtick awareness in clause splitting.
    split_fn = _extract_js_function(js, "splitTopLevelClauses")
    assert "parenDepth" in split_fn
    assert "bracketDepth" in split_fn
    assert "indexBacktickRuns" in split_fn
    assert "findNextBacktickRun" in split_fn

    # Strictly DOM-only inline code chips (zero unsafe sinks).
    chip_fn = _extract_js_function(js, "appendTechnicalTokenChips")
    assert "document.createTextNode(" in chip_fn
    assert 'el("code", "md-inline-code", tokenText)' in chip_fn

    # Extract and test the technical token regex directly for coverage and linear-time safety.
    regex_match = re.search(r"const\s+NOTE_TECH_TOKEN_RE\s*=\s*\n?\s*/(.+)/g;", js)
    assert regex_match is not None
    tech_re = re.compile(regex_match.group(1))

    sample_note = (
        "Implemented TKT-0007 (commit 19d664a): verified AC-1, QA-1, UI-1, DES-3, DEF-2 "
        "in src/nostromo_hq/static/app.js, tests/test_markdown_tickets_and_notes.py, "
        ".agent-board/SPEC.md, runs.jsonl, /api/dashboard; uv run pytest and uv run ruff check "
        "pass with Cache-Control: no-cache."
    )
    found_tokens = set(tech_re.findall(sample_note))
    for expected in (
        "TKT-0007",
        "19d664a",
        "AC-1",
        "QA-1",
        "UI-1",
        "DES-3",
        "DEF-2",
        "src/nostromo_hq/static/app.js",
        "tests/test_markdown_tickets_and_notes.py",
        ".agent-board/SPEC.md",
        "runs.jsonl",
        "/api/dashboard",
        "uv run pytest",
        "uv run ruff check",
        "Cache-Control: no-cache",
    ):
        assert expected in found_tokens, f"Expected token {expected!r} in {found_tokens}"

    # Linear-time ReDoS stress test on 5KB adversarial string.
    stress_input = ("uv run " + "a" * 40 + "; " + "/api/" + "x" * 60 + " ") * 50
    t0 = time.monotonic()
    tech_re.findall(stress_input)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 100.0, f"Token regex took {elapsed_ms:.1f}ms on 5KB input"


def test_human_readable_enum_labels_zero_raw_snake_case_and_filter_key_preservation(
    tmp_path: Path,
) -> None:
    """AC-8: Clean Title Case labels across Boss UI while keeping API/filter enum keys intact."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Canonical null-prototype label maps.
    for map_name in (
        "TICKET_STATUS_LABELS",
        "TICKET_TYPE_LABELS",
        "TIMELINE_KIND_LABELS",
        "ACTOR_ROLE_LABELS",
    ):
        assert f"const {map_name} = Object.assign(Object.create(null)," in js

    for expected_mapping in (
        'open: "Open"',
        'in_progress: "In Progress"',
        'in_review: "In Review"',
        'blocked: "Blocked"',
        'done: "Done"',
        'feature: "Feature"',
        'bug: "Bug"',
        'task: "Task"',
        'comment: "Comment"',
        'spec: "Spec"',
        'design: "Design"',
        'handoff: "Handoff"',
        'qa_report: "QA Report"',
        'ui_grade: "UI Grade"',
        'status_change: "Status Change"',
        'git_event: "Git Event"',
        'boss: "Boss"',
        'user: "Author"',
        'dev: "Dev"',
        'qa: "QA"',
        '"ui-grader": "UI Grader"',
        '"ui-designer": "UI Designer"',
        'system: "System"',
    ):
        assert expected_mapping in js, f"Missing canonical label mapping: {expected_mapping}"

    # Raw "author (user)" label must be completely removed.
    assert "author (user)" not in js

    # Boss ticket list preserves exact API enum filter keys while rendering formatted labels.
    list_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("renderBossTicketList", "_renderBossTicketsStatusBar", "buildBossTicketCard")
    )
    assert 'key: "in_progress"' in list_fn
    assert 'key: "in_review"' in list_fn
    assert 'formatTicketStatusLabel("in_progress")' in list_fn
    assert 'formatTicketStatusLabel("in_review")' in list_fn
    assert 'btn.setAttribute("data-status", item.key);' in list_fn
    assert "formatTicketTypeLabel(ticket.type)" in list_fn
    assert "formatTicketStatusLabel(ticket.status)" in list_fn

    # Boss ticket detail header & timeline headers format type, status, role, and kind.
    detail_fn = "\n".join(
        _extract_js_function(js, name)
        for name in (
            "renderBossTicketDetail",
            "renderBossTicketHeaderActions",
            "renderBossTicketDialogueSection",
        )
    )
    entry_builder_fn = _extract_js_function(js, "buildBossDialogueEntryNode")
    assert "formatTicketTypeLabel(detail.type)" in detail_fn
    assert "formatTicketStatusLabel(detail.status)" in detail_fn
    assert "buildBossDialogueEntryNode(detail, entry, origIdx" in detail_fn
    assert "formatActorRoleLabel(entry.role)" in entry_builder_fn
    assert "formatTimelineKindLabel(entry.kind)" in entry_builder_fn


def test_styles_css_md_prose_clamping_composer_notes_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-3, AC-4, AC-5, AC-7, AC-10: Prose measure, no scroll trap, fades, composer & WCAG AA."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    assert css.count("{") == css.count("}") and css.count("{") > 0
    assert re.search(r"https?://", css) is None

    # .md-prose uses comfortable 1.65 line-height and NEVER introduces a 480px vertical scroll trap.
    prose_block = _extract_css_rule_block(css, ".md-prose")
    assert "line-height: 1.65;" in prose_block
    assert "max-height: 480px;" not in prose_block
    assert "overflow-y: auto;" not in prose_block

    # Prose children enforce 78ch measure and safe wrapping; wide blocks scroll internally.
    for prose_sel in (".md-prose p", ".md-prose li", ".md-prose .md-blockquote"):
        block = _extract_css_rule_block(css, prose_sel)
        assert "max-width: 78ch;" in block
        assert "overflow-wrap: anywhere;" in block
        assert "word-break: break-word;" in block

    for wide_sel in (".md-prose .md-code-block", ".md-prose .md-table-wrap"):
        block = _extract_css_rule_block(css, wide_sel)
        assert "78ch" not in block
        assert "max-width: 100%;" in block
        assert "overflow-x: auto;" in block

    # Markdown-safe bounded collapse & subtle bottom fade mask.
    assert "max-height: 6.2em;" in _extract_css_rule_block(css, ".md-clamped-desc")
    assert "max-height: 7.8em;" in _extract_css_rule_block(css, ".md-clamped-msg")
    fade_block = _extract_css_rule_block(css, ".md-clamped-desc::after,\n.md-clamped-msg::after")
    assert "linear-gradient(to bottom, transparent, var(--bg-input))" in fade_block
    assert "pointer-events: none;" in fade_block

    # Composer gap fix: .boss-dialogue-field does not inherit 130px flex-basis.
    composer_field_block = _extract_css_rule_block(css, ".boss-dialogue-field")
    assert "flex: 0 0 auto;" in composer_field_block
    assert "display: flex;" in composer_field_block
    assert "flex-direction: column;" in composer_field_block
    assert ".boss-composer-header" in css
    assert ".boss-composer-hint" in css
    assert ".boss-dialogue-preview" in css

    # Structured telemetry note styles.
    assert "max-width: 78ch;" in _extract_css_rule_block(css, ".note-structured-lead")
    assert "max-width: 78ch;" in _extract_css_rule_block(css, ".note-structured-list")
    assert ".note-structured .md-inline-code" in css

    # WCAG AA contrast >= 4.5:1 across all DESIGN.md §4.5 color pairings.
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    contrast_pairs = [
        ("md-prose primary on input", palette["--text-primary"], palette["--bg-input"]),
        ("fenced code block on canvas", palette["--text-primary"], palette["--bg-canvas"]),
        ("inline code chip on card", palette["--info-text"], palette["--bg-card"]),
        ("inline code chip on input", palette["--info-text"], palette["--bg-input"]),
        ("inline code chip on hover", palette["--info-text"], palette["--bg-hover"]),
        ("blockquote text", palette["--text-secondary"], "#131d2b"),
        ("show more/less on input", palette["--accent"], palette["--bg-input"]),
        ("show more/less on hover", palette["--accent"], palette["--bg-hover"]),
        ("structured lead on input", palette["--text-primary"], palette["--bg-input"]),
        ("structured bullets on input", palette["--text-secondary"], palette["--bg-input"]),
        ("structured bullets on hover", palette["--text-secondary"], palette["--bg-hover"]),
        ("structured bullets on card", palette["--text-secondary"], palette["--bg-card"]),
        ("composer hint on card", palette["--text-muted"], palette["--bg-card"]),
        ("active write/preview pill", "#ffffff", palette["--accent-strong"]),
        ("inactive write/preview pill", palette["--text-secondary"], palette["--bg-input"]),
    ]
    for label, fg_hex, bg_hex in contrast_pairs:
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, f"Contrast failure for {label} ({fg_hex} on {bg_hex}): {ratio:.2f}:1"


def test_cycle2_crew_notice_race_guards_and_verdict_paren_note_unwrapping(
    tmp_path: Path,
) -> None:
    """Cycle 2 regressions: DEF-1 stale detail race guards & DEF-2 verdict paren unwrapping."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # DEF-1: Clearing stale detail on switch + matching selectedBossTicketId before rendering
    # crew controls, crew notices, or appending dialogue responses.
    select_fn = "\n".join(
        _extract_js_function(js, name)
        for name in ("selectBossTicket", "resetBossTicketDetailDomOnSwitch")
    )
    assert "state.selectedBossTicketDetail = null;" in select_fn

    sync_fn = _extract_js_function(js, "syncBossCrewNotice")
    assert "String(detail.id) !== String(state.selectedBossTicketId)" in sync_fn

    for fn_name in ("renderCrewRuns", "handleStartCrewClick"):
        fn_src = _extract_js_function(js, fn_name)
        assert (
            "String(state.selectedBossTicketDetail.id) === String(state.selectedBossTicketId)"
            in fn_src
        )

    dialogue_submit_fn = _extract_js_function(js, "handleBossDialogueSubmit")
    assert "const targetTicketId = String(state.selectedBossTicketDetail.id);" in dialogue_submit_fn
    assert "String(state.selectedBossTicketDetail.id) !== targetTicketId" in dialogue_submit_fn

    # DEF-2: Digit-preceded header colons (e.g. "390x844: PASS (...)") are preserved,
    # verdict parentheticals are unwrapped with backtick-aware balanced scanning, and
    # branch names / UI-DEF-N tokens chip cleanly as single whole tokens.
    colon_fn = _extract_js_function(js, "findFirstTopLevelColon")
    assert "260" in colon_fn
    assert "!/\\d/.test" not in colon_fn

    unwrap_fn = _extract_js_function(js, "unwrapVerdictParenthetical")
    assert "NOTE_VERDICT_PAREN_RE.exec(text)" in unwrap_fn
    assert "indexBacktickRuns" in unwrap_fn
    assert "splitTopLevelClauses(inner" in unwrap_fn
    assert "splitTopLevelClauses(trailing" in unwrap_fn

    parse_fn = _extract_js_function(js, "parseTelemetryNoteClauses")
    assert "unwrapVerdictParenthetical(rest)" in parse_fn
    assert "NOTE_VERDICT_SENTENCE_RE.exec(rest)" in parse_fn

    regex_match = re.search(r"const\s+NOTE_TECH_TOKEN_RE\s*=\s*\n?\s*/(.+)/g;", js)
    assert regex_match is not None
    tech_re = re.compile(regex_match.group(1))
    branch_and_def = (
        "Fixed UI-DEF-1 on feat/TKT-0004-declutter-dashboard-density-clamp-walls "
        "and DEF-2 on TKT-0007."
    )
    tokens = tech_re.findall(branch_and_def)
    assert "UI-DEF-1" in tokens
    assert "feat/TKT-0004-declutter-dashboard-density-clamp-walls" in tokens
    assert "DEF-2" in tokens
    assert "TKT-0007" in tokens
    assert "TKT-0004" not in tokens
    assert "DEF-1" not in tokens
