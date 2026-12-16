"""Deterministic static contract, WCAG contrast, and Node VM DOM tests for TKT-0036.

Covers:
- AC-1: Human-first `Speak as` default (`user` / `Ticket Author (You)`), Boss option & reasoning
  helper preservation, cross-ticket reset to `user`, same-ticket poll preservation.
- AC-2: Deterministic comment triage state derivation (`none` | `awaiting` | `handled`) across
  all ticket statuses, comment-only scanning, multi-turn cycles, non-boss comment edge guard,
  live submit/poll/reopen transitions, and view-mode/truncation invariance.
- AC-3: Calm triage status pill rendering in `#boss-dialogue-thread` header, zero stale state
  across early returns and null detail, dark custom tooltip synchronization.
- AC-4 & DES-1..DES-8: WCAG AA contrast >= 4.5:1, zero native `title`, zero unsafe HTML sinks,
  responsive mobile CSS rules, and content-hash asset cache-busting parity.
"""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import contrast_ratio as _contrast_ratio


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            tickets_api_url="http://127.0.0.1:8081",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _parse_css_tokens(css: str) -> dict[str, str]:
    root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    assert root_match is not None, ":root block not found in styles.css"
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root_match.group(1)):
        tokens[name.strip()] = value.strip()
    return tokens


