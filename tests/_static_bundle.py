"""Shared test helpers for reading modularized nostromo-hq frontend assets."""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from nostromo_hq.app import STATIC_DIR
from nostromo_hq.static_assets import (
    get_bundled_css,
    get_bundled_js,
    read_assembled_index_html,
    read_bundled_css,
    read_bundled_js,
)

_CACHE_ROOT = Path(tempfile.gettempdir()) / "nostromo-hq-test-bundles"


def _cache_dir_for(static_dir: Path) -> Path:
    """Namespace materialized bundles per worktree/static_dir to prevent cross-crew races."""
    digest = hashlib.sha256(str(static_dir.resolve()).encode("utf-8")).hexdigest()[:12]
    return _CACHE_ROOT / digest


def _write_if_changed(static_dir: Path, filename: str, data: bytes) -> Path:
    cache_dir = _cache_dir_for(static_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / filename
    try:
        if target.is_file() and target.read_bytes() == data:
            return target
    except OSError:
        pass
    tmp = target.with_suffix(f"{target.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


def read_app_js(static_dir: Path = STATIC_DIR) -> str:
    """Return assembled app.js text from static/js/*.js."""
    return read_bundled_js(static_dir)


def read_app_js_bytes(static_dir: Path = STATIC_DIR) -> bytes:
    """Return assembled app.js bytes from static/js/*.js."""
    bundled = get_bundled_js(static_dir)
    assert bundled is not None
    return bundled[0]


def read_styles_css(static_dir: Path = STATIC_DIR) -> str:
    """Return assembled styles.css text from static/css/*.css."""
    return read_bundled_css(static_dir)


def read_styles_css_bytes(static_dir: Path = STATIC_DIR) -> bytes:
    """Return assembled styles.css bytes from static/css/*.css."""
    bundled = get_bundled_css(static_dir)
    assert bundled is not None
    return bundled[0]


def read_index_html(static_dir: Path = STATIC_DIR) -> str:
    """Return assembled index.html text with partials expanded."""
    return read_assembled_index_html(static_dir)


def materialized_app_js_path(static_dir: Path = STATIC_DIR) -> Path:
    """Return a real filesystem path containing the assembled app.js bundle."""
    return _write_if_changed(static_dir, "app.js", read_app_js_bytes(static_dir))


def materialized_styles_css_path(static_dir: Path = STATIC_DIR) -> Path:
    """Return a real filesystem path containing the assembled styles.css bundle."""
    return _write_if_changed(static_dir, "styles.css", read_styles_css_bytes(static_dir))


def materialized_index_html_path(static_dir: Path = STATIC_DIR) -> Path:
    """Return a real filesystem path containing the assembled index.html."""
    return _write_if_changed(static_dir, "index.html", read_index_html(static_dir).encode("utf-8"))


AGENT_VIEW_JS_FUNCTIONS: tuple[str, ...] = (
    "_syncExistingAgentScaffold",
    "buildAgentSubviewBar",
    "buildAgentWorkloadScaffold",
    "_bindAgentSubviewSwitcher",
    "ensureAgentViewScaffold",
    "_applyArtifactPreviewMode",
    "buildArtifactHeaderBar",
    "buildArtifactSelectorBar",
    "buildArtifactScreenshotsDisclosure",
    "_buildArtifactChromeNodes",
    "buildArtifactPreviewBody",
    "renderAgentArtifactsPanel",
    "buildAgentActivityHeader",
    "formatAgentWorkloadsIdleMessage",
    "syncAgentWorkloadsSection",
    "_buildAgentHistoryRow",
    "buildAgentHistoryTable",
    "restoreAgentViewScrollPositions",
    "renderAgentActivityAndHistory",
    "swapAgentViewChildren",
    "findAgentViewChildByClass",
    "computeAgentPreviewFingerprint",
    "captureAgentViewScrollState",
    "buildAgentSummaryStatusBadges",
    "_resolveSuccessRateSublabel",
    "buildAgentSummaryMetrics",
    "buildAgentLatestActivityBox",
    "renderAgentSummaryPanel",
    "renderAgentView",
)


def extract_agent_view_bundle(js: str, extractor: Callable[[str, str], str]) -> str:
    """Extract renderAgentView together with its modular agent-view helper functions."""
    return "\n\n".join(extractor(js, name) for name in AGENT_VIEW_JS_FUNCTIONS)


INLINE_MARKDOWN_JS_FUNCTIONS: tuple[str, ...] = (
    "buildExternalMarkdownAnchor",
    "consumeInlineCodeSpan",
    "consumeInlineMarkdownLink",
    "consumeInlineEmphasis",
    "consumeBareUrl",
    "renderInlineMarkdown",
)


def extract_inline_markdown_bundle(js: str, extractor: Callable[[str, str], str]) -> str:
    """Extract renderInlineMarkdown together with its inline-token helper functions."""
    return "\n\n".join(extractor(js, name) for name in INLINE_MARKDOWN_JS_FUNCTIONS)
