"""QA GÖDEL Check adversarial regression tests for the R dashboard refresh shortcut."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings


def _extract_js_function_body(js_source: str, func_name: str) -> str:
    """Extract a named JS function block using brace matching."""
    return _extract_brace_block(
        js_source,
        rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\([^)]*\)\s*\{{",
    )


class _FullDomAuditParser(HTMLParser):
    """Audit all IDs, form controls, shortcut attributes, and asset links in index.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_ids: list[str] = []
        self.form_control_ids: dict[str, set[str]] = {
            "input": set(),
            "select": set(),
            "textarea": set(),
        }
        self.aria_keyshortcuts: list[tuple[str | None, str | None]] = []
        self.accesskeys: list[tuple[str | None, str | None]] = []
        self.contenteditable_nodes: list[tuple[str | None, str | None]] = []
        self.script_srcs: list[str] = []
        self.stylesheet_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        attr_map = dict(attrs)
        elem_id = attr_map.get("id")
        if elem_id is not None:
            self.all_ids.append(elem_id)
        if lower_tag in self.form_control_ids and elem_id:
            self.form_control_ids[lower_tag].add(elem_id)
        if "aria-keyshortcuts" in attr_map:
            self.aria_keyshortcuts.append((elem_id, attr_map.get("aria-keyshortcuts")))
        if "accesskey" in attr_map:
            self.accesskeys.append((elem_id, attr_map.get("accesskey")))
        if "contenteditable" in attr_map:
            self.contenteditable_nodes.append((elem_id, attr_map.get("contenteditable")))
        if lower_tag == "script" and attr_map.get("src"):
            self.script_srcs.append(str(attr_map["src"]))
        if (
            lower_tag == "link"
            and (attr_map.get("rel") or "").lower() == "stylesheet"
            and attr_map.get("href")
        ):
            self.stylesheet_hrefs.append(str(attr_map["href"]))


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


def _extract_brace_block(js_source: str, pattern: str) -> str:
    """Extract a JS block starting at a regex match whose match ends with '{'."""
    match = re.search(pattern, js_source)
    assert match is not None, f"Block pattern {pattern!r} not found"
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

    raise AssertionError(f"Unclosed brace block for pattern {pattern!r}")


def test_html_unique_ids_complete_form_inventory_and_no_shortcut_collisions(
    tmp_path: Path,
) -> None:
    """Audit full DOM IDs, every form control, and shortcut uniqueness in index.html."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200

    parser = _FullDomAuditParser()
    parser.feed(resp.text)

    # Every DOM ID must be unique so getElementById("refresh-btn") is deterministic.
    duplicates = {elem_id for elem_id in parser.all_ids if parser.all_ids.count(elem_id) > 1}
    assert duplicates == set(), f"Duplicate element IDs found in index.html: {duplicates}"

    # Known dashboard form controls across Header, Overview, Boss, Design Studio, and Uber Agent.
    assert parser.form_control_ids["input"] == {
        "overview-autopilot-switch",
        "boss-autopilot-switch",
        "ds-pragmatic-restyle-switch",
        "ds-vibe-input",
        "ds-concept-prompt-input",
        "ds-url-input",
        "ds-ref-file-input",
        "ds-chat-input",
        "ds-custom-restyle-switch",
        "uber-agent-file-input",
        "deps-search-input",
        "ig-sheets-search",
    }
    assert parser.form_control_ids["select"] == {
        "refresh-interval",
        "filter-project",
        "filter-role",
        "filter-crew",
        "filter-status",
        "boss-dialogue-role",
        "deps-project-select",
    }
    assert parser.form_control_ids["textarea"] == {
        "boss-dialogue-input",
        "ds-brand-edit-textarea",
        "uber-agent-input",
    }

    # Only #refresh-btn and #uber-agent-toggle-btn declare aria-keyshortcuts; zero collisions.
    assert parser.aria_keyshortcuts == [
        ("refresh-btn", "r"),
        ("uber-agent-toggle-btn", "Control+Shift+K Alt+A"),
    ]
    assert parser.accesskeys == []
    assert parser.contenteditable_nodes == []


def test_keydown_guard_ordering_early_returns_and_non_blocking_invariants(
    tmp_path: Path,
) -> None:
    """Prove every guard strictly precedes preventDefault() and contenteditable=false is safe."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    js = resp.text

    is_editable_fn = _extract_js_function_body(js, "isEditableElement")
    # Must handle null/non-object nodes and Text nodes via parentElement safely.
    assert '!node || typeof node !== "object"' in is_editable_fn
    assert "node.nodeType === 1 ? node : node.parentElement" in is_editable_fn
    assert "!element || element.nodeType !== 1" in is_editable_fn
    # Must use strict isContentEditable === true (never raw attribute presence checks that
    # would erroneously block contenteditable="false").
    assert "element.isContentEditable === true" in is_editable_fn
    assert "getAttribute" not in is_editable_fn
    assert "hasAttribute" not in is_editable_fn
    assert "[contenteditable" not in is_editable_fn.lower()

    keydown_fn = _extract_js_function_body(js, "handleGlobalKeydown")
    prevent_pos = keydown_fn.index("event.preventDefault()")
    click_pos = keydown_fn.index("els.refreshBtn.click()")
    assert prevent_pos < click_pos

    # Every single guard must appear strictly BEFORE event.preventDefault().
    ordered_guards = [
        "!event",
        "event.defaultPrevented",
        "event.isComposing",
        "event.keyCode === 229",
        "event.repeat",
        "event.ctrlKey",
        "event.metaKey",
        "event.altKey",
        'typeof event.key !== "string"',
        'event.key.toLowerCase() !== "r"',
        "isEditableElement(event.target)",
        "isEditableElement(document.activeElement)",
        "!els.refreshBtn",
        "els.refreshBtn.disabled",
        "state.isRefreshing",
    ]
    for guard in ordered_guards:
        pos = keydown_fn.find(guard)
        assert pos != -1, f"Missing guard {guard!r} in handleGlobalKeydown"
        assert pos < prevent_pos, f"Guard {guard!r} appeared after event.preventDefault()"

    # All 4 guard phases must terminate with early returns prior to preventDefault().
    prefix_before_prevent = keydown_fn[:prevent_pos]
    assert len(re.findall(r"\breturn;", prefix_before_prevent)) >= 4

    # Must NOT block shiftKey (Shift+R / CapsLock R must work) and must NOT stop propagation.
    assert "shiftKey" not in keydown_fn
    assert "stopPropagation" not in keydown_fn
    assert "stopImmediatePropagation" not in keydown_fn


