"""Modular static asset assembler for nostromo-hq (JS, CSS, and HTML partials).

Assembles human-readable domain modules under ``static/js/``, ``static/css/``, and
``static/partials/`` on demand with stat-keyed (resolved path, inode, mtime_ns, size)
in-memory caching and SHA-256 content hashes for zero-build cache busting.
"""

from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

_ASSET_HASH_LENGTH = 8
_CACHE_LOCK = threading.Lock()
_BUNDLE_CACHE: dict[
    tuple[str, Path],
    tuple[tuple[tuple[str, int, int, int], ...], bytes, str],
] = {}

_HTML_INCLUDE_RE = re.compile(r"<!--\s*@include\s+([A-Za-z0-9_./-]+)\s*-->")
_STATIC_ASSET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("styles.css", re.compile(r"/static/styles\.css(?:\?v=[^\"'\s>]+)?")),
    ("app.js", re.compile(r"/static/app\.js(?:\?v=[^\"'\s>]+)?")),
)

# Explicit CSS cascade order for ``src/nostromo_hq/static/css/``.
# Modules listed here are concatenated first in this exact sequence; any unlisted
# ``*.css`` files (e.g. in isolated test fixtures) are appended sorted by filename.
CSS_BUNDLE_ORDER: tuple[str, ...] = (
    "tokens.css",
    "header.css",
    "base-controls.css",
    "active-crews-strip.css",
    "autopilot-controls.css",
    "crew-slot-cards.css",
    "overview-active-work.css",
    "panel-layout.css",
    "metrics.css",
    "workspaces.css",
    "telemetry.css",
    "prose-clamping.css",
    "workloads.css",
    "containers.css",
    "agent-views.css",
    "secondary-disclosure.css",
    "boss-tickets.css",
    "boss-crew-controls.css",
    "crew-stepper.css",
    "workflow-graph.css",
    "crew-friction.css",
    "reduced-motion.css",
    "boss-crew-log.css",
    "boss-dialogue-thread.css",
    "agent-view-switcher.css",
    "agent-running-strip.css",
    "agent-latest-summary.css",
    "agent-artifacts.css",
    "report-modal.css",
    "markdown-preview.css",
    "flow-markdown-prose.css",
    "responsive-breakpoints.css",
    "project-overview-drawer.css",
    "boss-dialogue-modal.css",
    "uber-agent-drawer.css",
    "uber-agent-composer.css",
    "uber-agent-sessions.css",
    "screenshot-lightbox.css",
    "project-docs-viewer.css",
    "agent-kpi-tooltips.css",
    "workloads-resources.css",
    "hardware-thermals.css",
    "project-archive.css",
    "metrics-history.css",
    "power-profile.css",
    "metrics-report.css",
    "draggable-modals.css",
    "metrics-report-charts.css",
    "metrics-report-llm.css",
    "metrics-report-benchmark.css",
    "activity-timeline.css",
    "design-studio-entry.css",
    "standalone-agents.css",
    "workloads-resources-autofit.css",
    "local-services.css",
    "design-studio-shell.css",
    "design-studio-stages.css",
    "design-studio-finalize.css",
    "design-studio-mobile-sheet.css",
    "design-studio-breakout.css",
    "design-studio-concept.css",
    "design-fleet-rerun.css",
    "workspace-dirty-actions.css",
    "mobile-touch-targets.css",
    "overnight-pool.css",
    "ticket-estimator.css",
    "audit-loop-shared.css",
    "security-audit-loop.css",
    "refactor-audit.css",
    "audit-loops-meta.css",
    "dependencies.css",
    "workspace-quality.css",
    "dependencies-cve.css",
    "quality-chain.css",
    "usage-quotas-modal.css",
    "usage-quotas-timeline.css",
    "overview-model-effort.css",
    "overview-inspect-modal.css",
    "info-guide-modal.css",
)

# Standalone page stylesheets served directly by their own HTML pages (excluded from styles.css).
STANDALONE_CSS_MODULES: frozenset[str] = frozenset({"agent-specs-page.css"})

