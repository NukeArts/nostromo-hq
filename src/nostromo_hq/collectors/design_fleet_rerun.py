"""Fleet UI-eligibility scanner and deduplicated Design Studio re-run collector."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from nostromo_hq import models as m
from nostromo_hq.collectors import design_studio_common as dsc
from nostromo_hq.collectors._file_io import read_bounded_text
from nostromo_hq.collectors.tickets import TicketsServiceError, create_ticket, list_project_tickets
from nostromo_hq.collectors.workspaces import ProjectOverviewError, _validate_project_name
from nostromo_hq.config import DashboardSettings

logger = logging.getLogger(__name__)

PROTECTED_FLEET_REPOS: frozenset[str] = frozenset({"nostromo-meta"})
_HTML_EXTS = frozenset({".html", ".htm", ".jinja", ".jinja2"})
_ASSET_EXTS = frozenset({".css", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte"})
_AXIS_FIELDS = (
    "composition",
    "shape_language",
    "depth_and_shadow",
    "surface_material",
    "typography_voice",
)


def _detect_ui_signals(project_dir: Path, *, max_depth: int = 4) -> list[str]:
    """Detect user-facing web or browser-extension UI files inside project_dir safely."""
    signals: list[str] = []
    root = project_dir.resolve()
    for rel in ("manifest.json", "extension/manifest.json"):
        cand = root / rel
        if not cand.is_symlink() and cand.is_file():
            signals.append(f"extension:{rel}")
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        rel_parts = current.relative_to(root).parts
        dirnames[:] = (
            []
            if len(rel_parts) >= max_depth
            else [
                d
                for d in sorted(dirnames)
                if d not in dsc.FLEET_SKIP_DIRS
                and not d.startswith(".")
                and not (current / d).is_symlink()
            ]
        )
        in_ui_dir = any(part.lower() in dsc.FLEET_UI_DIRS for part in rel_parts)
        for fname in sorted(filenames):
            if len(signals) >= 8:
                return signals
            fpath = current / fname
            if fpath.is_symlink():
                continue
            ext, rel_posix = fpath.suffix.lower(), fpath.relative_to(root).as_posix()
            if ext in _HTML_EXTS and (in_ui_dir or len(rel_parts) <= 2):
                signals.append(f"html:{rel_posix}")
            elif in_ui_dir and ext in _ASSET_EXTS:
                signals.append(f"asset:{rel_posix}")
    return signals


def _read_current_design_state(
    project_name: str, project_dir: Path
) -> tuple[m.DesignMode, m.DesignTheme, m.DesignArchetype, int]:
    """Passively inspect current design mode, theme, archetype, and .design/refs count."""
    try:
        design_dir = dsc._resolve_design_dir(project_dir, create=False)
        refs_dir = dsc._resolve_refs_dir(project_dir, create=False) if design_dir else None
        refs_count = len(dsc._list_refs_in_dir(project_name, refs_dir))
        brand_path = (design_dir / "BRAND.md") if design_dir else None
        if brand_path is None or brand_path.is_symlink() or not brand_path.is_file():
            return ("pragmatic", "dark", "", refs_count)
        markdown, _ = read_bounded_text(brand_path.resolve(), dsc.MAX_BRAND_FILE_BYTES)
        mode, theme, _switch = dsc._parse_brand_metadata(markdown)
        return (mode, theme, dsc.parse_brand_axes(markdown)["archetype"], refs_count)
    except (dsc.DesignStudioError, OSError):
        return ("pragmatic", "dark", "", 0)


def _evaluate_candidate(project_name: str, project_dir: Path) -> m.DesignFleetCandidate:
    """Evaluate a single workspace project for Design Studio fleet eligibility."""
    mode, theme, cur_arch, refs_count = _read_current_design_state(project_name, project_dir)
    base: dict[str, Any] = {
        "project": project_name,
        "current_mode": mode,
        "current_default_theme": theme,
        "current_archetype": cur_arch,
        "has_refs": refs_count > 0,
        "refs_count": refs_count,
    }
    resolved_name = project_dir.resolve().name
    if project_name in PROTECTED_FLEET_REPOS or resolved_name in PROTECTED_FLEET_REPOS:
        protected = resolved_name if resolved_name in PROTECTED_FLEET_REPOS else project_name
        reason = f"Protected control-plane repository ({protected}); never auto-restyled."
        return m.DesignFleetCandidate(**base, eligible=False, skip_reason=reason)
    ui_signals = _detect_ui_signals(project_dir)
    if not ui_signals:
        reason = "No user-facing web or extension UI detected (CLI/backend-only repository)."
        return m.DesignFleetCandidate(**base, eligible=False, skip_reason=reason)
    rec_arch, rec_bold, rec_theme = dsc.recommend_archetype_for_project(project_name, ui_signals)
    return m.DesignFleetCandidate(
        **base,
        eligible=True,
        ui_signals=ui_signals,
        recommended_archetype=rec_arch,
        recommended_boldness=rec_bold,
        recommended_default_theme=rec_theme,
    )


def collect_design_fleet_candidates(
    settings: DashboardSettings,
) -> m.DesignFleetCandidatesResponse:
    """Scan workspace repos and report UI eligibility + recommended breakout archetypes."""
    ws = settings.workspace_dir
    if not ws.exists() or not ws.is_dir():
        return m.DesignFleetCandidatesResponse()
    candidates: list[m.DesignFleetCandidate] = []
    for entry in sorted(ws.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            safe_name = _validate_project_name(entry.name)
        except ProjectOverviewError:
            continue
        candidates.append(_evaluate_candidate(safe_name, entry))
    eligible = sum(1 for c in candidates if c.eligible)
    return m.DesignFleetCandidatesResponse(
        candidates=candidates,
        eligible_count=eligible,
        skipped_count=len(candidates) - eligible,
        total_count=len(candidates),
    )


def _is_active_restyle_ticket(title: str, status: str) -> bool:
    """Return True if a non-done ticket already tracks a Design Studio / BRAND.md restyle."""
    if status == "done":
        return False
    lowered = title.casefold()
    return "restyle" in lowered or ".design/brand.md" in lowered or "creative refresh" in lowered


def _resolve_target_axes(
    cand: m.DesignFleetCandidate,
    payload: m.DesignFleetRerunRequest,
    ov: m.DesignFleetRerunProjectOverride | None,
) -> tuple[m.DesignArchetype, m.DesignBoldness, m.DesignTheme, dict[str, str]]:
    """Merge per-project override, request-level axes, and archetype preset defaults."""
    arch: m.DesignArchetype = (
        (ov.archetype if ov and ov.archetype else "")
        or payload.archetype
        or cand.recommended_archetype
        or "soft-sculptural"
    )
    preset = dsc.ARCHETYPE_PRESETS.get(arch) or dsc.ARCHETYPE_PRESETS["soft-sculptural"]
    bold: m.DesignBoldness = (
        (ov.boldness if ov and ov.boldness else None)
        or (payload.boldness if "boldness" in payload.model_fields_set else None)
        or cand.recommended_boldness
    )
    theme: m.DesignTheme = (
        (ov.default_theme if ov and ov.default_theme else None)
        or payload.default_theme
        or preset["default_theme"]
    )
    axes: dict[str, str] = {"archetype": arch, "boldness": bold}
    for key in _AXIS_FIELDS:
        val = (getattr(ov, key, "") if ov else "") or getattr(payload, key, "") or preset[key]
        if val:
            axes[key] = val
    rhythm = (ov.layout_rhythm if ov and ov.layout_rhythm else "") or payload.layout_rhythm
    if rhythm:
        axes["layout_rhythm"] = rhythm
    return arch, bold, theme, {k: v for k, v in axes.items() if k in dsc.BRAND_AXIS_KEYS and v}


def _queue_deduped_ticket(
    settings: DashboardSettings,
    cand: m.DesignFleetCandidate,
    axes: dict[str, str],
    theme: m.DesignTheme,
    is_ext: bool,
    overnight: bool,
) -> tuple[Any, str | None, str | None, str | None]:
    """Create a restyle ticket unless an active restyle ticket already exists for project."""
    arch: m.DesignArchetype = axes.get("archetype", "soft-sculptural")  # type: ignore[assignment]
    bold: m.DesignBoldness = axes.get("boldness", "distinctive")  # type: ignore[assignment]
    try:
        active = next(
            (
                t
                for t in list_project_tickets(settings, cand.project)
                if _is_active_restyle_ticket(t.title, t.status)
            ),
            None,
        )
        if active is not None:
            msg = f"Active restyle ticket {active.ticket_key} already exists; updated BRAND.md."
            return ("updated", None, active.ticket_key, msg)
        desc = dsc.build_restyle_ticket_description(
            cand.project,
            archetype=arch,
            boldness=bold,
            default_theme=theme,
            axes=axes,
            refs_count=cand.refs_count,
            is_extension=is_ext,
        )
        created = create_ticket(
            settings,
            project=cand.project,
            title=f"Restyle {cand.project} ({arch}) using .design/BRAND.md",
            description=desc,
            ticket_type="task",
            overnight=overnight,
        )
        return ("queued", created.ticket_key, None, None)
    except TicketsServiceError as exc:
        logger.warning("Fleet rerun ticket queueing failed for %s: %s", cand.project, exc)
        return ("error", None, None, exc.detail)


def run_design_fleet_rerun(
    settings: DashboardSettings, payload: m.DesignFleetRerunRequest
) -> m.DesignFleetRerunResponse:
    """Validate target projects, write BRAND.md preserving refs, and queue deduplicated tickets."""
    override_map: dict[str, m.DesignFleetRerunProjectOverride] = {}
    targets: list[str] = []
    for raw_name in [*payload.projects, *(ov.project for ov in payload.overrides)]:
        try:
            safe_name = _validate_project_name(raw_name)
        except ProjectOverviewError as exc:
            raise dsc.DesignStudioError(
                400, f"Invalid project name '{raw_name}': {exc.detail}"
            ) from exc
        if safe_name not in targets:
            targets.append(safe_name)
    for ov in payload.overrides:
        override_map[_validate_project_name(ov.project)] = ov
    if not targets:
        targets = [
            c.project for c in collect_design_fleet_candidates(settings).candidates if c.eligible
        ]

    results: list[m.DesignFleetRerunItem] = []
    updated = created = deduped = skipped = errors = 0
    for project_name in targets:
        if (settings.workspace_dir / project_name).is_symlink():
            skipped += 1
            results.append(
                m.DesignFleetRerunItem(
                    project=project_name,
                    status="skipped",
                    reason="Symlinked workspace directories are not eligible for fleet rerun.",
                )
            )
            continue
        try:
            safe_name, project_dir = dsc._resolve_safe_project(settings.workspace_dir, project_name)
        except dsc.DesignStudioError as exc:
            if exc.status_code == 404:
                skipped += 1
                results.append(
                    m.DesignFleetRerunItem(
                        project=project_name,
                        status="skipped",
                        reason="Project directory not found in workspace.",
                    )
                )
                continue
            raise

        cand = _evaluate_candidate(safe_name, project_dir)
        if not cand.eligible:
            skipped += 1
            results.append(
                m.DesignFleetRerunItem(project=safe_name, status="skipped", reason=cand.skip_reason)
            )
            continue

        ov = override_map.get(safe_name)
        arch, bold, theme, axes = _resolve_target_axes(cand, payload, ov)
        is_ext = any(sig.startswith("extension:") for sig in cand.ui_signals)
        md = (
            dsc._normalize_custom_brand_markdown(ov.brand_markdown, theme, axes=axes)
            if ov and ov.brand_markdown.strip()
            else dsc.build_fleet_brand_markdown(
                safe_name,
                archetype=arch,
                boldness=bold,
                default_theme=theme,
                axes=axes,
                is_extension=is_ext,
            )
        )
        brand_written = False
        if not payload.dry_run:
            dsc.write_project_brand_file(project_dir, safe_name, md)
            brand_written = True
            updated += 1

        status: Any = "updated"
        ticket_id = existing_id = None
        reason = "Dry run; no files or tickets modified." if payload.dry_run else None
        if payload.create_tickets and not payload.dry_run:
            status, ticket_id, existing_id, reason = _queue_deduped_ticket(
                settings, cand, axes, theme, is_ext, payload.overnight
            )
            created += int(status == "queued")
            deduped += int(existing_id is not None)
            errors += int(status == "error")

        results.append(
            m.DesignFleetRerunItem(
                project=safe_name,
                status=status,
                archetype=arch,
                boldness=bold,
                default_theme=theme,
                brand_written=brand_written,
                refs_preserved=cand.refs_count,
                ticket_id=ticket_id,
                existing_ticket_id=existing_id,
                reason=reason,
            )
        )

    return m.DesignFleetRerunResponse(
        results=results,
        updated_count=updated,
        tickets_created=created,
        tickets_deduplicated=deduped,
        skipped_count=skipped,
        error_count=errors,
        dry_run=payload.dry_run,
    )
