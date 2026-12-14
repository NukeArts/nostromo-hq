"""Collector: Symlink-safe, read-only polyglot dependency scanner & SBOM exporter."""

from __future__ import annotations

import contextlib
import logging
import os
import stat
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from nostromo_hq.collectors.dependencies_parsers import (
    ECOSYSTEM_ORDER,
    RawDependency,
    build_purl,
    is_concrete_version,
    normalize_package_name,
    parse_package_json,
    parse_package_lock_json,
    parse_pnpm_lock_yaml,
    parse_pyproject_toml,
    parse_requirements_txt,
    parse_uv_lock,
    parse_yarn_lock,
)
from nostromo_hq.collectors.dependencies_parsers_extra import (
    parse_build_gradle,
    parse_cargo_lock,
    parse_cargo_toml,
    parse_compose_yml,
    parse_containerfile,
    parse_go_mod,
    parse_go_sum,
    parse_html_cdn,
    parse_pom_xml,
)
from nostromo_hq.collectors.dependencies_sbom import (  # noqa: F401
    build_cyclonedx_sbom,
    build_dependencies_csv,
    csv_safe_cell,
    filter_dependencies_payload,
)
from nostromo_hq.collectors.workspaces_meta import _PROJECT_NAME_RE
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models.dependencies import (
    DependenciesPayload,
    DependenciesSummary,
    DependencyEcosystem,
    DependencyPackage,
    ProjectDependenciesBreakdown,
    ProjectDependencyItem,
    ProjectDependencyOccurrence,
)

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB cap per manifest/lockfile
MAX_FILES_PER_PROJECT = 200
MAX_SCAN_DEPTH = 5

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "target",
        "dist",
        "build",
        "out",
        ".next",
        ".nuxt",
        "vendor",
        ".tox",
        ".eggs",
        ".agent-board",
        ".design",
        ".gradle",
        ".idea",
        ".vscode",
    }
)

_LOCKFILE_MANIFEST_NAMES = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "go.sum",
        "Cargo.lock",
    }
)