# Explicit JS module load order for ``src/nostromo_hq/static/js/``.
# Modules listed here are concatenated first inside the bundle IIFE in this exact
# sequence; any unlisted ``*.js`` files (e.g. in isolated test fixtures) are
# appended sorted by filename.
JS_BUNDLE_ORDER: tuple[str, ...] = (
    "constants.js",
    "state.js",
    "dom-refs.js",
    "tooltips.js",
    "dom-utils.js",
    "content-fingerprints.js",
    "human-labels.js",
    "note-text-parsing.js",
    "verdict-format.js",
    "activity-notes.js",
    "dialogue-parser.js",
    "formatters-and-footer.js",
    "cpu-sparkline.js",
    "metrics-report.js",
    "metrics-report-llm-quota.js",
    "metrics-report-llm-helpers.js",
    "metrics-report-llm.js",
    "metrics-report-benchmark.js",
    "workspace-dirty-panel.js",
    "modal-scroll-lock.js",
    "project-modal.js",
    "project-modal-states.js",
    "workspaces.js",
    "telemetry-kpis.js",
    "telemetry.js",
    "workloads-buffer.js",
    "workloads.js",
    "containers.js",
    "local-services.js",
    "overview-inspect-modal.js",
    "markdown-parser.js",
    "markdown.js",
    "report-modal.js",
    "agent-elapsed.js",
    "agent-running-strip.js",
    "agent-view/scaffold.js",
    "agent-view/artifacts.js",
    "agent-view/history.js",
    "agent-view.js",
    "agents.js",
    "boss-crew-helpers.js",
    "crew-pipeline.js",
    "boss-workflow-graph.js",
    "boss-workflow-svg.js",
    "boss-friction-helpers.js",
    "report-verdict.js",
    "boss-crew-friction.js",
    "boss-crew-controls.js",
    "overview-active-work.js",
    "crew-slot-cards.js",
    "autopilot-controls.js",
    "boss-active-crews.js",
    "boss-dialogue-triage.js",
    "boss-ticket-detail.js",
    "boss-tickets.js",
    "navigation-and-refresh.js",
    "draggable-modals.js",
    "event-bindings.js",
    "theme-and-lightbox.js",
    "ticket-tracker-link.js",
    "project-docs.js",
    "uber-agent-helpers.js",
    "uber-agent-ide-sync.js",
    "uber-agent-messages.js",
    "uber-agent-sessions.js",
    "uber-agent-drawer.js",
    "uber-agent-swipe-open.js",
    "activity-timeline-helpers.js",
    "activity-timeline.js",
    "design-studio-presets.js",
    "design-studio-breakout.js",
    "design-studio-launcher.js",
    "audit-modal-shared.js",
    "audit-loop-shared.js",
    "design-studio-modal.js",
    "design-studio-concept.js",
    "design-fleet-rerun.js",
    "security-cross-check.js",
    "security-audit-modal.js",
    "overnight-pool.js",
    "security-audit-loop.js",
    "ticket-estimator.js",
    "refactor-audit.js",
    "refactor-audit-loop.js",
    "audit-loops-meta.js",
    "audit-loops-meta-render.js",
    "dependencies.js",
    "audit-loops-meta-svg.js",
    "dependencies-render.js",
    "workspace-quality-posture.js",
    "dependencies-cve.js",
    "dependencies-cve-render.js",
    "quality-chain.js",
    "usage-quotas-modal.js",
    "usage-quotas-timeline.js",
    "overview-model-effort.js",
    "info-guide-modal.js",
    "llm-label.js",
    "design-studio-events.js",
)

# Standalone page scripts served directly by their own HTML pages (excluded from app.js).
STANDALONE_JS_MODULES: frozenset[str] = frozenset({"agent-specs-page.js"})


