"""TKT-0203: stranded JS/CSS feature slices live in single-domain modules."""

from __future__ import annotations

from pathlib import Path

from nostromo_hq.static_assets import (
    CSS_BUNDLE_ORDER,
    JS_BUNDLE_ORDER,
    STANDALONE_CSS_MODULES,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "src" / "nostromo_hq" / "static"
JS_DIR = STATIC_DIR / "js"
CSS_DIR = STATIC_DIR / "css"

_JS_FEATURES: dict[str, tuple[str, ...]] = {
    "telemetry-kpis.js": ("function renderOverviewTelemetryKpis", "function setKpiSubSegments"),
    "workspace-dirty-panel.js": ("function normalizeDirtyFiles", "function renderUnifiedDiffLines"),
    "tooltips.js": ("function showDarkTooltip", "function initDarkTooltipController"),
    "dom-utils.js": ("function clearNode", "function restoreScrollPositions"),
    "content-fingerprints.js": ("function buildArtifactPreviewFingerprint",),
    "human-labels.js": ("function formatHumanEnumLabel", "function formatActorRoleLabel"),
    "note-text-parsing.js": ("function splitTopLevelClauses",),
    "event-bindings.js": ("function bindEvents",),
    "theme-and-lightbox.js": (
        "function applyHqTheme",
        "function bindThemeTextSizeAndLightboxEvents",
    ),
    "ticket-tracker-link.js": ("function openTicketInTracker",),
    "project-docs.js": ("function cleanProjectDocMarkdown", "function renderProjectModalDocs"),
    "uber-agent-helpers.js": ("const UBER_AGENT_POLL_MS", "function copyUberReplyText"),
    "design-studio-presets.js": ("const DS_MOOD_PRESETS", "function findWorkspaceProjectRecord"),
    "autopilot-controls.js": (
        "function renderAutopilotControls",
        "async function handleAutopilotTrigger",
    ),
    "crew-slot-cards.js": (
        "function buildActiveCrewSlotCard",
        "function renderOverviewActiveCrews",
    ),
    "boss-friction-helpers.js": (
        "function renderBossFrictionTokens",
        "const FRICTION_TECH_TOKEN_RE",
    ),
}

_LEGACY_COMPOUND_NAMES = (
    "tooltips-and-dom.js",
    "events-and-theme.js",
    "project-docs-and-uber-helpers.js",
)


def test_js_feature_slices_live_in_their_domain_modules() -> None:
    for name, needles in _JS_FEATURES.items():
        assert name in JS_BUNDLE_ORDER
        text = (JS_DIR / name).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, f"{needle} missing from {name}"


def test_stranded_js_slices_are_gone_from_original_hosts() -> None:
    assert "function renderOverviewTelemetryKpis" not in (JS_DIR / "workspaces.js").read_text()
    assert "function normalizeDirtyFiles" not in (JS_DIR / "metrics-report.js").read_text()
    assert "function renderAutopilotControls" not in (JS_DIR / "crew-slot-cards.js").read_text()
    assert "function renderBossFrictionTokens" not in (JS_DIR / "boss-workflow-svg.js").read_text()
    assert "const DS_MOOD_PRESETS" not in (JS_DIR / "activity-timeline.js").read_text()
    for legacy in _LEGACY_COMPOUND_NAMES:
        assert legacy not in JS_BUNDLE_ORDER
        assert not (JS_DIR / legacy).exists()


def test_no_compound_and_css_modules_and_manifest_parity() -> None:
    disk = sorted(p.name for p in CSS_DIR.glob("*.css") if p.name not in STANDALONE_CSS_MODULES)
    assert sorted(CSS_BUNDLE_ORDER) == disk
    compound = [n for n in disk if "-and-" in n]
    assert compound == [], f"compound grab-bag stylesheets remain: {compound}"
    for name in disk:
        assert len((CSS_DIR / name).read_text(encoding="utf-8").splitlines()) <= 800


def test_css_domain_modules_own_their_surfaces() -> None:
    expected = {
        "tokens.css": ":root {",
        "header.css": ".top-bar {",
        "autopilot-controls.css": ".autopilot-controls {",
        "metrics.css": ".metrics-grid {",
        "workspaces.css": "Panel 2: Workspaces",
        "telemetry.css": "#telemetry-kpis",
        "workloads.css": ".workloads-layout {",
        "containers.css": "Containers (Podman)",
        "boss-tickets.css": "Boss Ticket Overview",
        "project-archive.css": "Project Archive",
        "power-profile.css": "Power / Fan Profile",
        "metrics-report.css": "Health Metrics Historical Report Modal",
        "workspace-dirty-actions.css": "Workspace Dirty Files Action Bar",
        "local-services.css": "Local Services",
        "design-studio-shell.css": ".ds-backdrop {",
        "screenshot-lightbox.css": "Full-Size Lightbox",
    }
    for name, needle in expected.items():
        assert needle in (CSS_DIR / name).read_text(encoding="utf-8"), f"{needle} not in {name}"