class DependenciesError(Exception):
    """Raised when a dependency scan or export query parameter is invalid or missing."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _classify_manifest(filename: str) -> str | None:
    """Return parser kind for a filename, or None if not a recognized dependency file."""
    lower = filename.lower()
    if filename == "pyproject.toml":
        return "pyproject"
    if filename == "uv.lock":
        return "uv_lock"
    if lower.startswith("requirements") and lower.endswith(".txt"):
        return "requirements"
    if filename == "package.json":
        return "package_json"
    if filename == "package-lock.json":
        return "package_lock"
    if filename == "pnpm-lock.yaml":
        return "pnpm_lock"
    if filename == "yarn.lock":
        return "yarn_lock"
    if filename == "go.mod":
        return "go_mod"
    if filename == "go.sum":
        return "go_sum"
    if filename == "Cargo.toml":
        return "cargo_toml"
    if filename == "Cargo.lock":
        return "cargo_lock"
    if filename == "pom.xml":
        return "pom_xml"
    if filename in {"build.gradle", "build.gradle.kts"}:
        return "build_gradle"
    if lower in {"containerfile", "dockerfile"} or lower.startswith(
        ("containerfile.", "dockerfile.")
    ):
        return "containerfile"
    if lower in {"compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"}:
        return "compose"
    if lower.endswith((".html", ".htm")):
        return "html_cdn"
    return None


def _read_bounded_text(
    file_path: Path,
    project_root: Path,
    *,
    max_bytes: int = MAX_FILE_BYTES,
) -> tuple[str | None, str | None]:
    """Read UTF-8 text from a regular, non-symlink file inside project_root within byte cap."""
    try:
        if file_path.is_symlink():
            return None, None
        resolved = file_path.resolve(strict=True)
        if not resolved.is_relative_to(project_root):
            return None, None
    except (OSError, RuntimeError):
        return None, None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd: int | None = None
    try:
        fd = os.open(str(file_path), flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, None
        if st.st_size > max_bytes:
            rel = resolved.relative_to(project_root).as_posix()
            return None, f"Skipped oversized manifest {rel} (> {max_bytes // 1024} KiB)"
        chunks = bytearray()
        while len(chunks) <= max_bytes:
            block = os.read(fd, min(65536, max_bytes + 1 - len(chunks)))
            if not block:
                break
            chunks.extend(block)
        if len(chunks) > max_bytes:
            rel = resolved.relative_to(project_root).as_posix()
            return None, f"Skipped oversized manifest {rel} (> {max_bytes // 1024} KiB)"
        return chunks.decode("utf-8", errors="replace"), None
    except OSError:
        return None, None
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _filter_safe_subdirs(
    current: Path,
    dirnames: list[str],
    project_root: Path,
) -> list[str]:
    """Return sorted non-symlink subdirectories strictly confined under project_root."""
    safe_dirs: list[str] = []
    for dirname in sorted(dirnames):
        if dirname.startswith(".") or dirname in SKIP_DIR_NAMES:
            continue
        subdir = current / dirname
        try:
            if subdir.is_symlink():
                continue
            resolved_sub = subdir.resolve(strict=True)
            if resolved_sub.is_relative_to(project_root):
                safe_dirs.append(dirname)
        except (OSError, RuntimeError):
            continue
    return safe_dirs


def _walk_project_manifest_files(
    current: Path,
    filenames: list[str],
    project_root: Path,
    remaining_slots: int,
) -> tuple[list[tuple[Path, str, str]], bool]:
    """Collect recognized, non-symlink manifest files from a single directory."""
    collected: list[tuple[Path, str, str]] = []
    for fname in sorted(filenames):
        kind = _classify_manifest(fname)
        if kind is None:
            continue
        fpath = current / fname
        try:
            if fpath.is_symlink() or not fpath.is_file():
                continue
            resolved_file = fpath.resolve(strict=True)
            if not resolved_file.is_relative_to(project_root):
                continue
            rel_posix = resolved_file.relative_to(project_root).as_posix()
        except (OSError, RuntimeError):
            continue
        if len(collected) >= remaining_slots:
            return collected, True
        collected.append((fpath, rel_posix, kind))
    return collected, False


def _discover_project_manifests(
    project_root: Path,
    *,
    max_depth: int = MAX_SCAN_DEPTH,
    max_files: int = MAX_FILES_PER_PROJECT,
) -> tuple[list[tuple[Path, str, str]], list[str]]:
    """Walk project_root without following symlinks and collect recognized manifest files."""
    found: list[tuple[Path, str, str]] = []
    warnings: list[str] = []
    truncated = False

    try:
        for dirpath, dirnames, filenames in os.walk(project_root, topdown=True, followlinks=False):
            current = Path(dirpath)
            try:
                rel_dir = current.relative_to(project_root)
                depth = 0 if rel_dir == Path(".") else len(rel_dir.parts)
            except ValueError:
                dirnames[:] = []
                continue

            dirnames[:] = (
                [] if depth >= max_depth else _filter_safe_subdirs(current, dirnames, project_root)
            )
            batch, truncated = _walk_project_manifest_files(
                current, filenames, project_root, max_files - len(found)
            )
            found.extend(batch)
            if truncated:
                break
    except (OSError, RuntimeError) as exc:
        warnings.append(f"Scan error in {project_root.name}: {exc}")

    if truncated:
        warnings.append(
            f"Reached manifest scan cap ({max_files} files) in project '{project_root.name}'."
        )
    return found, warnings


def _parse_single_manifest(
    kind: str,
    text: str,
    rel_manifest: str,
) -> tuple[list[RawDependency], set[tuple[DependencyEcosystem, str]]]:
    """Dispatch a manifest file to its stdlib parser."""
    direct_hints: set[tuple[DependencyEcosystem, str]] = set()
    if kind == "pyproject":
        return parse_pyproject_toml(text, rel_manifest), direct_hints
    if kind == "uv_lock":
        items, direct_names = parse_uv_lock(text, rel_manifest)
        for name in direct_names:
            direct_hints.add(("pypi", name))
        return items, direct_hints
    if kind == "requirements":
        return parse_requirements_txt(text, rel_manifest), direct_hints
    if kind == "package_json":
        return parse_package_json(text, rel_manifest), direct_hints
    if kind == "package_lock":
        items, direct_names = parse_package_lock_json(text, rel_manifest)
        for name in direct_names:
            direct_hints.add(("npm", name))
        return items, direct_hints
    if kind == "pnpm_lock":
        items, direct_names = parse_pnpm_lock_yaml(text, rel_manifest)
        for name in direct_names:
            direct_hints.add(("npm", name))
        return items, direct_hints
    if kind == "yarn_lock":
        return parse_yarn_lock(text, rel_manifest), direct_hints
    if kind == "go_mod":
        return parse_go_mod(text, rel_manifest), direct_hints
    if kind == "go_sum":
        return parse_go_sum(text, rel_manifest), direct_hints
    if kind == "cargo_toml":
        return parse_cargo_toml(text, rel_manifest), direct_hints
    if kind == "cargo_lock":
        return parse_cargo_lock(text, rel_manifest), direct_hints
    if kind == "pom_xml":
        return parse_pom_xml(text, rel_manifest), direct_hints
    if kind == "build_gradle":
        return parse_build_gradle(text, rel_manifest), direct_hints
    if kind == "containerfile":
        return parse_containerfile(text, rel_manifest), direct_hints
    if kind == "compose":
        return parse_compose_yml(text, rel_manifest), direct_hints
    if kind == "html_cdn":
        return parse_html_cdn(text, rel_manifest), direct_hints
    return [], direct_hints


def _reconcile_project_dependencies(
    raw_items: list[RawDependency],
    direct_hints: set[tuple[DependencyEcosystem, str]],
) -> list[RawDependency]:
    """Reconcile manifest declarations vs resolved lockfile entries within a single project."""
    by_pkg: dict[tuple[DependencyEcosystem, str], list[RawDependency]] = defaultdict(list)
    direct_keys: set[tuple[DependencyEcosystem, str]] = set(direct_hints)

    for item in raw_items:
        norm = normalize_package_name(item.ecosystem, item.name)
        key = (item.ecosystem, norm)
        by_pkg[key].append(item)
        if item.is_direct:
            direct_keys.add(key)

    reconciled: list[RawDependency] = []
    for key, entries in by_pkg.items():
        eco, _norm = key
        is_direct = key in direct_keys
        lock_entries = [e for e in entries if e.is_lockfile]
        if lock_entries:
            chosen_pool = lock_entries
        else:
            exact_entries = [
                e
                for e in entries
                if is_concrete_version(e.version)
                and not e.version.startswith((">", "<", "~", "^", "!"))
            ]
            chosen_pool = exact_entries if exact_entries else entries

        # Special case for Go: prefer go.mod entry over duplicate go.sum entry for same version
        if eco == "go":
            go_mod_versions = {e.version for e in chosen_pool if Path(e.manifest).name == "go.mod"}
            chosen_pool = [
                e
                for e in chosen_pool
                if Path(e.manifest).name == "go.mod" or e.version not in go_mod_versions
            ]

        # Deduplicate exact (version, manifest) pairs within the same project
        by_ver: dict[str, RawDependency] = {}
        for entry in chosen_pool:
            prev = by_ver.get(entry.version)
            if prev is None:
                by_ver[entry.version] = RawDependency(
                    name=entry.name,
                    ecosystem=entry.ecosystem,
                    version=entry.version,
                    is_direct=is_direct or entry.is_direct,
                    manifest=entry.manifest,
                    source=entry.source,
                    is_lockfile=entry.is_lockfile,
                )
            elif entry.is_direct and not prev.is_direct:
                by_ver[entry.version] = RawDependency(
                    name=prev.name,
                    ecosystem=prev.ecosystem,
                    version=prev.version,
                    is_direct=True,
                    manifest=prev.manifest,
                    source=prev.source or entry.source,
                    is_lockfile=prev.is_lockfile or entry.is_lockfile,
                )
        reconciled.extend(by_ver.values())

    return reconciled


def _scan_project_dir(
    project_name: str,
    project_root: Path,
    *,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_files: int = MAX_FILES_PER_PROJECT,
    max_depth: int = MAX_SCAN_DEPTH,
) -> tuple[list[RawDependency], list[str], list[str]]:
    """Scan a single active workspace project directory for external dependencies."""
    manifests_found, warnings = _discover_project_manifests(
        project_root,
        max_depth=max_depth,
        max_files=max_files,
    )
    raw_items: list[RawDependency] = []
    direct_hints: set[tuple[DependencyEcosystem, str]] = set()
    parsed_manifests: set[str] = set()

    for fpath, rel_manifest, kind in manifests_found:
        text, read_warn = _read_bounded_text(fpath, project_root, max_bytes=max_file_bytes)
        if read_warn:
            warnings.append(f"{project_name}: {read_warn}")
            continue
        if text is None:
            continue
        try:
            items, hints = _parse_single_manifest(kind, text, rel_manifest)
        except Exception as exc:
            logger.debug("Malformed manifest %s/%s: %s", project_name, rel_manifest, exc)
            warnings.append(f"{project_name}/{rel_manifest}: skipped malformed manifest ({exc})")
            continue
        if items or hints:
            parsed_manifests.add(rel_manifest)
        raw_items.extend(items)
        direct_hints.update(hints)

    reconciled = _reconcile_project_dependencies(raw_items, direct_hints)
    return reconciled, sorted(parsed_manifests), warnings


def _list_active_workspace_projects(
    workspace_dir: Path,
    *,
    project_filter: str | None = None,
) -> tuple[list[tuple[str, Path]], str | None]:
    """Return sorted (project_name, resolved_path) pairs for active non-symlink projects."""
    if project_filter is not None:
        cleaned = project_filter.strip()
        if not cleaned or not _PROJECT_NAME_RE.match(cleaned):
            raise DependenciesError(400, "Invalid project name.")
    else:
        cleaned = None

    if not workspace_dir.exists() or not workspace_dir.is_dir():
        if cleaned is not None:
            raise DependenciesError(404, f"Project '{cleaned}' not found.")
        return [], f"Workspace directory does not exist: {workspace_dir}"

    try:
        workspace_root = workspace_dir.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        if cleaned is not None:
            raise DependenciesError(404, f"Project '{cleaned}' not found.") from exc
        return [], f"Failed to resolve workspace directory {workspace_dir}: {exc}"

    try:
        entries = list(workspace_dir.iterdir())
    except OSError as exc:
        if cleaned is not None:
            raise DependenciesError(404, f"Project '{cleaned}' not found.") from exc
        return [], f"Failed to list workspace directory {workspace_dir}: {exc}"

    projects: list[tuple[str, Path]] = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            resolved = entry.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved.is_relative_to(workspace_root) or resolved == workspace_root:
            continue
        projects.append((entry.name, resolved))

    projects.sort(key=lambda pair: pair[0].lower())

    if cleaned is not None:
        matched = [pair for pair in projects if pair[0] == cleaned]
        if not matched:
            raise DependenciesError(404, f"Project '{cleaned}' not found.")
        return matched, None

    return projects, None


def _scan_workspace_dependencies(
    targets: list[tuple[str, Path]],
    *,
    max_file_bytes: int,
    max_files_per_project: int,
    max_depth: int,
) -> tuple[
    dict[str, tuple[Path, list[RawDependency], list[str]]],
    dict[tuple[DependencyEcosystem, str], list[tuple[str, RawDependency]]],
    list[str],
]:
    """Scan all target workspace projects and bucket raw dependencies by (ecosystem, name)."""
    warnings: list[str] = []
    project_raw_map: dict[str, tuple[Path, list[RawDependency], list[str]]] = {}
    fleet_buckets: dict[tuple[DependencyEcosystem, str], list[tuple[str, RawDependency]]] = (
        defaultdict(list)
    )

    for proj_name, proj_root in targets:
        items, manifests, proj_warnings = _scan_project_dir(
            proj_name,
            proj_root,
            max_file_bytes=max_file_bytes,
            max_files=max_files_per_project,
            max_depth=max_depth,
        )
        warnings.extend(proj_warnings)
        project_raw_map[proj_name] = (proj_root, items, manifests)
        for item in items:
            norm = normalize_package_name(item.ecosystem, item.name)
            fleet_buckets[(item.ecosystem, norm)].append((proj_name, item))

    return project_raw_map, fleet_buckets, warnings


def _aggregate_dependency_fleet(
    fleet_buckets: dict[tuple[DependencyEcosystem, str], list[tuple[str, RawDependency]]],
) -> tuple[list[DependencyPackage], set[tuple[DependencyEcosystem, str]], dict[str, int]]:
    """Aggregate bucketed occurrences into unified fleet packages, drift keys, and counts."""
    drift_keys: set[tuple[DependencyEcosystem, str]] = set()
    unified_packages: list[DependencyPackage] = []
    eco_counts: dict[str, int] = {eco: 0 for eco in ECOSYSTEM_ORDER}

    for key in sorted(fleet_buckets.keys(), key=lambda k: (ECOSYSTEM_ORDER.index(k[0]), k[1])):
        eco, norm = key
        occ_pairs = fleet_buckets[key]
        display_names = sorted({item.name for _proj, item in occ_pairs})
        display_name = next((n for n in display_names if n == norm), display_names[0])

        versions = sorted({item.version for _proj, item in occ_pairs if item.version})
        concrete_versions = sorted({v for v in versions if is_concrete_version(v)})
        has_drift = len(concrete_versions) >= 2
        if has_drift:
            drift_keys.add(key)

        sources = sorted({item.source for _proj, item in occ_pairs if item.source})
        project_versions = [
            ProjectDependencyOccurrence(
                project=proj,
                version=item.version,
                is_direct=item.is_direct,
                manifest=item.manifest,
                source=item.source,
            )
            for proj, item in sorted(
                occ_pairs,
                key=lambda pair: (pair[0].lower(), pair[1].manifest, pair[1].version),
            )
        ]

        primary_ver = concrete_versions[0] if len(concrete_versions) == 1 else ""
        unified_packages.append(
            DependencyPackage(
                name=display_name,
                normalized_name=norm,
                ecosystem=eco,
                versions=versions,
                projects=sorted({proj for proj, _item in occ_pairs}),
                project_versions=project_versions,
                is_direct=any(item.is_direct for _proj, item in occ_pairs),
                has_version_drift=has_drift,
                source=sources[0] if sources else None,
                manifests=sorted({item.manifest for _proj, item in occ_pairs}),
                purl=build_purl(eco, display_name, primary_ver),
            )
        )
        eco_counts[eco] = eco_counts.get(eco, 0) + 1

    return unified_packages, drift_keys, eco_counts


def _build_project_dependency_breakdowns(
    project_raw_map: dict[str, tuple[Path, list[RawDependency], list[str]]],
    drift_keys: set[tuple[DependencyEcosystem, str]],
) -> list[ProjectDependenciesBreakdown]:
    """Build per-project dependency breakdown entries with fleet drift flags applied."""
    project_breakdowns: list[ProjectDependenciesBreakdown] = []
    for proj_name, (proj_root, items, manifests) in project_raw_map.items():
        proj_eco_counts: dict[str, int] = {}
        proj_items: list[ProjectDependencyItem] = []
        seen_proj_drift: set[tuple[DependencyEcosystem, str]] = set()
        for item in sorted(
            items,
            key=lambda it: (
                ECOSYSTEM_ORDER.index(it.ecosystem),
                normalize_package_name(it.ecosystem, it.name),
                it.version,
            ),
        ):
            norm = normalize_package_name(item.ecosystem, item.name)
            has_drift = (item.ecosystem, norm) in drift_keys
            if has_drift:
                seen_proj_drift.add((item.ecosystem, norm))
            proj_eco_counts[item.ecosystem] = proj_eco_counts.get(item.ecosystem, 0) + 1
            proj_items.append(
                ProjectDependencyItem(
                    name=item.name,
                    normalized_name=norm,
                    ecosystem=item.ecosystem,
                    version=item.version,
                    is_direct=item.is_direct,
                    manifest=item.manifest,
                    source=item.source,
                    has_version_drift=has_drift,
                )
            )
        direct_c = sum(1 for it in proj_items if it.is_direct)
        project_breakdowns.append(
            ProjectDependenciesBreakdown(
                project=proj_name,
                path=str(proj_root),
                total_packages=len(proj_items),
                direct_count=direct_c,
                transitive_count=len(proj_items) - direct_c,
                version_drift_count=len(seen_proj_drift),
                ecosystems=proj_eco_counts,
                manifests=manifests,
                packages=proj_items,
            )
        )
    return project_breakdowns


def collect_dependencies(
    settings: DashboardSettings,
    *,
    project: str | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_files_per_project: int = MAX_FILES_PER_PROJECT,
    max_depth: int = MAX_SCAN_DEPTH,
) -> DependenciesPayload:
    """Scan active workspace projects and build the fleet & per-project dependency inventory."""
    workspace_dir = settings.workspace_dir.expanduser()
    now_iso = _now_iso()
    project_filter = project.strip() if isinstance(project, str) and project.strip() else None

    targets, ws_error = _list_active_workspace_projects(
        workspace_dir,
        project_filter=project_filter,
    )
    if ws_error is not None:
        return DependenciesPayload(
            status="unavailable",
            error=ws_error,
            generated_at=now_iso,
            workspace_dir=str(workspace_dir),
            project_filter=project_filter,
        )

    project_raw_map, fleet_buckets, warnings = _scan_workspace_dependencies(
        targets,
        max_file_bytes=max_file_bytes,
        max_files_per_project=max_files_per_project,
        max_depth=max_depth,
    )
    unified_packages, drift_keys, eco_counts = _aggregate_dependency_fleet(fleet_buckets)
    project_breakdowns = _build_project_dependency_breakdowns(project_raw_map, drift_keys)

    total_direct = sum(1 for pkg in unified_packages if pkg.is_direct)
    summary = DependenciesSummary(
        unique_packages=len(unified_packages),
        total_direct=total_direct,
        total_transitive=len(unified_packages) - total_direct,
        projects_scanned=len(project_breakdowns),
        version_drift_count=len(drift_keys),
        advisory_count=0,
        ecosystems=eco_counts,
    )

    return DependenciesPayload(
        status="ok",
        generated_at=now_iso,
        workspace_dir=str(workspace_dir),
        project_filter=project_filter,
        summary=summary,
        packages=unified_packages,
        projects=project_breakdowns,
        warnings=warnings[:50],
    )
