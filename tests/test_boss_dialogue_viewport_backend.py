"""Deterministic unit tests for TKT-0054: Compact Fixed-Height Boss Chat Viewport & Modal."""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    materialized_index_html_path,
    materialized_styles_css_path,
)
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import find_node_binary as _find_node_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = materialized_app_js_path()
INDEX_HTML_PATH = materialized_index_html_path()
STYLES_CSS_PATH = materialized_styles_css_path()


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            repo_dir=tmp_path / "repo",
            proc_uptime_path=tmp_path / "proc_uptime",
            allow_insecure_bind=True,
        )
    )
    return TestClient(app)


def _run_node_harness(script: str) -> dict:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not available")
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    )
    return json.loads(proc.stdout)


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"Expected CSS rule block for {selector!r}"
    return "\n".join(matches)


class _BossViewportDomParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str, set[str]]] = []
        self.elements_by_id: dict[str, tuple[str, dict[str, str | None], list[str]]] = {}
        self.id_order: list[str] = []
        self.native_title_tags: list[tuple[str, str | None]] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        el_id = attr_map.get("id") or ""
        cls_tokens = set((attr_map.get("class") or "").split())

        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.native_title_tags.append((tag, el_id or None))

        ancestor_markers = [
            f"#{aid}" if aid else f".{'.'.join(sorted(acls))}" for _, aid, acls in self.stack
        ]
        if el_id:
            self.elements_by_id[el_id] = (tag, attr_map, ancestor_markers)
            self.id_order.append(el_id)

        self.stack.append((tag, el_id, cls_tokens))

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                break


