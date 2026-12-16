"""Tests for TKT-0029: Clickable TKT-XXXX chips, .agent-board/*.md jump links & #boss/TKT-XXXX."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import contrast_ratio as _contrast_ratio
from tests._test_helpers import hex_to_rgb as _hex_to_rgb


class _HtmlAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.title_attrs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(attr_map["href"])
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if "title" in attr_map and tag != "title":
            self.title_attrs.append((tag, attr_map["title"] or ""))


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


def _extract_css_rule_block(css: str, selector: str) -> str:
    pattern = re.compile(rf"(?:^|\n)\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", re.MULTILINE)
    matches = pattern.findall(css)
    assert matches, f"CSS rule not found for selector: {selector}"
    return "\n".join(matches)


def _extract_media_block(css: str, media_query: str) -> str:
    marker = f"@media {media_query}"
    start = css.index(marker)
    brace_start = css.index("{", start)
    depth = 0
    for idx in range(brace_start, len(css)):
        ch = css[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return css[brace_start + 1 : idx]
    raise AssertionError(f"Unbalanced braces for {marker}")


def _blend_rgba(
    fg_rgb: tuple[float, float, float], alpha: float, bg_rgb: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        fg_rgb[0] * alpha + bg_rgb[0] * (1.0 - alpha),
        fg_rgb[1] * alpha + bg_rgb[1] * (1.0 - alpha),
        fg_rgb[2] * alpha + bg_rgb[2] * (1.0 - alpha),
    )


def test_static_v24_cache_busting_security_hygiene_and_wcag_aa_contrast(tmp_path: Path) -> None:
    """AC-4, AC-5, DES-1..DES-3, DES-8: content-hash parity, zero innerHTML/title, CSS & WCAG AA."""
    client = _make_client(tmp_path)
    root = client.get("/")
    assert root.status_code == 200
    assert root.headers.get("cache-control") == "no-cache"

    parser = _HtmlAuditParser()
    parser.feed(root.text)
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.title_attrs == []

    for versioned, bare in (
        (parser.stylesheets[0], "/static/styles.css"),
        (parser.scripts[0], "/static/app.js"),
    ):
        r_v = client.get(versioned)
        r_b = client.get(bare)
        assert r_v.status_code == 200
        assert r_b.status_code == 200
        assert r_v.headers.get("cache-control") == "no-cache"
        assert r_b.headers.get("cache-control") == "no-cache"
        assert r_v.text == r_b.text
        assert versioned == f"{bare}?v={hashlib.sha256(r_b.content).hexdigest()[:8]}"

    css = client.get("/static/styles.css").text
    js = client.get("/static/app.js").text

    # Zero unsafe innerHTML sinks & zero native title="..." assignments
    assert "innerHTML" not in js
    assert re.search(r'\.title\s*=\s*["\']|\bsetAttribute\(\s*["\']title["\']', js) is None

    # Core interactive token CSS mechanics (DES-1, DES-2, DES-3, DES-5, DES-8)
    btn_reset = _extract_css_rule_block(css, "button.note-token-link")
    assert "appearance: none;" in btn_reset
    assert "display: inline;" in btn_reset
    assert "cursor: pointer;" in btn_reset
    assert "text-decoration: underline;" in btn_reset
    assert "text-underline-offset: 2px;" in btn_reset

    focus_block = _extract_css_rule_block(css, ".note-token-link:focus-visible")
    assert "outline: 2px solid var(--accent);" in focus_block

    tkt_link = _extract_css_rule_block(css, ".note-token-ticket.note-token-link")
    assert "rgba(56, 189, 248, 0.14)" in tkt_link
    assert "white-space: nowrap;" in tkt_link
    assert "#1763b0" not in tkt_link and "var(--accent-strong)" not in tkt_link

    art_link = _extract_css_rule_block(css, ".note-token-artifact.note-token-link")
    assert "#d8b4fe" in art_link
    assert "rgba(168, 85, 247, 0.14)" in art_link
    assert "#1763b0" not in art_link and "var(--accent-strong)" not in art_link

    # Scroll margin landing targets (DES-6, DES-7)
    for sel in (
        ".boss-dialogue-detail",
        ".boss-mobile-detail-bar",
        "#boss-agent-details",
        ".agent-artifact-panel",
    ):
        assert "scroll-margin-top: 12px;" in _extract_css_rule_block(css, sel)

    # Reduced motion includes .note-token-link
    reduced_css = _extract_media_block(css, "(prefers-reduced-motion: reduce)")
    assert ".note-token-link" in reduced_css

    # Boss dialogue selector parity & artifact wrapping
    assert "font-size: 0.82em;" in _extract_css_rule_block(
        css, "#boss-dialogue-thread .boss-dialogue-msg-body button.note-token-link"
    )
    assert "overflow-wrap: anywhere;" in _extract_css_rule_block(
        css,
        "#boss-dialogue-thread .boss-dialogue-msg-body button.note-token-artifact.note-token-link",
    )

    # Mobile <= 640px padding, wrapping, and comfortable prose line-height
    mobile_css = _extract_media_block(css, "(max-width: 640px)")
    assert "padding: 3px 7px;" in mobile_css
    assert "overflow-wrap: anywhere;" in _extract_css_rule_block(
        mobile_css, "button.note-token-artifact.note-token-link"
    )
    assert "line-height: 1.65;" in mobile_css

    # Crew-friction solid chip overrides
    assert "#24162c" in _extract_css_rule_block(
        css, ".crew-friction.is-danger .note-token-artifact"
    )
    assert "#241a2b" in _extract_css_rule_block(css, ".crew-friction.is-warn .note-token-artifact")

    # Programmatic WCAG AA (>= 4.5:1, target >= 6.5:1) across all 5 dark surfaces
    surfaces = {
        "canvas": _hex_to_rgb("#0b1017"),
        "input": _hex_to_rgb("#0e151f"),
        "panel": _hex_to_rgb("#121a24"),
        "card": _hex_to_rgb("#182231"),
        "hover": _hex_to_rgb("#1d293b"),
    }
    chip_states = {
        "ticket-default": (_hex_to_rgb("#7dd3fc"), (56.0, 189.0, 248.0), 0.14),
        "ticket-hover": (_hex_to_rgb("#e0f2fe"), (56.0, 189.0, 248.0), 0.24),
        "artifact-default": (_hex_to_rgb("#d8b4fe"), (168.0, 85.0, 247.0), 0.14),
        "artifact-hover": (_hex_to_rgb("#f3e8ff"), (168.0, 85.0, 247.0), 0.24),
    }
    for surf_name, surf_rgb in surfaces.items():
        for state_name, (fg_rgb, tint_rgb, alpha) in chip_states.items():
            ratio = _contrast_ratio(fg_rgb, _blend_rgba(tint_rgb, alpha, surf_rgb))
            assert ratio >= 6.5, f"Contrast too low for {state_name} on {surf_name}: {ratio:.2f}:1"

    # Crew-friction solid dark overrides
    for label, fg_hex, bg_hex in (
        ("friction-danger-ticket", "#7dd3fc", "#161d2b"),
        ("friction-warn-ticket", "#7dd3fc", "#18232d"),
        ("friction-danger-artifact", "#e9d5ff", "#24162c"),
        ("friction-warn-artifact", "#e9d5ff", "#241a2b"),
    ):
        ratio = _contrast_ratio(_hex_to_rgb(fg_hex), _hex_to_rgb(bg_hex))
        assert ratio >= 9.0, f"Contrast too low for {label}: {ratio:.2f}:1"
