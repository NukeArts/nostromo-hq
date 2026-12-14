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
_JS_INCLUDE_RE = re.compile(r"^[ \t]*//[ \t]*@include[ \t]+([A-Za-z0-9_./-]+)[ \t]*\r?\n?", re.M)
_STATIC_ASSET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("styles.css", re.compile(r"/static/styles\.css(?:\?v=[^\"'\s>]+)?")),
    ("app.js", re.compile(r"/static/app\.js(?:\?v=[^\"'\s>]+)?")),
)

# Explicit CSS cascade order for ``src/nostromo_hq/static/css/``.
# Modules listed here are concatenated first in this exact sequence; any unlisted
# ``*.css`` files (e.g. in isolated test fixtures) are appended sorted by filename.
CSS_BUNDLE_ORDER: tuple[str, ...] = (
    "tokens-and-header.css",
    "layout-and-metrics.css",
    "workspaces-and-telemetry.css",
    "prose-clamping-and-workloads.css",
    "containers-and-boss-tickets.css",
    "pipeline-and-workflow-graph.css",
    "crew-friction-and-agent-strip.css",
    "agent-artifacts-and-markdown.css",
    "flow-markdown-prose.css",
    "responsive-breakpoints.css",
    "project-overview-drawer.css",
    "boss-dialogue-modal.css",
    "uber-agent-drawer.css",
    "lightbox-docs-and-workloads.css",
    "hardware-thermals-and-archive.css",
    "draggable-modals-and-charts.css",
    "activity-timeline-and-design-entry.css",
    "standalone-agents-and-services.css",
    "design-studio-stages.css",
    "design-studio-finalize-and-mobile.css",
    "overnight-pool.css",
    "security-audit-loop.css",
    "ticket-estimator.css",
    "refactor-audit.css",
    "audit-loops-meta.css",
    "dependencies.css",
    "workspace-quality.css",
    "dependencies-cve.css",
    "quality-chain.css",
)

# Explicit JS module load order for ``src/nostromo_hq/static/js/``.
# Modules listed here are concatenated first inside the bundle IIFE in this exact
# sequence; any unlisted ``*.js`` files (e.g. in isolated test fixtures) are
# appended sorted by filename.
JS_BUNDLE_ORDER: tuple[str, ...] = (
    "config-state.js",
    "tooltips-and-dom.js",
    "verdict-format.js",
    "activity-notes.js",
    "dialogue-parser.js",
    "cpu-sparkline.js",
    "metrics-report.js",
    "workspace-dirty-panel.js",
    "project-modal.js",
    "workspaces.js",
    "telemetry.js",
    "workloads.js",
    "containers.js",
    "markdown.js",
    "agent-running-strip.js",
    "agent-view.js",
    "agents.js",
    "crew-pipeline.js",
    "boss-workflow-graph.js",
    "boss-workflow-svg.js",
    "report-verdict.js",
    "boss-crew-friction.js",
    "boss-crew-controls.js",
    "crew-slot-cards.js",
    "boss-active-crews.js",
    "boss-dialogue-triage.js",
    "boss-ticket-detail.js",
    "boss-tickets.js",
    "navigation-and-refresh.js",
    "draggable-modals.js",
    "events-and-theme.js",
    "project-docs-and-uber-helpers.js",
    "uber-agent-messages.js",
    "uber-agent-drawer.js",
    "uber-agent-swipe-open.js",
    "activity-timeline.js",
    "design-studio-launcher.js",
    "design-studio-modal.js",
    "security-audit-modal.js",
    "overnight-pool.js",
    "security-audit-loop.js",
    "ticket-estimator.js",
    "refactor-audit.js",
    "refactor-audit-loop.js",
    "audit-loops-meta.js",
    "dependencies.js",
    "audit-loops-meta-svg.js",
    "dependencies-render.js",
    "workspace-quality-posture.js",
    "dependencies-cve.js",
    "dependencies-cve-render.js",
    "quality-chain.js",
    "design-studio-events.js",
)


