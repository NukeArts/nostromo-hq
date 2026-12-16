"""Deterministic tests for the R keyboard shortcut and Refresh button tooltip/ARIA contract."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


class _RefreshButtonParser(HTMLParser):
    """Parse HTML to capture #refresh-btn attributes, inner text, and form controls."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refresh_buttons: list[dict[str, str | None]] = []
        self.refresh_button_texts: list[str] = []
        self.form_control_tags: set[str] = set()
        self._in_refresh_button = False
        self._current_text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        attr_map = dict(attrs)
        if lower_tag in {"input", "select", "textarea"}:
            self.form_control_tags.add(lower_tag)
        if lower_tag == "button" and attr_map.get("id") == "refresh-btn":
            self.refresh_buttons.append(attr_map)
            self._in_refresh_button = True
            self._current_text_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_refresh_button:
            self._current_text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "button" and self._in_refresh_button:
            self.refresh_button_texts.append("".join(self._current_text_parts).strip())
            self._in_refresh_button = False
            self._current_text_parts = []


def _make_test_client(tmp_path: Path) -> TestClient:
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


def _extract_js_function_body(js_source: str, func_name: str) -> str:
    """Extract a named top-level/IIFE JS function block using brace matching."""
    match = re.search(
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{", js_source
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

    raise AssertionError(f"Unclosed brace for function {func_name!r} in app.js")


def test_index_refresh_button_tooltip_and_aria_contract(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)
    resp = client.get("/")

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    html = resp.text
    assert "https://" not in html
    assert 'href="http' not in html
    assert 'src="http' not in html

    parser = _RefreshButtonParser()
    parser.feed(html)

    assert len(parser.refresh_buttons) == 1
    btn = parser.refresh_buttons[0]
    assert btn.get("type") == "button"
    assert btn.get("id") == "refresh-btn"
    btn_classes = (btn.get("class") or "").split()
    assert "btn-icon-ghost" in btn_classes
    assert "refresh-icon-btn" in btn_classes
    assert "btn-primary" not in btn_classes
    assert btn.get("aria-label") == "Refresh dashboard"
    assert btn.get("data-tooltip") == "Refresh dashboard (R)"
    assert btn.get("title") is None
    assert btn.get("aria-keyshortcuts") == "r"
    assert parser.refresh_button_texts == ["↻"]
    assert parser.form_control_tags == {"input", "select", "textarea"}


def test_static_app_js_serves_refresh_shortcut_and_guards(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)
    resp = client.get("/static/app.js")

    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    assert "javascript" in resp.headers.get("content-type", "")

    js = resp.text
    assert "https://" not in js
    assert "http://" not in js
    assert js.lstrip().startswith("(() => {")
    assert js.rstrip().endswith("})();")

    is_editable_fn = _extract_js_function_body(js, "isEditableElement")
    assert "node.nodeType === 1" in is_editable_fn
    assert "node.parentElement" in is_editable_fn
    assert 'tagName === "INPUT"' in is_editable_fn
    assert 'tagName === "SELECT"' in is_editable_fn
    assert 'tagName === "TEXTAREA"' in is_editable_fn
    assert 'element.closest("input, select, textarea")' in is_editable_fn
    assert "element.isContentEditable === true" in is_editable_fn

    keydown_fn = _extract_js_function_body(js, "handleGlobalKeydown")
    for required_guard in (
        "event.defaultPrevented",
        "event.isComposing",
        "event.keyCode === 229",
        "event.repeat",
        "event.ctrlKey",
        "event.metaKey",
        "event.altKey",
        'event.key.toLowerCase() !== "r"',
        "isEditableElement(event.target)",
        "isEditableElement(document.activeElement)",
        "!els.refreshBtn",
        "els.refreshBtn.disabled",
        "state.isRefreshing",
    ):
        assert required_guard in keydown_fn

    # preventDefault() must only occur once, after all guards and right before click()
    assert keydown_fn.count("event.preventDefault()") == 1
    assert keydown_fn.count("els.refreshBtn.click()") == 1
    prevent_pos = keydown_fn.index("event.preventDefault()")
    click_pos = keydown_fn.index("els.refreshBtn.click()")
    guard_pos = keydown_fn.index("state.isRefreshing")
    assert guard_pos < prevent_pos < click_pos

    bind_events_fn = _extract_js_function_body(js, "bindEvents")
    assert 'document.addEventListener("keydown", handleGlobalKeydown);' in bind_events_fn


def test_refresh_dashboard_preserves_tooltip_and_aria_attributes(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200

    refresh_fn = _extract_js_function_body(resp.text, "refreshDashboard")
    assert 'els.refreshBtn.classList.add("is-refreshing")' in refresh_fn
    assert 'els.refreshBtn.classList.remove("is-refreshing")' in refresh_fn
    assert "els.refreshBtn.disabled = true" in refresh_fn
    assert "els.refreshBtn.disabled = false" in refresh_fn
    # Must never overwrite inner icon DOM or strip/overwrite title / aria attributes on refreshBtn
    assert "els.refreshBtn.textContent" not in refresh_fn
    assert "els.refreshBtn.removeAttribute" not in refresh_fn
    assert "els.refreshBtn.setAttribute" not in refresh_fn
    assert "els.refreshBtn.title" not in refresh_fn
