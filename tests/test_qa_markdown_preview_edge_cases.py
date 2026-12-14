"""QA GÖDEL Check adversarial regression tests for .agent-board Markdown previews (TKT-0003)."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle


def _make_client(tmp_path: Path, workspace_dir: Path | None = None) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=workspace_dir or tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
        )
    )
    return TestClient(app)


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


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6, f"Expected 6-digit hex color, got {hex_color!r}"
    return (
        int(cleaned[0:2], 16),
        int(cleaned[2:4], 16),
        int(cleaned[4:6], 16),
    )


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(val: int) -> float:
        srgb = val / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(fg_hex))
    l2 = _relative_luminance(_hex_to_rgb(bg_hex))
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def test_markdown_renderer_zero_extended_xss_sinks_and_scoped_to_agent_board_only(
    tmp_path: Path,
) -> None:
    """Audit app.js for extended XSS/DOM sinks and verify renderer stays strictly scoped."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    # Extended XSS / DOM / script execution sink audit across the entire frontend bundle.
    extended_forbidden = (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "document.writeln",
        "DOMParser",
        "createContextualFragment",
        "srcdoc",
        "new Function",
        "javascript:",
    )
    for sink in extended_forbidden:
        assert sink not in js, f"Forbidden XSS sink {sink!r} detected in app.js"
    assert re.search(r'setAttribute\s*\(\s*["\'](?:on\w+|href|src)["\']', js) is None

    # Verify the Markdown renderer never constructs executable/image elements, and only
    # renderInlineMarkdown builds allowlist-gated external <a> links (TKT-0011).
    md_helpers = (
        "renderInlineMarkdown",
        "buildMarkdownTable",
        "buildMarkdownList",
        "parseMarkdownBlocks",
        "renderMarkdownToFragment",
        "createArtifactPreviewElement",
    )
    md_source = "\n".join(_extract_js_function(js, name) for name in md_helpers)
    for dangerous_tag in ("script", "img", "svg", "iframe", "object", "embed", "style"):
        assert (
            re.search(
                rf'(?:createElement|el)\s*\(\s*["\']{dangerous_tag}["\']',
                md_source,
            )
            is None
        ), f"Markdown renderer must never construct <{dangerous_tag}>"
    for non_link_helper in md_helpers[1:]:
        helper_src = _extract_js_function(js, non_link_helper)
        assert re.search(r'(?:createElement|el)\s*\(\s*["\']a["\']', helper_src) is None
    inline_src = _extract_js_function(js, "renderInlineMarkdown")
    assert "classifyMarkdownLinkUrl(" in inline_src
    assert 'linkEl.target = "_blank"' in inline_src
    assert 'linkEl.rel = "noopener noreferrer"' in inline_src

    # Scope boundary: Markdown rendering is invoked only at the 8 authorized call sites.
    root_calls = re.findall(r"\brenderMarkdownToFragment\s*\(", js)
    assert len(root_calls) == 10  # 1 definition + 9 authorized call sites
    for authorized_caller in (
        "createArtifactPreviewElement",
        "applyClampToMarkdownElement",
        "createClampableMarkdown",
        "renderBossComposerPreview",
        "populateStructuredTelemetryNote",
        "buildUberMessageNode",
        "renderUberLiveTurnInPlace",
        "renderDesignStudioStep4",
    ):
        assert "renderMarkdownToFragment(" in _extract_js_function(js, authorized_caller)

    preview_calls = re.findall(r"\bcreateArtifactPreviewElement\s*\(", js)
    assert len(preview_calls) == 3  # 1 definition + 2 calls inside renderAgentView
    agent_view_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert len(re.findall(r"\bcreateArtifactPreviewElement\s*\(", agent_view_fn)) == 2


