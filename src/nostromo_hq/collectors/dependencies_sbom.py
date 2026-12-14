"""SBOM filtering & deterministic CycloneDX 1.5 JSON / RFC-4180 CSV export helpers."""

from __future__ import annotations

import csv
import io
import uuid
from typing import Any

from nostromo_hq.collectors.dependencies_parsers import ECOSYSTEM_ORDER, build_purl
from nostromo_hq.models.dependencies import (
    DependenciesPayload,
    DependenciesSummary,
    DependencyPackage,
    ProjectDependencyOccurrence,
)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def filter_dependencies_payload(
    payload: DependenciesPayload,
    *,
    project: str | None = None,
    ecosystem: str | None = None,
    direct_only: bool = False,
    drift_only: bool = False,
    query: str | None = None,
) -> DependenciesPayload:
    """Return a filtered view of a DependenciesPayload for targeted SBOM exports."""
    project_clean = project.strip() if isinstance(project, str) and project.strip() else None
    eco_clean = ecosystem.strip().lower() if ecosystem and ecosystem.strip() else None
    if eco_clean and eco_clean != "all" and eco_clean not in ECOSYSTEM_ORDER:
        raise ValueError(f"Invalid ecosystem filter '{ecosystem}'.")
    if eco_clean == "all":
        eco_clean = None
    q = query.strip().lower() if query and query.strip() else None

    filtered_pkgs: list[DependencyPackage] = []
    for pkg in payload.packages:
        if eco_clean and pkg.ecosystem != eco_clean:
            continue
        if drift_only and not pkg.has_version_drift:
            continue

        candidate = pkg
        if project_clean or direct_only:
            if pkg.project_versions:
                occs = list(pkg.project_versions)
                if project_clean:
                    occs = [o for o in occs if o.project == project_clean]
                if direct_only:
                    occs = [o for o in occs if o.is_direct]
                if not occs:
                    continue
                versions = sorted({o.version for o in occs if o.version}) or list(pkg.versions)
                projects = sorted({o.project for o in occs if o.project})
                manifests = sorted({o.manifest for o in occs if o.manifest})
                sources = sorted({o.source for o in occs if o.source})
                candidate = pkg.model_copy(
                    update={
                        "versions": versions,
                        "projects": projects,
                        "project_versions": occs,
                        "manifests": manifests,
                        "is_direct": any(o.is_direct for o in occs),
                        "source": sources[0] if sources else pkg.source,
                    }
                )
            else:
                if project_clean and project_clean not in pkg.projects:
                    continue
                if direct_only and not pkg.is_direct:
                    continue

        if q:
            haystack = " ".join(
                [
                    candidate.name,
                    candidate.normalized_name,
                    candidate.ecosystem,
                    *candidate.versions,
                    *candidate.projects,
                    *candidate.manifests,
                    candidate.source or "",
                ]
            ).lower()
            if q not in haystack:
                continue
        filtered_pkgs.append(candidate)

    eco_counts: dict[str, int] = {eco: 0 for eco in ECOSYSTEM_ORDER}
    for pkg in filtered_pkgs:
        eco_counts[pkg.ecosystem] = eco_counts.get(pkg.ecosystem, 0) + 1

    filtered_projects = (
        [p for p in payload.projects if p.project == project_clean]
        if project_clean
        else payload.projects
    )
    effective_project_filter = project_clean or payload.project_filter
    total_direct = sum(1 for pkg in filtered_pkgs if pkg.is_direct)
    return DependenciesPayload(
        status=payload.status,
        error=payload.error,
        generated_at=payload.generated_at,
        workspace_dir=payload.workspace_dir,
        project_filter=effective_project_filter,
        summary=DependenciesSummary(
            unique_packages=len(filtered_pkgs),
            total_direct=total_direct,
            total_transitive=len(filtered_pkgs) - total_direct,
            projects_scanned=(
                len(filtered_projects) if project_clean else payload.summary.projects_scanned
            ),
            version_drift_count=sum(1 for pkg in filtered_pkgs if pkg.has_version_drift),
            advisory_count=payload.summary.advisory_count,
            ecosystems=eco_counts,
        ),
        packages=filtered_pkgs,
        projects=filtered_projects,
        warnings=payload.warnings,
    )


