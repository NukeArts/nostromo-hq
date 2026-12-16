"""Deterministic tests for TKT-0035: Fix-Loop Feedback Spotlight on Cycle 2+ & Report Jump."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._test_helpers import contrast_ratio as _contrast_ratio


class _SpotlightHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.all_ids: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.native_titles: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if "id" in attr_map and attr_map["id"]:
            self.all_ids.append(attr_map["id"])
        if tag == "link" and attr_map.get("rel") == "stylesheet" and attr_map.get("href"):
            self.stylesheets.append(str(attr_map["href"]))
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(str(attr_map["src"]))
        if "title" in attr_map:
            self.native_titles.append((tag, str(attr_map.get("title") or "")))


# ---------------------------------------------------------------------------
# AC-4 & DES-1..DES-8: Static HTML, CSS, WCAG AA Contrast, Security & Content-Hash Parity
# ---------------------------------------------------------------------------


def test_static_html_css_wcag_aa_and_v20_parity(tmp_path: Path) -> None:
    """Verify HTML consolidation, spotlight CSS, WCAG AA >= 4.5:1, XSS hygiene & hash parity."""
    client = TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=tmp_path,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                allow_insecure_bind=True,
            )
        )
    )
    html_resp = client.get("/")
    parser = _SpotlightHtmlParser()
    parser.feed(html_resp.text)
    assert len(parser.all_ids) == len(set(parser.all_ids))
    assert len(parser.stylesheets) == 1
    assert len(parser.scripts) == 1
    assert re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", parser.stylesheets[0])
    assert re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", parser.scripts[0])
    assert parser.native_titles == []

    css_v20 = client.get(parser.stylesheets[0])
    css_plain = client.get("/static/styles.css")
    js_v20 = client.get(parser.scripts[0])
    js_plain = client.get("/static/app.js")

    for resp in (html_resp, css_v20, css_plain, js_v20, js_plain):
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-cache"

    assert (
        parser.stylesheets[0]
        == f"/static/styles.css?v={hashlib.sha256(css_plain.content).hexdigest()[:8]}"
    )
    assert (
        parser.scripts[0] == f"/static/app.js?v={hashlib.sha256(js_plain.content).hexdigest()[:8]}"
    )

    assert css_v20.content == css_plain.content
    assert js_v20.content == js_plain.content

    html = html_resp.text
    css = css_v20.text
    js = js_v20.text

    # Consolidated inside existing #boss-crew-friction directly below #boss-crew-stepper
    assert html.index('id="boss-crew-stepper"') < html.index('id="boss-crew-friction"')
    assert html.index('id="boss-crew-friction"') < html.index('id="boss-crew-log-box"')
    assert 'id="boss-crew-friction-label"' in html
    assert 'id="boss-crew-friction-text"' in html
    assert 'id="boss-crew-friction-actions"' in html

    # Balanced CSS braces and required spotlight/jump/beacon selectors
    assert css.count("{") == css.count("}")
    for selector in (
        ".crew-friction.is-fix-loop-spotlight .crew-friction-body",
        ".crew-friction.is-fix-loop-spotlight .crew-friction-text",
        ".crew-friction.is-fix-loop-spotlight #boss-crew-friction-actions",
        ".crew-friction-jump-btn",
        ".crew-friction-jump-btn:hover",
        ".crew-friction-jump-btn:focus-visible",
        ".boss-dialogue-msg.is-spotlight-target",
    ):
        assert selector in css, f"Missing expected CSS rule: {selector}"

    # Jump button respects strict accent budget (never --accent-strong)
    jump_rule = re.search(r"\.crew-friction-jump-btn\s*\{([^}]+)\}", css)
    assert jump_rule is not None
    assert "--accent-strong" not in jump_rule.group(1)

    # Scroll margin breathing room on timeline cards
    msg_rule = re.search(r"\.boss-dialogue-msg\s*\{([^}]+)\}", css)
    assert msg_rule is not None
    assert "scroll-margin-top: 12px;" in msg_rule.group(1)

    # Reduced motion covers jump button and target beacon
    rm_match = re.search(r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]+?)\n\}", css)
    assert rm_match is not None
    assert ".crew-friction-jump-btn" in rm_match.group(1)
    assert ".boss-dialogue-msg.is-spotlight-target" in rm_match.group(1)

    # Mobile (@media (max-width: 767px)) vertical stacking & >= 34px touch target
    mobile_match = re.search(r"@media\s*\(max-width:\s*767px\)\s*\{([\s\S]+?)\n\}", css)
    assert mobile_match is not None
    mobile_css = mobile_match.group(1)
    assert ".crew-friction.is-fix-loop-spotlight" in mobile_css
    assert re.search(r"\.crew-friction-jump-btn\s*\{[^}]*min-height:\s*36px;", mobile_css)

    # WCAG AA >= 4.5:1 across all spotlight tokens from DESIGN.md
    palette: dict[str, str] = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css))
    warn_bg = palette["--warn-bg"]
    for label, fg, bg in (
        ("spotlight prose", palette["--text-primary"], warn_bg),
        ("spotlight label", palette["--warn-text"], warn_bg),
        ("spotlight inline code", palette["--info-text"], "#221907"),
        ("spotlight ticket chip", palette["--info-text"], "#18232d"),
        ("spotlight sha chip", palette["--text-primary"], "#241b08"),
        ("jump button default", "#fef08a", "#241b08"),
        ("jump button hover", "#fef9c3", "#4a3811"),
        ("toggle default", "#93d5ff", warn_bg),
        ("toggle hover", "#bae6fd", "#4a3811"),
        ("focus-visible ring on warn", palette["--accent"], warn_bg),
        ("target beacon primary", palette["--text-primary"], "#1a1912"),
        ("target beacon muted", palette["--text-muted"], "#1a1912"),
    ):
        ratio = _contrast_ratio(fg, bg)
        assert ratio >= 4.5, f"WCAG AA contrast failed for {label}: {ratio:.2f}:1 ({fg} on {bg})"

    # Zero XSS sinks or native .title assignments in app.js
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in js
    assert ".title =" not in js


# ---------------------------------------------------------------------------
# AC-1, AC-2, AC-3, AC-5 & GÖDEL Probes 1..6: End-to-End Node VM DOM Suite
# ---------------------------------------------------------------------------