def test_markdown_renderer_recursion_bounds_unclosed_fence_eof_and_crlf_normalization(
    tmp_path: Path,
) -> None:
    """Verify bounded recursion, linear delimiter scanning, CRLF normalization, and EOF fences."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    block_depth_match = re.search(r"const\s+MAX_MD_BLOCK_DEPTH\s*=\s*(\d+)\s*;", js)
    inline_depth_match = re.search(r"const\s+MAX_MD_INLINE_DEPTH\s*=\s*(\d+)\s*;", js)
    assert block_depth_match is not None and 1 <= int(block_depth_match.group(1)) <= 20
    assert inline_depth_match is not None and 1 <= int(inline_depth_match.group(1)) <= 10

    norm_fn = _extract_js_function(js, "normalizeMarkdownInput")
    assert "markdownText === null || markdownText === undefined" in norm_fn
    assert r'.replace(/\r\n?/g, "\n")' in norm_fn

    inline_fn = _extract_js_function(js, "renderInlineMarkdown")
    assert "if (depth >= MAX_MD_INLINE_DEPTH)" in inline_fn
    assert "document.createTextNode(text)" in inline_fn
    # Linear-time guards preventing quadratic rescanning on unmatched delimiter floods.
    assert "indexBacktickRuns(" in inline_fn
    assert "findNextBacktickRun(" in inline_fn
    assert "boldUnavailable = true" in inline_fn
    assert "italicUnavailable = true" in inline_fn

    blocks_fn = _extract_js_function(js, "parseMarkdownBlocks")
    assert "depth < MAX_MD_BLOCK_DEPTH" in blocks_fn
    # Unclosed fenced code block flushes cleanly at EOF via while (i < lines.length).
    assert "while (i < lines.length)" in blocks_fn
    assert 'pre.setAttribute("data-lang", langToken)' in blocks_fn
    assert 'code.textContent = codeLines.join("\\n")' in blocks_fn

    list_fn = _extract_js_function(js, "buildMarkdownList")
    assert "depth < MAX_MD_BLOCK_DEPTH" in list_fn


def test_markdown_table_inline_and_hr_boundary_invariants(tmp_path: Path) -> None:
    """Verify table alignment/padding/escaped-pipe logic and non-italicization of snake_case."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    split_fn = _extract_js_function(js, "splitMarkdownTableRow")
    assert 'trimmed[i + 1] === "|"' in split_fn
    assert "slashCount % 2 === 0" in split_fn

    align_fn = _extract_js_function(js, "parseMarkdownTableAlignments")
    assert 'alignments.push("center")' in align_fn
    assert 'alignments.push("right")' in align_fn
    assert 'alignments.push("left")' in align_fn

    table_fn = _extract_js_function(js, "buildMarkdownTable")
    assert "Math.max(headerCells.length, alignments.length)" in table_fn
    assert 'c < row.length ? row[c] : ""' in table_fn
    assert 'th.scope = "col"' in table_fn

    # Underscores must never trigger italicization (protects snake_case like memory_used_percent).
    inline_fn = _extract_js_function(js, "renderInlineMarkdown")
    assert 'ch === "_"' not in inline_fn
    assert "MD_CLOSING_PUNCT_RE.test(nextChar)" in inline_fn

    # Verify HR regex cannot misclassify GFM pipe separator rows.
    hr_match = re.search(r"const\s+MD_HR_RE\s*=\s*/([^/]+)/;", js)
    assert hr_match is not None
    hr_pattern = re.compile(hr_match.group(1))
    assert hr_pattern.match("---") is not None
    assert hr_pattern.match("***") is not None
    assert hr_pattern.match("___") is not None
    assert hr_pattern.match("| --- | --- |") is None
    assert hr_pattern.match("| :--- | ---: |") is None