def csv_safe_cell(value: str | None) -> str:
    """Neutralize spreadsheet formula injection prefixes (=, +, -, @, tab, CR, LF)."""
    text = str(value or "").replace("\x00", "")
    stripped = text.lstrip()
    if text.startswith(_CSV_FORMULA_PREFIXES) or stripped.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def build_cyclonedx_sbom(payload: DependenciesPayload) -> dict[str, Any]:
    """Build a deterministic CycloneDX 1.5 JSON SBOM from a DependenciesPayload."""
    scope_name = payload.project_filter or "nostromo-workspace"
    seed = f"nostromo-hq:sbom:{scope_name}:{payload.generated_at}:{payload.summary.unique_packages}"
    serial = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, seed)}"

    components: list[dict[str, Any]] = []
    for pkg in payload.packages:
        versions = pkg.versions or ["unpinned"]
        for ver in versions:
            matching_occ = [o for o in pkg.project_versions if o.version == ver]
            occ_projects = sorted({o.project for o in matching_occ}) or list(pkg.projects)
            occ_manifests = sorted({o.manifest for o in matching_occ}) or list(pkg.manifests)
            is_direct = any(o.is_direct for o in matching_occ) if matching_occ else pkg.is_direct
            purl = build_purl(pkg.ecosystem, pkg.name, ver)
            bom_ref = f"{pkg.ecosystem}:{pkg.normalized_name}@{ver}"
            component: dict[str, Any] = {
                "type": "container" if pkg.ecosystem == "containers" else "library",
                "bom-ref": bom_ref,
                "name": pkg.name,
                "version": ver,
                "purl": purl,
                "properties": [
                    {"name": "nostromo:ecosystem", "value": pkg.ecosystem},
                    {"name": "nostromo:scope", "value": "direct" if is_direct else "transitive"},
                    {"name": "nostromo:projects", "value": ",".join(occ_projects)},
                    {"name": "nostromo:manifests", "value": ",".join(occ_manifests)},
                    {
                        "name": "nostromo:version_drift",
                        "value": "true" if pkg.has_version_drift else "false",
                    },
                ],
            }
            if pkg.source:
                component["properties"].append({"name": "nostromo:source", "value": pkg.source})
            components.append(component)

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": serial,
        "version": 1,
        "metadata": {
            "timestamp": payload.generated_at,
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "nostromo-hq",
                    }
                ]
            },
            "component": {
                "type": "application",
                "name": scope_name,
            },
        },
        "components": components,
    }


def build_dependencies_csv(payload: DependenciesPayload) -> str:
    """Build an RFC-4180 CSV inventory neutralizing spreadsheet formula injection."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(
        [
            "Ecosystem",
            "Package",
            "NormalizedName",
            "Version",
            "Scope",
            "VersionDrift",
            "Project",
            "Manifest",
            "Source",
        ]
    )
    for pkg in payload.packages:
        occurrences = pkg.project_versions or [
            ProjectDependencyOccurrence(
                project="",
                version=pkg.versions[0] if pkg.versions else "unpinned",
                is_direct=pkg.is_direct,
                manifest=pkg.manifests[0] if pkg.manifests else "",
                source=pkg.source,
            )
        ]
        for occ in occurrences:
            writer.writerow(
                [
                    csv_safe_cell(pkg.ecosystem),
                    csv_safe_cell(pkg.name),
                    csv_safe_cell(pkg.normalized_name),
                    csv_safe_cell(occ.version),
                    "direct" if occ.is_direct else "transitive",
                    "yes" if pkg.has_version_drift else "no",
                    csv_safe_cell(occ.project),
                    csv_safe_cell(occ.manifest),
                    csv_safe_cell(occ.source or pkg.source or ""),
                ]
            )
    return buf.getvalue()
