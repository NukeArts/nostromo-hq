"""Read-only stdlib polyglot manifest and lockfile parsers for dependency inventory."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from urllib.parse import quote, urlparse

from nostromo_hq.models.dependencies import DependencyEcosystem

ECOSYSTEM_ORDER: tuple[DependencyEcosystem, ...] = (
    "pypi",
    "npm",
    "go",
    "crates",
    "maven",
    "containers",
    "cdn",
)

_PEP503_RE = re.compile(r"[-_.]+")
_PEP508_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")
_EXACT_EQ_RE = re.compile(r"^===\s*([^,;\s]+)|^==\s*([^,;\s]+)")
_PNPM_PKG_KEY_RE = re.compile(
    r"^\s*['\"]?/?(@[^/@'\"]+/[^/@'\"(\s]+|[^/@'\"(\s]+)[@/]([^'\":\s(]+)"
)
_YARN_KEY_LINE_RE = re.compile(r"^([^\s#].*):$")
_YARN_VERSION_RE = re.compile(r'^\s{2,4}version(?::\s*|\s+)"?([^"\s]+)"?')
_OCI_TAG_DIGEST_RE = re.compile(
    r"(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})@(?:sha256|sha384|sha512):[0-9a-fA-F]{5,128}",
    re.ASCII,
)


def oci_tag_from_digest_pin(version: str) -> str | None:
    """Extract the OCI tag from a strictly validated `tag@sha{256,384,512}:<hex>` pin."""
    match = _OCI_TAG_DIGEST_RE.fullmatch(version.strip())
    if match is None:
        return None
    return match.group("tag")


@dataclass(frozen=True)
class RawDependency:
    """Single parsed dependency record prior to project/fleet deduplication."""

    name: str
    ecosystem: DependencyEcosystem
    version: str
    is_direct: bool
    manifest: str
    source: str | None = None
    is_lockfile: bool = False


def normalize_package_name(ecosystem: DependencyEcosystem, name: str) -> str:
    """Return canonical normalized package name for deduplication & version-drift checks."""
    cleaned = name.strip()
    if ecosystem == "pypi":
        return _PEP503_RE.sub("-", cleaned).lower()
    if ecosystem == "crates":
        return re.sub(r"[-_]+", "-", cleaned).lower()
    return cleaned.lower()


def is_concrete_version(
    version: str,
    ecosystem: DependencyEcosystem | None = None,
) -> bool:
    """Return True when a version string represents a meaningful pinned/resolved version."""
    cleaned = version.strip().lower()
    if not cleaned:
        return False
    if ecosystem == "containers" and oci_tag_from_digest_pin(cleaned) is not None:
        return True
    if "://" in cleaned or "@" in cleaned or "/" in cleaned:
        return False
    return cleaned not in {"*", "unspecified", "unpinned", "unknown", "workspace"}


def build_purl(ecosystem: DependencyEcosystem, name: str, version: str) -> str:
    """Construct a deterministic Package URL (purl) for CycloneDX 1.5 components."""
    ver_suffix = f"@{quote(version, safe='')}" if is_concrete_version(version, ecosystem) else ""
    if ecosystem == "pypi":
        norm = normalize_package_name("pypi", name)
        return f"pkg:pypi/{quote(norm, safe='')}{ver_suffix}"
    if ecosystem == "npm":
        if name.startswith("@") and "/" in name:
            scope, pkg = name.split("/", 1)
            return f"pkg:npm/{quote(scope, safe='')}/{quote(pkg, safe='')}{ver_suffix}"
        return f"pkg:npm/{quote(name.lower(), safe='')}{ver_suffix}"
    if ecosystem == "go":
        return f"pkg:golang/{quote(name, safe='/')}{ver_suffix}"
    if ecosystem == "crates":
        return f"pkg:cargo/{quote(name, safe='')}{ver_suffix}"
    if ecosystem == "maven":
        if ":" in name:
            group_id, artifact_id = name.split(":", 1)
            return f"pkg:maven/{quote(group_id, safe='')}/{quote(artifact_id, safe='')}{ver_suffix}"
        return f"pkg:maven/{quote(name, safe='')}{ver_suffix}"
    if ecosystem == "containers":
        return f"pkg:oci/{quote(name.lower(), safe='/')}{ver_suffix}"
    return f"pkg:generic/{quote(name.lower(), safe='/@._-')}{ver_suffix}"


def _clean_version_spec(raw: str) -> str:
    """Normalize a raw dependency specifier into a clean display version string."""
    spec = raw.strip().strip('"').strip("'")
    if not spec:
        return "unpinned"
    if "://" in spec or "@" in spec:
        return "unpinned"
    exact_match = _EXACT_EQ_RE.match(spec)
    if exact_match:
        return (exact_match.group(1) or exact_match.group(2) or "").strip() or "unpinned"
    return spec


def _sanitize_lock_version(raw: str | None) -> str:
    """Return a safe lockfile version string, redacting URL/credential references."""
    cleaned = (raw or "").strip()
    if not cleaned or "://" in cleaned or "@" in cleaned:
        return "unpinned"
    return cleaned


def _parse_pep508(entry: str) -> tuple[str, str] | None:
    """Parse a PEP 508 dependency specification into (name, version_or_spec)."""
    line = entry.split(";", 1)[0].strip()
    if not line:
        return None
    if "@" in line:
        pkg_part, _url_part = line.split("@", 1)
        m_url = _PEP508_NAME_RE.match(pkg_part.strip())
        if not m_url or m_url.group(2).strip():
            return None
        return m_url.group(1), "unpinned"
    if "://" in line:
        return None
    match = _PEP508_NAME_RE.match(line)
    if not match:
        return None
    name = match.group(1)
    rest = match.group(2).strip().lstrip("(").rstrip(")").strip()
    return name, _clean_version_spec(rest)


def _extract_host(url_or_ref: str | None) -> str | None:
    """Extract a lowercase hostname without userinfo/credentials, or None if unavailable."""
    if not url_or_ref:
        return None
    try:
        parsed = urlparse(url_or_ref.strip())
        host = parsed.hostname
    except ValueError:
        return None
    if host:
        return host.lower()
    return None


# ---------------------------------------------------------------------------
# PyPI Parsers
# ---------------------------------------------------------------------------


def parse_pyproject_toml(text: str, manifest: str) -> list[RawDependency]:
    """Parse PEP 621, PEP 735 dependency-groups, and Poetry deps from pyproject.toml."""
    data = tomllib.loads(text)
    results: list[RawDependency] = []

    def _add_pep508_list(items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, str):
                continue
            parsed = _parse_pep508(item)
            if parsed is not None:
                name, ver = parsed
                results.append(
                    RawDependency(
                        name=name,
                        ecosystem="pypi",
                        version=ver,
                        is_direct=True,
                        manifest=manifest,
                        source="pypi.org",
                    )
                )

    project = data.get("project")
    if isinstance(project, dict):
        _add_pep508_list(project.get("dependencies"))
        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for group_items in opt_deps.values():
                _add_pep508_list(group_items)

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for group_items in dep_groups.values():
            _add_pep508_list(group_items)

    tool = data.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        poetry_tables: list[object] = [poetry.get("dependencies")]
        groups = poetry.get("group")
        if isinstance(groups, dict):
            for grp in groups.values():
                if isinstance(grp, dict):
                    poetry_tables.append(grp.get("dependencies"))
        for table in poetry_tables:
            if not isinstance(table, dict):
                continue
            for pkg_name, spec in table.items():
                if pkg_name.lower() == "python":
                    continue
                if isinstance(spec, str):
                    ver = _clean_version_spec(spec)
                elif isinstance(spec, dict):
                    ver = _clean_version_spec(str(spec.get("version") or ""))
                else:
                    ver = "unpinned"
                results.append(
                    RawDependency(
                        name=pkg_name,
                        ecosystem="pypi",
                        version=ver,
                        is_direct=True,
                        manifest=manifest,
                        source="pypi.org",
                    )
                )

    return results


def _classify_uv_package_source(source: object) -> tuple[bool, str | None]:
    """Return (is_local, source_host) for a uv.lock package source table."""
    if not isinstance(source, dict):
        return False, None
    if "virtual" in source or "editable" in source or isinstance(source.get("path"), str):
        return True, None
    for key in ("registry", "git", "url"):
        val = source.get(key)
        if isinstance(val, str):
            return False, _extract_host(val)
    return False, None


def _collect_uv_dep_list_names(dep_list: object) -> set[str]:
    """Collect normalized PyPI package names from a uv.lock dependency list."""
    if not isinstance(dep_list, list):
        return set()
    return {
        normalize_package_name("pypi", dep["name"])
        for dep in dep_list
        if isinstance(dep, dict) and isinstance(dep.get("name"), str)
    }


def _collect_uv_local_direct_deps(pkg: dict[str, object]) -> set[str]:
    """Extract normalized direct dependency names from a local/virtual uv.lock package."""
    direct_names = _collect_uv_dep_list_names(pkg.get("dependencies"))
    dev_deps = pkg.get("dev-dependencies")
    if isinstance(dev_deps, dict):
        for group_list in dev_deps.values():
            direct_names.update(_collect_uv_dep_list_names(group_list))
    return direct_names


def parse_uv_lock(text: str, manifest: str) -> tuple[list[RawDependency], set[str]]:
    """Parse uv.lock returning (resolved packages, direct normalized package names)."""
    data = tomllib.loads(text)
    packages = data.get("package")
    if not isinstance(packages, list):
        return [], set()

    direct_names: set[str] = set()
    results: list[RawDependency] = []

    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        is_local, source_label = _classify_uv_package_source(pkg.get("source"))
        if is_local:
            direct_names.update(_collect_uv_local_direct_deps(pkg))
            continue

        name = pkg.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        version = pkg.get("version")
        ver_str = _sanitize_lock_version(str(version) if version is not None else None)
        results.append(
            RawDependency(
                name=name.strip(),
                ecosystem="pypi",
                version=ver_str,
                is_direct=False,
                manifest=manifest,
                source=source_label or "pypi.org",
                is_lockfile=True,
            )
        )

    return results, direct_names


def parse_requirements_txt(text: str, manifest: str) -> list[RawDependency]:
    """Parse pip requirements*.txt lines (ignoring options, comments, blank lines)."""
    results: list[RawDependency] = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("-") or line.startswith(("http://", "https://", "git+")):
            continue
        line = line.rstrip("\\").strip()
        parsed = _parse_pep508(line)
        if parsed is None:
            continue
        name, ver = parsed
        results.append(
            RawDependency(
                name=name,
                ecosystem="pypi",
                version=ver,
                is_direct=True,
                manifest=manifest,
                source="pypi.org",
            )
        )
    return results


# ---------------------------------------------------------------------------
# npm Parsers
# ---------------------------------------------------------------------------


def parse_package_json(text: str, manifest: str) -> list[RawDependency]:
    """Parse direct dependencies from package.json."""
    data = json.loads(text)
    if not isinstance(data, dict):
        return []
    results: list[RawDependency] = []
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for name, spec in deps.items():
            if not isinstance(name, str) or not name.strip():
                continue
            ver = _clean_version_spec(str(spec)) if isinstance(spec, str) else "unpinned"
            results.append(
                RawDependency(
                    name=name.strip(),
                    ecosystem="npm",
                    version=ver,
                    is_direct=True,
                    manifest=manifest,
                    source="registry.npmjs.org",
                )
            )
    return results


def _extract_v2_root_direct_deps(root_pkg: object) -> set[str]:
    """Collect normalized direct npm dependency names from a v2/v3 root package entry."""
    if not isinstance(root_pkg, dict):
        return set()
    direct_names: set[str] = set()
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        sec_map = root_pkg.get(section)
        if not isinstance(sec_map, dict):
            continue
        for dep_name in sec_map:
            if isinstance(dep_name, str) and dep_name.strip():
                direct_names.add(normalize_package_name("npm", dep_name))
    return direct_names


def _parse_v2_lock_packages(
    packages_map: dict[str, object],
    manifest: str,
) -> tuple[list[RawDependency], set[str]]:
    """Parse npm package-lock.json v2/v3 ``packages`` map."""
    direct_names = _extract_v2_root_direct_deps(packages_map.get(""))
    results: list[RawDependency] = []
    marker = "node_modules/"

    for pkg_path, entry in packages_map.items():
        if not pkg_path or not isinstance(entry, dict) or entry.get("link") is True:
            continue
        idx = pkg_path.rfind(marker)
        if idx == -1:
            continue
        pkg_name = pkg_path[idx + len(marker) :].strip()
        version = entry.get("version")
        if not pkg_name or not isinstance(version, str) or not version.strip():
            continue
        resolved_url = entry.get("resolved")
        source = _extract_host(resolved_url) if isinstance(resolved_url, str) else None
        results.append(
            RawDependency(
                name=pkg_name,
                ecosystem="npm",
                version=_sanitize_lock_version(version),
                is_direct=False,
                manifest=manifest,
                source=source or "registry.npmjs.org",
                is_lockfile=True,
            )
        )
    return results, direct_names


def _walk_v1_lock_deps(
    deps_map: object,
    depth: int,
    manifest: str,
    results: list[RawDependency],
    direct_names: set[str],
) -> None:
    """Recursively collect dependencies from a package-lock.json v1 tree."""
    if not isinstance(deps_map, dict) or depth > 10:
        return
    for pkg_name, entry in deps_map.items():
        if not isinstance(pkg_name, str) or not isinstance(entry, dict):
            continue
        if depth == 0:
            direct_names.add(normalize_package_name("npm", pkg_name))
        version = entry.get("version")
        if isinstance(version, str) and version.strip():
            resolved_url = entry.get("resolved")
            source = _extract_host(resolved_url) if isinstance(resolved_url, str) else None
            results.append(
                RawDependency(
                    name=pkg_name.strip(),
                    ecosystem="npm",
                    version=_sanitize_lock_version(version),
                    is_direct=depth == 0,
                    manifest=manifest,
                    source=source or "registry.npmjs.org",
                    is_lockfile=True,
                )
            )
        if "dependencies" in entry:
            _walk_v1_lock_deps(entry["dependencies"], depth + 1, manifest, results, direct_names)


def parse_package_lock_json(text: str, manifest: str) -> tuple[list[RawDependency], set[str]]:
    """Parse npm package-lock.json (v1, v2, v3) returning (packages, direct_names)."""
    data = json.loads(text)
    if not isinstance(data, dict):
        return [], set()

    packages = data.get("packages")
    if isinstance(packages, dict):
        return _parse_v2_lock_packages(packages, manifest)

    direct_names: set[str] = set()
    results: list[RawDependency] = []
    _walk_v1_lock_deps(data.get("dependencies"), 0, manifest, results, direct_names)
    return results, direct_names


def parse_pnpm_lock_yaml(text: str, manifest: str) -> tuple[list[RawDependency], set[str]]:
    """Lightweight stdlib parser for pnpm-lock.yaml packages & top-level direct deps."""
    direct_names: set[str] = set()
    results: list[RawDependency] = []
    section: str | None = None
    in_direct_block = False

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        if indent == 0:
            section = stripped.rstrip(":")
            in_direct_block = section in {
                "dependencies",
                "devDependencies",
                "optionalDependencies",
            }
            continue

        if section == "importers":
            if stripped in {"dependencies:", "devDependencies:", "optionalDependencies:"}:
                in_direct_block = True
                continue
            if indent <= 4 and stripped.endswith(":"):
                in_direct_block = False
                continue
            if in_direct_block and indent in (6, 8) and stripped.endswith(":"):
                pkg_key = stripped[:-1].strip().strip("'\"")
                if pkg_key and pkg_key not in {"specifier", "version"}:
                    direct_names.add(normalize_package_name("npm", pkg_key))
            continue

        if in_direct_block and indent == 2 and stripped.endswith(":"):
            pkg_key = stripped[:-1].strip().strip("'\"")
            if pkg_key:
                direct_names.add(normalize_package_name("npm", pkg_key))
            continue

        if section == "packages" and indent == 2:
            match = _PNPM_PKG_KEY_RE.match(raw_line)
            if match:
                pkg_name = match.group(1).strip()
                ver = _sanitize_lock_version(match.group(2).strip().split("_", 1)[0].rstrip(":"))
                if pkg_name and ver:
                    results.append(
                        RawDependency(
                            name=pkg_name,
                            ecosystem="npm",
                            version=ver,
                            is_direct=False,
                            manifest=manifest,
                            source="registry.npmjs.org",
                            is_lockfile=True,
                        )
                    )

    return results, direct_names


def parse_yarn_lock(text: str, manifest: str) -> list[RawDependency]:
    """Lightweight stdlib parser for Yarn v1 and Yarn Berry yarn.lock files."""
    results: list[RawDependency] = []
    current_names: list[str] = []

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if not raw_line.startswith((" ", "\t")):
            match = _YARN_KEY_LINE_RE.match(raw_line)
            current_names = []
            if not match:
                continue
            header = match.group(1)
            if header.strip() == "__metadata":
                continue
            seen_block: set[str] = set()
            for token in header.split(","):
                cleaned = token.strip().strip('"').strip("'")
                if not cleaned:
                    continue
                at_idx = cleaned.find("@", 1) if cleaned.startswith("@") else cleaned.find("@")
                if at_idx <= 0:
                    continue
                pkg_name = cleaned[:at_idx].strip()
                if pkg_name and pkg_name not in seen_block:
                    seen_block.add(pkg_name)
                    current_names.append(pkg_name)
            continue

        if current_names:
            ver_match = _YARN_VERSION_RE.match(raw_line)
            if ver_match:
                ver = _sanitize_lock_version(ver_match.group(1).strip())
                for pkg_name in current_names:
                    results.append(
                        RawDependency(
                            name=pkg_name,
                            ecosystem="npm",
                            version=ver,
                            is_direct=False,
                            manifest=manifest,
                            source="registry.npmjs.org",
                            is_lockfile=True,
                        )
                    )
                current_names = []

    return results