def _hash_bytes(data: bytes) -> str:
    """Compute a deterministic 8-char lowercase SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()[:_ASSET_HASH_LENGTH]


def _collect_js_include_files(resolved_dir: Path, parts: list[Path]) -> list[Path]:
    """Collect any nested ``// @include ...`` files referenced by JS modules for stat caching."""
    extra: list[Path] = []
    seen: set[Path] = set()
    for part in parts:
        try:
            text = part.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in _JS_INCLUDE_RE.finditer(text):
            rel = match.group(1).strip().lstrip("/")
            candidate = (resolved_dir / rel).resolve()
            if candidate.is_relative_to(resolved_dir) and candidate not in seen:
                seen.add(candidate)
                extra.append(candidate)
    return extra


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


def _expand_js_includes(resolved_dir: Path, text: str) -> str:
    """Expand ``// @include <relpath>`` directives inside a JS module."""

    def _repl(match: re.Match[str]) -> str:
        rel = match.group(1).strip().lstrip("/")
        candidate = (resolved_dir / rel).resolve()
        if not candidate.is_relative_to(resolved_dir) or not candidate.is_file():
            raise FileNotFoundError(f"Missing JS include: {rel}")
        return candidate.read_text(encoding="utf-8")

    return _JS_INCLUDE_RE.sub(_repl, text)


def _assemble_bundle(
    static_dir: Path,
    *,
    kind: str,
    subdir_name: str,
    suffix: str,
    fallback_name: str,
    wrap_iife: bool = False,
    manifest_order: tuple[str, ...] | None = None,
) -> tuple[bytes, str] | None:
    """Assemble and cache a modular static bundle (or fall back to a single file)."""
    resolved_dir = static_dir.resolve()
    subdir = resolved_dir / subdir_name
    if subdir.is_dir() and not subdir.is_symlink():
        discovered = [
            p
            for p in subdir.iterdir()
            if not p.is_symlink()
            and p.is_file()
            and p.suffix == suffix
            and p.resolve().is_relative_to(resolved_dir)
        ]
        if manifest_order:
            by_name = {p.name: p for p in discovered}
            ordered: list[Path] = []
            seen: set[str] = set()
            for name in manifest_order:
                if name in seen:
                    continue
                path = by_name.get(name)
                if path is not None:
                    ordered.append(path)
                    seen.add(name)
            unlisted = sorted(
                (p for p in discovered if p.name not in seen),
                key=lambda p: p.name,
            )
            parts = ordered + unlisted
        else:
            parts = sorted(discovered)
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

    stat_paths = list(parts)
    if kind == "js" and wrap_iife:
        stat_paths.extend(_collect_js_include_files(resolved_dir, parts))

    sig = _stat_signature(stat_paths)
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
            chunks = [
                _expand_js_includes(resolved_dir, p.read_text(encoding="utf-8")).encode("utf-8")
                for p in parts
            ]
            payload = b'(() => {\n  "use strict";\n\n' + b"".join(chunks) + b"})();\n"
            digest = _hash_bytes(payload)
        elif not wrap_iife and len(parts) == 1 and parts[0].name == fallback_name:
            import sys

            app_mod = sys.modules.get("nostromo_hq.app")
            payload = parts[0].read_bytes()
            if app_mod is not None and hasattr(app_mod, "_hash_file_bytes"):
                digest = app_mod._hash_file_bytes(parts[0])
            else:
                digest = _hash_bytes(payload)
        else:
            chunks = [p.read_bytes() for p in parts]
            payload = b"".join(chunks)
            digest = _hash_bytes(payload)

        _BUNDLE_CACHE[cache_key] = (sig, payload, digest)
        return payload, digest


def get_bundled_js(static_dir: Path) -> tuple[bytes, str] | None:
    """Return ``(js_bytes, sha256_8)`` assembled from ``static/js/*.js`` (or ``app.js``)."""
    return _assemble_bundle(
        static_dir,
        kind="js",
        subdir_name="js",
        suffix=".js",
        fallback_name="app.js",
        wrap_iife=True,
        manifest_order=JS_BUNDLE_ORDER,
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