def test_keydown_listener_coexistence_with_tab_keyboard_navigation(tmp_path: Path) -> None:
    """Verify keydown listeners in app.js do not conflict between tab navigation and R shortcut."""
    client = _make_client(tmp_path)
    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    js = resp.text

    keydown_registrations = re.findall(r'addEventListener\(\s*["\']keydown["\']', js)
    # 1) global R/Esc/Uber shortcut, 2) top-level tab nav, 3) agent switcher nav, 4) workspace card,
    # 5) Uber Agent composer Enter/Shift+Enter, 6) Design Studio ref dropzone Enter/Space.
    # 7) report modal Esc/focus-trap (registered only while a modal is open),
    # 8) Overview Inspect All modal Esc/Tab trap (TKT-0265),
    # 9) Design Studio visual concept prompt Enter key (TKT-0343).
    assert len(keydown_registrations) == 9

    bind_events_fn = _extract_js_function_body(js, "bindEvents")
    assert 'document.addEventListener("keydown", handleGlobalKeydown);' in bind_events_fn

    tab_events_fn = _extract_js_function_body(js, "bindTabAndHeaderEvents")
    tab_keydown_block = _extract_brace_block(
        tab_events_fn, r'btn\.addEventListener\(\s*"keydown"\s*,\s*\(event\)\s*=>\s*\{'
    )
    for nav_key in ("ArrowRight", "ArrowLeft", "Home", "End"):
        assert f'event.key === "{nav_key}"' in tab_keydown_block
    # Tab navigation handler must only call preventDefault inside `if (nextIdx !== null)`.
    assert tab_keydown_block.count("event.preventDefault()") == 1
    assert tab_keydown_block.index("if (nextIdx !== null)") < tab_keydown_block.index(
        "event.preventDefault()"
    )
    assert "stopPropagation" not in tab_keydown_block


def test_refresh_dashboard_finally_recovery_and_versioned_static_cache_parity(
    tmp_path: Path,
) -> None:
    """Verify failure recovery in finally block and no-cache parity for versioned static URLs."""
    client = _make_client(tmp_path)
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert index_resp.headers.get("cache-control") == "no-cache"

    parser = _FullDomAuditParser()
    parser.feed(index_resp.text)
    assert len(parser.script_srcs) == 1
    assert len(parser.stylesheet_hrefs) == 1

    for asset_url, bare_url in (
        (parser.script_srcs[0], "/static/app.js"),
        (parser.stylesheet_hrefs[0], "/static/styles.css"),
    ):
        assert asset_url.startswith("/static/"), f"Unexpected non-local asset URL: {asset_url}"
        versioned = client.get(asset_url)
        unversioned = client.get(bare_url)
        assert versioned.status_code == 200
        assert unversioned.status_code == 200
        assert versioned.headers.get("cache-control") == "no-cache"
        assert unversioned.headers.get("cache-control") == "no-cache"
        assert versioned.content == unversioned.content
        assert "http://" not in versioned.text
        assert "https://" not in versioned.text

    js = client.get("/static/app.js").text
    refresh_fn = _extract_js_function_body(js, "refreshDashboard")
    finally_block = _extract_brace_block(refresh_fn, r"\bfinally\s*\{")
    assert "state.isRefreshing = false;" in finally_block
    assert "els.refreshBtn.disabled = false;" in finally_block
    assert 'els.refreshBtn.classList.remove("is-refreshing");' in finally_block
    assert "els.refreshBtn.textContent" not in refresh_fn

    # Nowhere in the entire app.js may refreshBtn's title or aria-keyshortcuts be modified/removed.
    assert re.search(r"els\.refreshBtn\.(?:setAttribute|removeAttribute|title)\b", js) is None