def test_artifact_error_empty_and_truncated_fence_payloads_and_refresh_persistence(
    tmp_path: Path,
) -> None:
    """Verify real API payloads for truncated/empty/symlink-error docs and client state guards."""
    ws = tmp_path / "workspace"
    board_a = ws / "proj-a" / ".agent-board"
    board_a.mkdir(parents=True)

    # Truncated SPEC.md (>160 lines) ending inside an unclosed fenced code block.
    lines = ["# Truncated Spec", "", "```python"] + [f"x_{i} = {i}" for i in range(180)] + ["```"]
    (board_a / "SPEC.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Whitespace-only QA_REPORT.md.
    (board_a / "QA_REPORT.md").write_text("  \r\n\t \n", encoding="utf-8")

    # Symlink escaping .agent-board to trigger activeArtifact.error.
    board_b = ws / "proj-b" / ".agent-board"
    board_b.mkdir(parents=True)
    outside = tmp_path / "secret.md"
    outside.write_text("# Secret\n", encoding="utf-8")
    (board_b / "QA_REPORT.md").symlink_to(outside)

    client = _make_client(tmp_path, workspace_dir=ws)
    resp = client.get("/api/dashboard")
    assert resp.status_code == 200
    agents = {a["role"]: a for a in resp.json()["agents"]["agents"]}

    boss_artifacts = {item["project"]: item for item in agents["boss"]["artifacts"]}
    assert boss_artifacts["proj-a"]["truncated"] is True
    assert "```python" in boss_artifacts["proj-a"]["preview"]
    assert boss_artifacts["proj-a"]["preview"].count("```") == 1  # unclosed at truncation EOF

    qa_artifacts = {item["project"]: item for item in agents["qa"]["artifacts"]}
    assert qa_artifacts["proj-a"]["error"] is None
    assert qa_artifacts["proj-a"]["preview"].strip() == ""
    assert qa_artifacts["proj-b"]["error"] is not None

    # Verify JS contract: toggle suppressed on error, idempotent swap, and refresh preserves mode.
    js = client.get("/static/app.js").text
    agent_view_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert "if (activeArtifact && !activeArtifact.error)" in agent_view_fn
    assert 'previewNode.getAttribute("data-preview-mode") !== resolvedMode' in agent_view_fn
    assert "state.artifactPreviewMode[agent.role] = resolvedMode" in agent_view_fn

    refresh_fn = _extract_js_function(js, "refreshDashboard")
    assert "artifactPreviewMode" not in refresh_fn


def test_task_checkboxes_read_only_and_markdown_css_tokens_pass_wcag_aa(tmp_path: Path) -> None:
    """Verify task checkboxes stay disabled/unfocusable and Markdown CSS colors meet WCAG AA."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    css = client.get("/static/styles.css").text

    # Disabled checkboxes with tabIndex=-1 cannot be mutated or capture focus from the R shortcut.
    list_fn = _extract_js_function(js, "buildMarkdownList")
    assert "checkbox.disabled = true" in list_fn
    assert "checkbox.tabIndex = -1" in list_fn

    # Extract CSS custom property hex palette from :root.
    palette: dict[str, str] = {}
    for var_name, hex_val in re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        palette[var_name] = hex_val

    required_pairs = [
        ("active toggle button", "#ffffff", palette["--accent-strong"]),
        ("inactive toggle button", palette["--text-secondary"], palette["--bg-input"]),
        ("markdown body / headings", palette["--text-primary"], palette["--bg-input"]),
        ("markdown h4-h6 / empty", palette["--text-secondary"], palette["--bg-input"]),
        ("inline code pill", palette["--info-text"], palette["--bg-card"]),
        ("fenced code block", palette["--text-primary"], palette["--bg-canvas"]),
        ("blockquote text", palette["--text-secondary"], "#131d2b"),
        ("table header", palette["--text-primary"], palette["--bg-card"]),
        ("table striped row", palette["--text-primary"], "#121b28"),
    ]
    for label, fg_hex, bg_hex in required_pairs:
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, (
            f"WCAG AA contrast failure for {label} ({fg_hex} on {bg_hex}): {ratio:.2f}:1 < 4.5:1"
        )


def test_markdown_table_css_cycle2_scroll_containment_and_no_column_crushing_regression(
    tmp_path: Path,
) -> None:
    """Verify DEF-1 fix cannot silently regress via inherited or later CSS table overrides."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    # Collect every CSS rule block whose selector targets .md-table, .md-table th, or .md-table td.
    rule_pattern = re.compile(r"([^{}]+)\{([^{}]*)\}")
    table_wrap_decls: list[str] = []
    table_decls: list[str] = []
    th_decls: list[str] = []
    td_decls: list[str] = []
    all_table_cell_decls: list[str] = []

    for raw_selector, decls in rule_pattern.findall(css):
        selectors = [s.strip() for s in raw_selector.split(",")]
        for sel in selectors:
            if sel.endswith(".md-table-wrap"):
                table_wrap_decls.append(decls)
            elif sel.endswith(".md-table"):
                table_decls.append(decls)
            if re.search(r"\.md-table\s+th\b", sel):
                th_decls.append(decls)
                all_table_cell_decls.append(decls)
            if re.search(r"\.md-table\s+td\b", sel):
                td_decls.append(decls)
                all_table_cell_decls.append(decls)

    assert table_wrap_decls and table_decls and th_decls and td_decls

    joined_wrap = "\n".join(table_wrap_decls)
    assert "overflow-x: auto;" in joined_wrap
    assert "max-width: 100%;" in joined_wrap

    joined_table = "\n".join(table_decls)
    assert "width: 100%;" in joined_table
    min_table_w = re.search(r"min-width\s*:\s*(\d+)px\s*;", joined_table)
    assert min_table_w is not None and int(min_table_w.group(1)) >= 480

    # Ensure NO rule targeting .md-table th/td re-introduces column-crushing wrapping modes.
    for decls in all_table_cell_decls:
        assert "word-break: break-word;" not in decls
        assert "overflow-wrap: anywhere;" not in decls

    joined_th = "\n".join(th_decls)
    assert "white-space: nowrap;" in joined_th
    assert "overflow-wrap: normal;" in joined_th
    assert "word-break: normal;" in joined_th

    joined_td = "\n".join(td_decls)
    assert "word-break: normal;" in joined_td
    assert "overflow-wrap: break-word;" in joined_td
    min_td_w = re.search(r"min-width\s*:\s*(\d+)px\s*;", joined_td)
    assert min_td_w is not None and int(min_td_w.group(1)) >= 50


def test_markdown_table_parser_cycle2_backslash_parity_and_adjacent_list_guards(
    tmp_path: Path,
) -> None:
    """Verify linear backslash-run parity splitting and adjacent-list termination boundaries."""
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    split_fn = _extract_js_function(js, "splitMarkdownTableRow")
    # Linear single-pass backslash-run scan without quadratic rescanning.
    assert 'while (end < trimmed.length && trimmed[end] === "\\\\")' in split_fn
    assert "Math.floor(runLen / 2)" in split_fn
    assert "runLen % 2 === 1" in split_fn
    # Non-pipe backslash runs must be preserved verbatim.
    assert "trimmed.slice(i, end)" in split_fn
    assert "i = end + 1;" in split_fn
    assert "i = end;" in split_fn

    table_fn = _extract_js_function(js, "buildMarkdownTable")
    assert "parseMarkdownListItem(line) !== null" in table_fn

    # Verify list regexes require whitespace after marker so negative numbers (-5 | 10) and
    # pipe-bordered list-like cells (| - dash | 1. num |) remain inside tables.
    ul_match = re.search(r"const\s+MD_UL_ITEM_RE\s*=\s*/([^/]+)/;", js)
    ol_match = re.search(r"const\s+MD_OL_ITEM_RE\s*=\s*/([^/]+)/;", js)
    assert ul_match is not None and ol_match is not None
    ul_re = re.compile(ul_match.group(1))
    ol_re = re.compile(ol_match.group(1))

    assert ul_re.match("- Bullet with | pipe") is not None
    assert ul_re.match("  - Nested bullet | pipe") is not None
    assert ul_re.match("- [x] Task | pipe") is not None
    assert ul_re.match("| - dash inside pipe | 1. num |") is None
    assert ul_re.match("-5 | 10") is None

    assert ol_re.match("1. Ordered | pipe") is not None
    assert ol_re.match("| 1. num inside pipe | ok |") is None
    assert ol_re.match("1.5 | 2.0") is None
