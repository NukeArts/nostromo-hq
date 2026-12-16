"""Deterministic offline tests for .agent-board Markdown previews and Rendered/Raw toggle."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import extract_agent_view_bundle, extract_inline_markdown_bundle


class _StaticAssetParser(HTMLParser):
    """Extract stylesheet links and script sources from index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        attr_map = dict(attrs)
        if (
            lower_tag == "link"
            and (attr_map.get("rel") or "").lower() == "stylesheet"
            and attr_map.get("href")
        ):
            self.stylesheets.append(str(attr_map["href"]))
        elif lower_tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))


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


def _extract_js_function(js_source: str, func_name: str) -> str:
    """Extract a named JS function body via balanced brace scanning."""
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


def test_index_serves_versioned_cache_busted_static_assets_and_no_external_urls(
    tmp_path: Path,
) -> None:
    """Verify index.html serves single v6 CSS/JS assets with no-cache and zero external URLs."""
    client = _make_client(tmp_path)
    resp = client.get("/")

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    assert "https://" not in resp.text
    assert 'href="http' not in resp.text
    assert 'src="http' not in resp.text

    parser = _StaticAssetParser()
    parser.feed(resp.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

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
        assert "http://" not in v_resp.text
        assert "https://" not in v_resp.text


def test_app_js_has_zero_unsafe_dom_sinks_and_implements_dom_markdown_renderer(
    tmp_path: Path,
) -> None:
    """Verify app.js contains zero unsafe HTML/eval sinks and defines all Markdown helpers."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    js = resp.text

    assert js.lstrip().startswith("(() => {")
    assert js.rstrip().endswith("})();")

    forbidden_sinks = (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "DOMParser",
        "new Function",
    )
    for sink in forbidden_sinks:
        assert sink not in js, f"Unsafe DOM/script sink {sink!r} must not appear in app.js"
    assert re.search(r"\beval\s*\(", js) is None, "eval() must not appear in app.js"

    # Required modular Markdown renderer helpers must be defined.
    for fn_name in (
        "normalizeMarkdownInput",
        "getArtifactPreviewMode",
        "renderInlineMarkdown",
        "buildMarkdownTable",
        "buildMarkdownList",
        "parseMarkdownBlocks",
        "renderMarkdownToFragment",
        "createArtifactPreviewElement",
    ):
        fn_body = _extract_js_function(js, fn_name)
        assert fn_body

    # Verify bounded recursion constants and safe DOM node construction.
    assert "MAX_MD_BLOCK_DEPTH" in js
    assert "MAX_MD_INLINE_DEPTH" in js

    inline_fn = extract_inline_markdown_bundle(js, _extract_js_function)
    assert "document.createDocumentFragment()" in inline_fn
    assert "document.createTextNode(" in inline_fn
    assert 'el("code", "md-inline-code"' in inline_fn
    assert 'el("strong")' in inline_fn
    assert 'el("em")' in inline_fn
    # Images remain strictly forbidden; external links are allowlist-gated (http/https only)
    # with target="_blank" & rel="noopener noreferrer", and file:// renders as a <code> chip.
    assert 'createElement("img")' not in inline_fn
    assert 'el("img"' not in inline_fn
    assert "classifyMarkdownLinkUrl(" in inline_fn
    assert 'el("a", "md-link")' in inline_fn
    assert 'linkEl.target = "_blank"' in inline_fn
    assert 'linkEl.rel = "noopener noreferrer"' in inline_fn
    assert 'el("code", "md-inline-code md-file-link")' in inline_fn

    blocks_fn = _extract_js_function(js, "parseMarkdownBlocks")
    assert 'el("pre", "md-code-block")' in blocks_fn
    assert "code.textContent = codeLines.join" in blocks_fn
    assert 'el("hr", "md-hr")' in blocks_fn
    assert 'el("blockquote", "md-blockquote")' in blocks_fn
    assert "el(`h${level}`, `md-h${level}`)" in blocks_fn
    assert 'el("p")' in blocks_fn

    table_fn = _extract_js_function(js, "buildMarkdownTable")
    assert 'el("div", "md-table-wrap")' in table_fn
    assert 'el("table", "md-table")' in table_fn
    assert 'th.scope = "col"' in table_fn
    assert "renderInlineMarkdown(" in table_fn

    list_fn = _extract_js_function(js, "buildMarkdownList")
    assert 'checkbox.type = "checkbox"' in list_fn
    assert "checkbox.disabled = true" in list_fn
    assert "checkbox.tabIndex = -1" in list_fn
    assert '"Completed task"' in list_fn
    assert '"Incomplete task"' in list_fn
    assert "listEl.start = firstItem.start" in list_fn

    root_fn = _extract_js_function(js, "renderMarkdownToFragment")
    assert 'emptyFallback === undefined ? "(Empty file)" : String(emptyFallback)' in root_fn
    assert 'el("p", "md-empty", fallbackText)' in root_fn


def test_rendered_raw_toggle_state_and_zero_network_swap_contract(tmp_path: Path) -> None:
    """Verify per-agent Rendered/Raw toggle state, ARIA attributes, and zero-network swap."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    js = resp.text

    assert "artifactPreviewMode: {}," in js

    mode_fn = _extract_js_function(js, "getArtifactPreviewMode")
    assert 'state.artifactPreviewMode[role] === "raw" ? "raw" : "rendered"' in mode_fn

    preview_fn = _extract_js_function(js, "createArtifactPreviewElement")
    assert "artifact-preview artifact-preview-raw mono" in preview_fn
    assert "artifact-preview artifact-preview-rendered md-preview" in preview_fn
    assert 'setAttribute("data-preview-mode", "raw")' in preview_fn
    assert 'setAttribute("data-preview-mode", "rendered")' in preview_fn
    assert '"(Empty file)"' in preview_fn
    assert "renderMarkdownToFragment(" in preview_fn

    agent_view_fn = extract_agent_view_bundle(js, _extract_js_function)
    assert "artifact-header-actions" in agent_view_fn
    assert "artifact-mode-toggle" in agent_view_fn
    assert "artifact-mode-btn" in agent_view_fn
    assert 'setAttribute("role", "group")' in agent_view_fn
    assert "preview display mode" in agent_view_fn
    assert 'setAttribute("data-preview-mode", "rendered")' in agent_view_fn
    assert 'setAttribute("data-preview-mode", "raw")' in agent_view_fn
    assert 'setAttribute("aria-pressed"' in agent_view_fn
    assert "state.artifactPreviewMode[agent.role] = resolvedMode" in agent_view_fn
    assert "previewNode.replaceWith(nextPreview)" in agent_view_fn
    # Switching Rendered <-> Raw inside renderAgentView must never invoke fetch().
    assert "fetch(" not in agent_view_fn


def test_styles_css_defines_markdown_and_toggle_rules_with_scroll_containment(
    tmp_path: Path,
) -> None:
    """Verify styles.css includes dark-mode Markdown, toggle, focus, and overflow rules."""
    client = _make_client(tmp_path)
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    css = resp.text

    required_selectors = (
        ".artifact-header-actions",
        ".artifact-mode-toggle",
        ".artifact-mode-btn",
        ".artifact-mode-btn:focus-visible",
        ".artifact-mode-btn.is-active",
        ".artifact-preview-raw",
        ".artifact-preview-rendered",
        ".md-preview",
        ".md-preview .md-empty",
        ".md-preview li.md-task-item",
        ".md-preview .md-task-checkbox",
        ".md-preview .md-code-block",
        ".md-preview .md-blockquote",
        ".md-preview .md-hr",
        ".md-preview .md-table-wrap",
        ".md-preview .md-table",
    )
    for selector in required_selectors:
        assert selector in css, f"Expected CSS selector {selector!r} missing from styles.css"

    # Ensure rendered preview prevents page overflow while tables and code blocks scroll internally.
    assert "overflow-x: hidden;" in css
    assert "overflow-x: auto;" in css


def _extract_css_rule_block(css_source: str, selector: str) -> str:
    """Extract the declaration block for an exact standalone CSS selector."""
    pattern = re.compile(rf"(?:\A|\}}\s*){re.escape(selector)}\s*\{{([^}}]*)\}}")
    match = pattern.search(css_source)
    assert match is not None, f"CSS rule {selector!r} not found in styles.css"
    return match.group(1)


def test_markdown_table_css_prevents_column_crushing_and_enables_internal_scroll(
    tmp_path: Path,
) -> None:
    """Verify table headers/cells prevent letter-by-letter crushing and allow internal scroll."""
    client = _make_client(tmp_path)
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    css = resp.text

    table_wrap_block = _extract_css_rule_block(css, ".md-preview .md-table-wrap")
    assert "overflow-x: auto;" in table_wrap_block
    assert "max-width: 100%;" in table_wrap_block

    table_block = _extract_css_rule_block(css, ".md-preview .md-table")
    min_width_match = re.search(r"min-width\s*:\s*(\d+)px\s*;", table_block)
    assert min_width_match is not None and int(min_width_match.group(1)) >= 480

    shared_cells_block = _extract_css_rule_block(
        css, ".md-preview .md-table th,\n.md-preview .md-table td"
    )
    assert "word-break: break-word;" not in shared_cells_block
    assert "overflow-wrap: anywhere;" not in shared_cells_block

    th_block = _extract_css_rule_block(css, ".md-preview .md-table th")
    assert "white-space: nowrap;" in th_block
    assert "overflow-wrap: normal;" in th_block
    assert "word-break: normal;" in th_block

    td_block = _extract_css_rule_block(css, ".md-preview .md-table td")
    assert "word-break: normal;" in td_block
    assert "overflow-wrap: break-word;" in td_block
    td_min_width_match = re.search(r"min-width\s*:\s*(\d+)px\s*;", td_block)
    assert td_min_width_match is not None and int(td_min_width_match.group(1)) >= 50


def test_markdown_table_parser_handles_following_list_and_escaped_backslashes(
    tmp_path: Path,
) -> None:
    """Verify table parser terminates before adjacent list items and handles backslash parity."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    js = resp.text

    table_fn = _extract_js_function(js, "buildMarkdownTable")
    assert "parseMarkdownListItem(line) !== null" in table_fn

    split_fn = _extract_js_function(js, "splitMarkdownTableRow")
    assert 'trimmed[i + 1] === "|"' in split_fn
    assert 'trimmed[end] === "|"' in split_fn
    assert "runLen % 2 === 1" in split_fn