def test_index_html_bounded_viewport_docked_composer_and_modal_structure(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4: Verify DOM nesting, docked composer order, Expand modal, and safety."""
    client = _make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"

    parser = _BossViewportDomParser()
    parser.feed(resp.text)

    # Zero native HTML title attributes
    assert parser.native_title_tags == []

    # Dynamic content-hash cache busting preserved
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])

    # Viewport wraps disclosure bar & thread inside .boss-dialogue-chat-shell
    vp_tag, vp_attrs, vp_ancestors = parser.elements_by_id["boss-dialogue-viewport"]
    assert vp_tag == "div"
    assert "boss-dialogue-viewport" in (vp_attrs.get("class") or "").split()
    assert any("boss-dialogue-chat-shell" in m for m in vp_ancestors)

    disc_tag, _, disc_ancestors = parser.elements_by_id["boss-dialogue-disclosure-bar"]
    assert disc_tag == "div"
    assert "#boss-dialogue-viewport" in disc_ancestors

    thread_tag, _, thread_ancestors = parser.elements_by_id["boss-dialogue-thread"]
    assert thread_tag == "ol"
    assert "#boss-dialogue-viewport" in thread_ancestors

    # Floating jump-to-latest pill sits inside .boss-dialogue-chat-shell (not inside scrolling vp)
    jump_tag, jump_attrs, jump_ancestors = parser.elements_by_id["boss-dialogue-jump-latest"]
    assert jump_tag == "button"
    assert "hidden" in (jump_attrs.get("class") or "").split()
    assert any("boss-dialogue-chat-shell" in m for m in jump_ancestors)
    assert "#boss-dialogue-viewport" not in jump_ancestors

    # Expand button in dialogue header with custom tooltip + aria-label
    exp_tag, exp_attrs, exp_ancestors = parser.elements_by_id["boss-dialogue-expand-btn"]
    assert exp_tag == "button"
    assert exp_attrs.get("type") == "button"
    assert exp_attrs.get("aria-label")
    assert exp_attrs.get("data-tooltip")
    assert "title" not in exp_attrs
    assert any("boss-dialogue-thread-header" in m for m in exp_ancestors)

    # Composer is docked directly after the chat viewport & jump-latest pill
    assert parser.id_order.index("boss-dialogue-viewport") < parser.id_order.index(
        "boss-dialogue-form"
    )
    assert parser.id_order.index("boss-dialogue-jump-latest") < parser.id_order.index(
        "boss-dialogue-form"
    )

    # Expand deep-reading modal structure & accessibility attributes
    bd_tag, bd_attrs, _ = parser.elements_by_id["boss-dialogue-modal-backdrop"]
    assert bd_tag == "div"
    assert "hidden" in (bd_attrs.get("class") or "").split()
    assert bd_attrs.get("aria-hidden") == "true"

    modal_tag, modal_attrs, modal_ancestors = parser.elements_by_id["boss-dialogue-modal"]
    assert modal_tag == "div"
    assert modal_attrs.get("role") == "dialog"
    assert modal_attrs.get("aria-modal") == "true"
    assert modal_attrs.get("aria-labelledby") == "boss-dialogue-modal-title"
    assert "#boss-dialogue-modal-backdrop" in modal_ancestors

    for required_modal_id in (
        "boss-dialogue-modal-key",
        "boss-dialogue-modal-title",
        "boss-dialogue-modal-mode-chat",
        "boss-dialogue-modal-mode-all",
        "boss-dialogue-modal-count",
        "boss-dialogue-modal-close",
        "boss-dialogue-modal-body",
        "boss-dialogue-modal-thread",
    ):
        assert required_modal_id in parser.elements_by_id
        assert "#boss-dialogue-modal" in parser.elements_by_id[required_modal_id][2]

    # Security: zero innerHTML / outerHTML / insertAdjacentHTML in app.js
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    assert "innerHTML" not in app_js
    assert "outerHTML" not in app_js
    assert "insertAdjacentHTML" not in app_js


def test_styles_css_viewport_cap_modal_typography_wcag_aa_and_invariants(
    tmp_path: Path,
) -> None:
    """AC-1, AC-3, AC-4 & DES-1..7: Verify bounded viewport CSS, modal sizing, mobile, WCAG AA."""
    client = _make_client(tmp_path)
    resp = client.get("/static/styles.css")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    css = resp.text

    # Bounded chat shell & viewport rules
    shell_block = _extract_css_rule_block(css, ".boss-dialogue-chat-shell")
    assert "position: relative;" in shell_block
    assert "var(--bg-panel)" in shell_block

    vp_block = _extract_css_rule_block(css, ".boss-dialogue-viewport")
    assert "max-height: clamp(280px, 46vh, 460px);" in vp_block
    assert "overflow-y: auto;" in vp_block
    assert "overscroll-behavior: contain;" in vp_block

    # Declutter invariants preserved: no nested overflow-y: auto on thread or ticket list
    assert "overflow-y: auto" not in _extract_css_rule_block(css, ".boss-dialogue-thread")
    assert "overflow-y: auto" not in _extract_css_rule_block(css, ".boss-ticket-list")

    # Floating Jump to latest pill centered at bottom edge
    jump_block = _extract_css_rule_block(css, ".boss-dialogue-jump-latest")
    assert "position: absolute;" in jump_block
    assert "left: 50%;" in jump_block
    assert "bottom: 10px;" in jump_block
    assert "transform: translateX(-50%);" in jump_block
    assert "min-height: 34px;" in jump_block

    # Quiet secondary button styling + >= 34px touch targets
    expand_block = _extract_css_rule_block(css, ".boss-dialogue-expand-btn")
    assert "min-height: 34px;" in expand_block
    assert "var(--bg-card)" in expand_block
    assert "var(--accent-strong)" not in expand_block

    disc_btn_block = _extract_css_rule_block(css, ".boss-dialogue-disclosure-btn")
    assert "min-height: 34px;" in disc_btn_block
    assert "var(--bg-card)" in disc_btn_block

    # Deep-reading modal dimensions, scroll containment & 15px-16px / 78ch reading typography
    modal_block = _extract_css_rule_block(css, ".boss-dialogue-modal")
    assert "width: min(860px, calc(100vw - 32px));" in modal_block
    assert "max-height: calc(100dvh - 40px);" in modal_block
    assert "overflow: hidden;" in modal_block

    modal_body_block = _extract_css_rule_block(css, ".boss-dialogue-modal-body")
    assert "overflow-y: auto;" in modal_body_block
    assert "overscroll-behavior: contain;" in modal_body_block

    modal_msg_body = _extract_css_rule_block(
        css, "#boss-dialogue-modal-thread .boss-dialogue-msg-body"
    )
    assert "font-size: 15.5px;" in modal_msg_body
    assert "line-height: 1.65;" in modal_msg_body
    assert "max-width: 78ch;" in modal_msg_body

    # Mobile rules exist inside the TKT-0054 CSS section
    tkt54_start = css.index("TKT-0054")
    tkt81_idx = css.find("TKT-0081", tkt54_start)
    tkt54_section = css[tkt54_start:tkt81_idx] if tkt81_idx != -1 else css[tkt54_start:]
    assert "@media (max-width: 640px)" in tkt54_section
    mobile_section = tkt54_section[tkt54_section.index("@media (max-width: 640px)") :]
    assert "max-height: clamp(240px, 42dvh, 380px);" in mobile_section
    assert "width: calc(100vw - 16px);" in mobile_section
    assert "max-height: calc(100dvh - 16px);" in mobile_section
    assert "min-height: 34px;" in mobile_section

    # WCAG AA contrast >= 4.5:1 on all new control & modal text/surface pairs
    palette: dict[str, str] = {}
    for var_name, hex_val in re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css):
        palette[var_name] = hex_val

    for label, fg_key, bg_key in (
        ("Expand / Earlier label on card", "--text-secondary", "--bg-card"),
        ("Jump-to-latest label on card", "--text-primary", "--bg-card"),
        ("Control hover text on hover surface", "--text-primary", "--bg-hover"),
        ("Modal prose text on panel", "--text-primary", "--bg-panel"),
        ("Modal muted metadata on panel", "--text-muted", "--bg-panel"),
    ):
        ratio = _contrast_ratio(palette[fg_key], palette[bg_key])
        assert ratio >= 4.5, f"{label} contrast {ratio:.2f} < 4.5:1"