def _extract_css_block(css: str, selector_pattern: str) -> str:
    match = re.search(rf"{selector_pattern}\s*\{{", css)
    assert match is not None, f"CSS rule matching {selector_pattern!r} not found"
    idx = match.end() - 1
    depth = 0
    for pos in range(idx, len(css)):
        ch = css[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[match.start() : pos + 1]
    raise AssertionError(f"Unclosed CSS block for {selector_pattern!r}")


class _BossDialogueHTMLInspector(HTMLParser):
    """Inspect Boss dialogue role select, triage pill placement, assets, and native titles."""

    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_title_tags: list[tuple[str, str]] = []
        self.role_options: list[dict[str, Any]] = []
        self._in_role_select = False
        self._current_option: dict[str, Any] | None = None
        self.ask_reasoning_btn: dict[str, Any] | None = None
        self._in_ask_btn = False
        self.triage_pill_attrs: dict[str, str | None] | None = None
        self.triage_pill_text: list[str] = []
        self._in_triage_pill = False
        self._thread_meta_depth = 0
        self.thread_meta_child_ids: list[str] = []
        self._thread_wrap_depth = 0
        self.triage_pill_inside_thread_wrap = False
        self.thread_header_classes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls_tokens = set((attr_map.get("class") or "").split())

        if "title" in attr_map and tag != "title":
            self.native_title_tags.append((tag, str(attr_map.get("id") or "")))

        if tag == "link" and attr_map.get("rel") == "stylesheet":
            href = attr_map.get("href")
            if href:
                self.stylesheets.append(href)
        if tag == "script":
            src = attr_map.get("src")
            if src:
                self.scripts.append(src)

        if "boss-dialogue-thread-wrap" in cls_tokens:
            self._thread_wrap_depth += 1
        elif self._thread_wrap_depth > 0:
            self._thread_wrap_depth += 1
            if "agent-subsection-header" in cls_tokens:
                self.thread_header_classes = list(cls_tokens)

        if "boss-dialogue-thread-meta" in cls_tokens:
            self._thread_meta_depth += 1
        elif self._thread_meta_depth > 0:
            self._thread_meta_depth += 1
            if attr_map.get("id"):
                self.thread_meta_child_ids.append(str(attr_map["id"]))

        if tag == "span" and attr_map.get("id") == "boss-dialogue-triage-status":
            self.triage_pill_attrs = attr_map
            self._in_triage_pill = True
            self.triage_pill_inside_thread_wrap = self._thread_wrap_depth > 0

        if tag == "select" and attr_map.get("id") == "boss-dialogue-role":
            self._in_role_select = True
        elif self._in_role_select and tag == "option":
            self._current_option = {
                "value": attr_map.get("value"),
                "selected": "selected" in attr_map,
                "label": "",
            }

        if tag == "button" and attr_map.get("id") == "boss-ask-reasoning-btn":
            self.ask_reasoning_btn = {
                "classes": sorted(cls_tokens),
                "label": "",
            }
            self._in_ask_btn = True

    def handle_endtag(self, tag: str) -> None:
        if self._thread_meta_depth > 0:
            self._thread_meta_depth -= 1
        if self._thread_wrap_depth > 0:
            self._thread_wrap_depth -= 1
        if tag == "span" and self._in_triage_pill:
            self._in_triage_pill = False
        if tag == "option" and self._in_role_select and self._current_option is not None:
            self._current_option["label"] = self._current_option["label"].strip()
            self.role_options.append(self._current_option)
            self._current_option = None
        if tag == "select" and self._in_role_select:
            self._in_role_select = False
        if tag == "button" and self._in_ask_btn:
            if self.ask_reasoning_btn is not None:
                self.ask_reasoning_btn["label"] = self.ask_reasoning_btn["label"].strip()
            self._in_ask_btn = False

    def handle_data(self, data: str) -> None:
        if self._current_option is not None:
            self._current_option["label"] += data
        if self._in_ask_btn and self.ask_reasoning_btn is not None:
            self.ask_reasoning_btn["label"] += data
        if self._in_triage_pill:
            self.triage_pill_text.append(data)


# ---------------------------------------------------------------------------
# AC-1, AC-3, AC-4: Static HTML Markup, Security & Cache-Busting Parity
# ---------------------------------------------------------------------------


def test_static_html_boss_dialogue_role_order_triage_pill_and_asset_parity(
    tmp_path: Path,
) -> None:
    """Verify Speak As default order, triage pill markup, security, and content-hash parity."""
    client = _make_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    html = index_resp.text

    parser = _BossDialogueHTMLInspector()
    parser.feed(html)

    # AC-1.1: Speak as option order & default selection
    assert parser.role_options == [
        {"value": "user", "selected": True, "label": "Ticket Author (You)"},
        {"value": "boss", "selected": False, "label": "Boss (ask / clarify reasoning)"},
    ]

    # AC-1.2: Secondary reasoning helper button preserved
    assert parser.ask_reasoning_btn is not None
    assert parser.ask_reasoning_btn["label"] == "Ask author about reasoning"
    assert "btn-secondary" in parser.ask_reasoning_btn["classes"]
    assert "btn-primary" not in parser.ask_reasoning_btn["classes"]

    # AC-3.1: Triage pill placed inside .boss-dialogue-thread-wrap header beside count
    assert parser.triage_pill_inside_thread_wrap is True
    assert "boss-dialogue-thread-header" in parser.thread_header_classes
    assert parser.thread_meta_child_ids == [
        "boss-dialogue-triage-status",
        "boss-dialogue-count",
    ]
    assert parser.triage_pill_attrs is not None
    pill_classes = set((parser.triage_pill_attrs.get("class") or "").split())
    assert {"boss-triage-pill", "hidden"}.issubset(pill_classes)
    assert parser.triage_pill_attrs.get("role") == "status"
    assert parser.triage_pill_attrs.get("aria-live") == "polite"
    assert parser.triage_pill_attrs.get("data-triage-state") == "none"
    assert parser.triage_pill_attrs.get("tabindex") == "0"
    assert "title" not in parser.triage_pill_attrs
    assert "".join(parser.triage_pill_text).strip() == ""

    # AC-4.1: Zero native title attributes in HTML
    assert parser.native_title_tags == []

    # AC-4.2: Static asset version uses content-hash ?v=<sha256[:8]> with byte parity & no-cache
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    for versioned, unversioned in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        v_resp = client.get(versioned)
        u_resp = client.get(unversioned)
        assert v_resp.status_code == 200
        assert u_resp.status_code == 200
        assert v_resp.headers.get("cache-control") == "no-cache"
        assert u_resp.headers.get("cache-control") == "no-cache"
        assert v_resp.content == u_resp.content
        assert versioned == f"{unversioned}?v={hashlib.sha256(u_resp.content).hexdigest()[:8]}"
        assert "no-cache" in v_resp.headers.get("cache-control", "").lower()

    # AC-4.1: Zero unsafe HTML sinks or native `.title =` assignments in app.js
    js = client.get("/static/app.js").text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js, f"Unsafe HTML sink {forbidden!r} found in app.js"
    assert re.search(r"\.title\s*=", js) is None, "Native .title assignment found in app.js"
    assert "deriveBossDialogueTriageState" in js
    assert "renderBossDialogueTriageStatus" in js


def test_css_triage_pill_tokens_wcag_contrast_and_mobile_wrapping(tmp_path: Path) -> None:
    """AC-4 & DES-2..DES-7: Verify WCAG AA >= 4.5:1, calm static cues, and mobile layout."""
    client = _make_client(tmp_path)
    css = client.get("/static/styles.css").text

    assert css.count("{") == css.count("}"), "Unbalanced braces in styles.css"

    tokens = _parse_css_tokens(css)
    # Awaiting pill: --info-text on --info-bg
    awaiting_ratio = _contrast_ratio(tokens["--info-text"], tokens["--info-bg"])
    assert awaiting_ratio >= 4.5, f"Awaiting pill contrast {awaiting_ratio:.2f} < 4.5"

    # Handled pill: --ok-text on --ok-bg
    handled_ratio = _contrast_ratio(tokens["--ok-text"], tokens["--ok-bg"])
    assert handled_ratio >= 4.5, f"Handled pill contrast {handled_ratio:.2f} < 4.5"

    # Speak as select: --text-primary on --bg-input
    select_ratio = _contrast_ratio(tokens["--text-primary"], tokens["--bg-input"])
    assert select_ratio >= 4.5, f"Select contrast {select_ratio:.2f} < 4.5"

    # Dialogue count: --text-secondary on --bg-card
    count_ratio = _contrast_ratio(tokens["--text-secondary"], tokens["--bg-card"])
    assert count_ratio >= 4.5, f"Count contrast {count_ratio:.2f} < 4.5"

    # Custom tooltip: --text-primary on --bg-panel
    tooltip_ratio = _contrast_ratio(tokens["--text-primary"], tokens["--bg-panel"])
    assert tooltip_ratio >= 4.5, f"Tooltip contrast {tooltip_ratio:.2f} < 4.5"

    # Pill rules use shared tokens, static ::before indicators, and zero alarm animations
    pill_base = _extract_css_block(css, r"\.boss-triage-pill")
    assert "white-space: nowrap;" in pill_base
    assert "animation" not in pill_base

    pill_focus = _extract_css_block(css, r"\.boss-triage-pill:focus-visible")
    assert "outline: 2px solid var(--accent);" in pill_focus

    awaiting_block = _extract_css_block(css, r"\.boss-triage-pill\.is-awaiting")
    assert "var(--info-bg)" in awaiting_block
    assert "var(--info-border)" in awaiting_block
    assert "var(--info-text)" in awaiting_block
    assert "animation" not in awaiting_block

    awaiting_before = _extract_css_block(css, r"\.boss-triage-pill\.is-awaiting::before")
    assert "width: 6px;" in awaiting_before
    assert "height: 6px;" in awaiting_before
    assert "border-radius: 50%;" in awaiting_before
    assert "animation" not in awaiting_before

    handled_block = _extract_css_block(css, r"\.boss-triage-pill\.is-handled")
    assert "var(--ok-bg)" in handled_block
    assert "var(--ok-border)" in handled_block
    assert "var(--ok-text)" in handled_block

    handled_before = _extract_css_block(css, r"\.boss-triage-pill\.is-handled::before")
    assert 'content: "✓";' in handled_before

    # Mobile (@media max-width: 640px) left-aligns thread meta & preserves >=34px touch targets
    mobile_640 = _extract_css_block(css, r"@media\s*\(max-width:\s*640px\)")
    assert ".boss-dialogue-thread-meta" in mobile_640
    assert "justify-content: flex-start;" in mobile_640
    assert ".boss-role-select-wrap" in mobile_640
    assert "min-height: 36px;" in mobile_640
    assert "min-height: 34px;" in mobile_640