def _hash_bytes(data: bytes) -> str:
    """Compute a deterministic 8-char lowercase SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()[:_ASSET_HASH_LENGTH]


def _is_safe_manifest_entry(name: str, *, allow_nested: bool) -> bool:
    """Validate that a manifest entry is a clean relative POSIX path with no traversal."""
    if not name or "\\" in name or "\x00" in name:
        return False
    if name.startswith("/") or name.endswith("/"):
        return False
    parts = name.split("/")
    if not allow_nested and len(parts) > 1:
        return False
    return all(part not in ("", ".", "..") for part in parts)


def _discover_bundle_files(
    resolved_dir: Path,
    subdir: Path,
    suffix: str,
    *,
    allow_nested: bool,
) -> dict[str, Path]:
    """Discover regular non-symlink bundle files under ``subdir``, keyed by POSIX relpath."""
    try:
        resolved_subdir = subdir.resolve(strict=True)
    except OSError:
        return {}
    if not resolved_subdir.is_relative_to(resolved_dir):
        return {}

    discovered: dict[str, Path] = {}
    stack: list[Path] = [subdir]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if not allow_nested:
                    continue
                try:
                    resolved_entry = entry.resolve(strict=True)
                except OSError:
                    continue
                if resolved_entry.is_relative_to(resolved_subdir) and resolved_entry.is_relative_to(
                    resolved_dir
                ):
                    stack.append(entry)
                continue
            if entry.is_file() and entry.suffix == suffix:
                try:
                    resolved_entry = entry.resolve(strict=True)
                except OSError:
                    continue
                if not (
                    resolved_entry.is_relative_to(resolved_subdir)
                    and resolved_entry.is_relative_to(resolved_dir)
                ):
                    continue
                rel_key = entry.relative_to(subdir).as_posix()
                discovered[rel_key] = entry
    return discovered


def _stat_signature(paths: list[Path]) -> tuple[tuple[str, int, int, int], ...] | None:
    """Return a cache key of (resolved_path, ino, mtime_ns, size) for each constituent file."""
    sig: list[tuple[str, int, int, int]] = []
    for path in paths:
        try:
            resolved = path.resolve(strict=True)
            st = resolved.stat()
        except OSError:
            return None
        sig.append((str(resolved), st.st_ino, st.st_mtime_ns, st.st_size))
    return tuple(sig)


def _assemble_bundle(
    static_dir: Path,
    *,
    kind: str,
    subdir_name: str,
    suffix: str,
    fallback_name: str,
    wrap_iife: bool = False,
    manifest_order: tuple[str, ...] | None = None,
    allow_nested: bool | None = None,
    excluded_names: frozenset[str] = frozenset(),
) -> tuple[bytes, str] | None:
    """Assemble and cache a modular static bundle (or fall back to a single file)."""
    resolved_dir = static_dir.resolve()
    subdir = resolved_dir / subdir_name
    nested_allowed = (kind == "js") if allow_nested is None else allow_nested
    if subdir.is_dir() and not subdir.is_symlink():
        by_rel = _discover_bundle_files(resolved_dir, subdir, suffix, allow_nested=nested_allowed)
        if excluded_names:
            by_rel = {rel: path for rel, path in by_rel.items() if rel not in excluded_names}
        if manifest_order:
            ordered: list[Path] = []
            seen: set[str] = set()
            for name in manifest_order:
                if name in seen or not _is_safe_manifest_entry(name, allow_nested=nested_allowed):
                    continue
                path = by_rel.get(name)
                if path is not None:
                    ordered.append(path)
                    seen.add(name)
            unlisted = [path for rel, path in sorted(by_rel.items()) if rel not in seen]
            parts = ordered + unlisted
        else:
            parts = [path for _, path in sorted(by_rel.items())]
    else:
        parts = []

    if not parts:
        fallback = resolved_dir / fallback_name
        if not fallback.is_file():
            with _CACHE_LOCK:
                _BUNDLE_CACHE.pop((kind, resolved_dir), None)
            return None
        parts = [fallback]
        wrap_iife = False

    sig = _stat_signature(parts)
    if sig is None:
        with _CACHE_LOCK:
            _BUNDLE_CACHE.pop((kind, resolved_dir), None)
        return None

    cache_key = (kind, resolved_dir)
    with _CACHE_LOCK:
        cached = _BUNDLE_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return cached[1], cached[2]

        if kind == "js" and wrap_iife:
            chunks = [p.read_bytes() for p in parts]
            payload = b'(() => {\n  "use strict";\n\n' + b"".join(chunks) + b"})();\n"
            digest = _hash_bytes(payload)
        else:
            chunks = [p.read_bytes() for p in parts]
            payload = b"".join(chunks)
            digest = _hash_bytes(payload)

        _BUNDLE_CACHE[cache_key] = (sig, payload, digest)
        return payload, digest


def get_bundled_js(static_dir: Path) -> tuple[bytes, str] | None:
    """Return ``(js_bytes, sha256_8)`` assembled from ``static/js/**/*.js`` (or ``app.js``)."""
    return _assemble_bundle(
        static_dir,
        kind="js",
        subdir_name="js",
        suffix=".js",
        fallback_name="app.js",
        wrap_iife=True,
        manifest_order=JS_BUNDLE_ORDER,
        allow_nested=True,
        excluded_names=STANDALONE_JS_MODULES,
    )


def get_bundled_css(static_dir: Path) -> tuple[bytes, str] | None:
    """Return ``(css_bytes, sha256_8)`` assembled from ``static/css/*.css`` (or ``styles.css``)."""
    return _assemble_bundle(
        static_dir,
        kind="css",
        subdir_name="css",
        suffix=".css",
        fallback_name="styles.css",
        wrap_iife=False,
        manifest_order=CSS_BUNDLE_ORDER,
        allow_nested=False,
        excluded_names=STANDALONE_CSS_MODULES,
    )


def read_bundled_js(static_dir: Path) -> str:
    """Return assembled frontend JavaScript as UTF-8 text."""
    result = get_bundled_js(static_dir)
    if result is None:
        raise FileNotFoundError(f"No frontend JS bundle found under {static_dir}")
    return result[0].decode("utf-8")


def read_bundled_css(static_dir: Path) -> str:
    """Return assembled frontend CSS as UTF-8 text."""
    result = get_bundled_css(static_dir)
    if result is None:
        raise FileNotFoundError(f"No frontend CSS bundle found under {static_dir}")
    return result[0].decode("utf-8")


def read_assembled_index_html(static_dir: Path) -> str:
    """Load ``index.html`` and expand any ``<!-- @include partials/... -->`` directives."""
    resolved_dir = static_dir.resolve()
    index_path = resolved_dir / "index.html"
    raw_html = index_path.read_text(encoding="utf-8")

    def _replace_include(match: re.Match[str]) -> str:
        rel = match.group(1).strip().lstrip("/")
        candidate = (resolved_dir / rel).resolve()
        if not candidate.is_relative_to(resolved_dir) or not candidate.is_file():
            raise FileNotFoundError(f"Missing HTML partial: {rel}")
        return candidate.read_text(encoding="utf-8")

    return _HTML_INCLUDE_RE.sub(_replace_include, raw_html)


def render_index_html(static_dir: Path) -> str:
    """Assemble ``index.html`` and inject ``?v=<sha256[:8]>`` cache-busting query strings."""
    html = read_assembled_index_html(static_dir)
    bundle_hashes = {
        "styles.css": (css[1] if (css := get_bundled_css(static_dir)) is not None else None),
        "app.js": (js[1] if (js := get_bundled_js(static_dir)) is not None else None),
    }
    for asset_name, pattern in _STATIC_ASSET_PATTERNS:
        asset_hash = bundle_hashes.get(asset_name)
        replacement = (
            f"/static/{asset_name}?v={asset_hash}" if asset_hash else f"/static/{asset_name}"
        )
        html = pattern.sub(replacement, html)
    return html


def clear_static_asset_cache() -> None:
    """Clear the in-memory static bundle cache (primarily for tests)."""
    with _CACHE_LOCK:
        _BUNDLE_CACHE.clear()
