"""Additional read-only stdlib dependency parsers: Go, Rust, Maven/Gradle, Containers, CDN."""

from __future__ import annotations

import re
import tomllib
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlparse

from nostromo_hq.collectors.dependencies_parsers import (
    RawDependency,
    _clean_version_spec,
    _extract_host,
)

_XML_DANGEROUS_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XML_PROP_RE = re.compile(r"\$\{([A-Za-z0-9._-]+)\}")

_GRADLE_STR_RE = re.compile(
    r"""\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly"""
    r"""|testCompileOnly|annotationProcessor|kapt|ksp|classpath)\s*\(?\s*"""
    r"""['"]([^:'"\s]+):([^:'"\s]+):([^:'"\s]+)['"]\s*\)?"""
)
_GRADLE_MAP_RE = re.compile(
    r"""\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|classpath)\s*\(?"""
    r"""[^\n]*?group\s*[:=]\s*['"]([^'"]+)['"][^\n]*?name\s*[:=]\s*['"]([^'"]+)['"]"""
    r"""(?:[^\n]*?version\s*[:=]\s*['"]([^'"]+)['"])?"""
)

_FROM_RE = re.compile(r"^\s*FROM\s+(.+)$", re.IGNORECASE)
_COMPOSE_IMAGE_RE = re.compile(r"^\s*image\s*:\s*(.+?)\s*$")
_GO_REQUIRE_SINGLE_RE = re.compile(r"^require\s+([^\s]+)\s+([^\s]+)(.*)$")
_GO_REQUIRE_LINE_RE = re.compile(r"^([^\s()]+)\s+([^\s()]+)(.*)$")
_CDN_JSDELIVR_RE = re.compile(r"^/(?:npm|gh)/(@[^/@]+/[^/@]+|[^/@]+)@([^/]+)")
_CDN_UNPKG_RE = re.compile(r"^/(@[^/@]+/[^/@]+|[^/@]+)@([^/]+)")
_CDN_CDNJS_RE = re.compile(r"^/ajax/libs/([^/]+)/([^/]+)")


def parse_go_mod(text: str, manifest: str) -> list[RawDependency]:
    """Parse direct and indirect module requirements from go.mod."""
    results: list[RawDependency] = []
    in_require_block = False

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        if in_require_block:
            if stripped.startswith(")"):
                in_require_block = False
                continue
            code_part, _, comment_part = stripped.partition("//")
            match = _GO_REQUIRE_LINE_RE.match(code_part.strip())
            if match:
                is_indirect = "indirect" in comment_part.lower()
                results.append(
                    RawDependency(
                        name=match.group(1),
                        ecosystem="go",
                        version=match.group(2),
                        is_direct=not is_indirect,
                        manifest=manifest,
                        source="proxy.golang.org",
                        is_lockfile=True,
                    )
                )
            continue

        if stripped.startswith("require") and "(" in stripped:
            in_require_block = True
            continue
        if stripped.startswith("require "):
            code_part, _, comment_part = stripped.partition("//")
            match = _GO_REQUIRE_SINGLE_RE.match(code_part.strip())
            if match:
                is_indirect = "indirect" in comment_part.lower()
                results.append(
                    RawDependency(
                        name=match.group(1),
                        ecosystem="go",
                        version=match.group(2),
                        is_direct=not is_indirect,
                        manifest=manifest,
                        source="proxy.golang.org",
                        is_lockfile=True,
                    )
                )

    return results


def parse_go_sum(text: str, manifest: str) -> list[RawDependency]:
    """Parse deduplicated module versions from go.sum."""
    seen: set[tuple[str, str]] = set()
    results: list[RawDependency] = []

    for raw_line in text.splitlines():
        parts = raw_line.strip().split()
        if len(parts) < 2:
            continue
        mod_name = parts[0]
        ver = parts[1].removesuffix("/go.mod")
        key = (mod_name, ver)
        if key in seen:
            continue
        seen.add(key)
        results.append(
            RawDependency(
                name=mod_name,
                ecosystem="go",
                version=ver,
                is_direct=False,
                manifest=manifest,
                source="proxy.golang.org",
                is_lockfile=True,
            )
        )
    return results


def parse_cargo_toml(text: str, manifest: str) -> list[RawDependency]:
    """Parse direct dependencies from Cargo.toml."""
    data = tomllib.loads(text)
    results: list[RawDependency] = []

    tables: list[object] = [
        data.get("dependencies"),
        data.get("dev-dependencies"),
        data.get("build-dependencies"),
    ]
    workspace = data.get("workspace")
    if isinstance(workspace, dict):
        tables.append(workspace.get("dependencies"))

    for table in tables:
        if not isinstance(table, dict):
            continue
        for key, spec in table.items():
            pkg_name = key
            ver = "unpinned"
            if isinstance(spec, str):
                ver = _clean_version_spec(spec)
            elif isinstance(spec, dict):
                if isinstance(spec.get("package"), str) and spec["package"].strip():
                    pkg_name = spec["package"].strip()
                if isinstance(spec.get("version"), str):
                    ver = _clean_version_spec(spec["version"])
                elif spec.get("workspace") is True:
                    ver = "workspace"
                elif isinstance(spec.get("path"), str):
                    continue
            results.append(
                RawDependency(
                    name=pkg_name,
                    ecosystem="crates",
                    version=ver,
                    is_direct=True,
                    manifest=manifest,
                    source="crates.io",
                )
            )
    return results


def parse_cargo_lock(text: str, manifest: str) -> list[RawDependency]:
    """Parse resolved external crates from Cargo.lock."""
    data = tomllib.loads(text)
    packages = data.get("package")
    if not isinstance(packages, list):
        return []
    results: list[RawDependency] = []
    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        source = pkg.get("source")
        if not isinstance(source, str) or not source.strip():
            continue
        name = pkg.get("name")
        version = pkg.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        source_host = "crates.io" if "crates.io" in source else _extract_host(source)
        results.append(
            RawDependency(
                name=name.strip(),
                ecosystem="crates",
                version=version.strip(),
                is_direct=False,
                manifest=manifest,
                source=source_host or "crates.io",
                is_lockfile=True,
            )
        )
    return results


def parse_pom_xml(text: str, manifest: str) -> list[RawDependency]:
    """Parse Maven pom.xml dependencies safely (rejecting DOCTYPE/ENTITY declarations)."""
    if _XML_DANGEROUS_RE.search(text):
        raise ValueError("Unsafe XML DTD/ENTITY declaration rejected.")
    root = ET.fromstring(text)

    def _strip_ns(tag: str) -> str:
        return tag.rsplit("}", 1)[-1] if "}" in tag else tag

    props: dict[str, str] = {}
    for child in root:
        if _strip_ns(child.tag) == "properties":
            for prop in child:
                if prop.text and prop.text.strip():
                    props[_strip_ns(prop.tag)] = prop.text.strip()

    def _resolve_prop(val: str) -> str:
        return _XML_PROP_RE.sub(lambda m: props.get(m.group(1), m.group(0)), val)

    results: list[RawDependency] = []
    for elem in root.iter():
        if _strip_ns(elem.tag) != "dependency":
            continue
        group_id = ""
        artifact_id = ""
        version = ""
        for sub in elem:
            sub_tag = _strip_ns(sub.tag)
            sub_text = (sub.text or "").strip()
            if sub_tag == "groupId":
                group_id = sub_text
            elif sub_tag == "artifactId":
                artifact_id = sub_text
            elif sub_tag == "version":
                version = _resolve_prop(sub_text)
        if group_id and artifact_id:
            results.append(
                RawDependency(
                    name=f"{group_id}:{artifact_id}",
                    ecosystem="maven",
                    version=version or "unpinned",
                    is_direct=True,
                    manifest=manifest,
                    source="repo1.maven.org",
                )
            )
    return results


def parse_build_gradle(text: str, manifest: str) -> list[RawDependency]:
    """Parse Groovy or Kotlin DSL build.gradle(.kts) coordinates."""
    results: list[RawDependency] = []
    seen: set[tuple[str, str]] = set()

    for match in _GRADLE_STR_RE.finditer(text):
        coord = f"{match.group(1)}:{match.group(2)}"
        ver = match.group(3).strip()
        if (coord, ver) not in seen:
            seen.add((coord, ver))
            results.append(
                RawDependency(
                    name=coord,
                    ecosystem="maven",
                    version=ver,
                    is_direct=True,
                    manifest=manifest,
                    source="repo1.maven.org",
                )
            )

    for match in _GRADLE_MAP_RE.finditer(text):
        coord = f"{match.group(1)}:{match.group(2)}"
        ver = (match.group(3) or "unpinned").strip()
        if (coord, ver) not in seen:
            seen.add((coord, ver))
            results.append(
                RawDependency(
                    name=coord,
                    ecosystem="maven",
                    version=ver,
                    is_direct=True,
                    manifest=manifest,
                    source="repo1.maven.org",
                )
            )
    return results


def _split_container_image(image_ref: str) -> tuple[str, str, str] | None:
    """Split an OCI image reference into (image_name, tag_or_digest, registry_host)."""
    cleaned = image_ref.strip().strip('"').strip("'")
    if not cleaned or cleaned.lower() == "scratch" or cleaned.startswith("$"):
        return None

    digest = ""
    if "@" in cleaned:
        cleaned, digest = cleaned.split("@", 1)

    last_slash = cleaned.rfind("/")
    last_colon = cleaned.rfind(":")
    has_tag = last_colon > last_slash
    if has_tag:
        image_name = cleaned[:last_colon]
        tag = cleaned[last_colon + 1 :]
    else:
        image_name = cleaned
        tag = ""

    if digest and has_tag:
        ver = f"{tag}@{digest[:12]}"
    elif digest:
        ver = digest[:19]
    else:
        ver = tag or "latest"

    first_seg = image_name.split("/", 1)[0]
    registry = first_seg if ("." in first_seg or ":" in first_seg) else "docker.io"
    return image_name, ver, registry


def parse_containerfile(text: str, manifest: str) -> list[RawDependency]:
    """Parse external base images from Containerfile / Dockerfile FROM lines."""
    results: list[RawDependency] = []
    stages: set[str] = set()

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        match = _FROM_RE.match(line)
        if not match:
            continue
        tokens = match.group(1).split()
        idx = 0
        while idx < len(tokens) and tokens[idx].startswith("--"):
            idx += 1
        if idx >= len(tokens):
            continue
        image_ref = tokens[idx]
        is_prior_stage = image_ref.lower() in stages
        if idx + 2 < len(tokens) and tokens[idx + 1].upper() == "AS":
            stages.add(tokens[idx + 2].lower())
        if is_prior_stage:
            continue
        parsed = _split_container_image(image_ref)
        if parsed is None:
            continue
        image_name, ver, registry = parsed
        results.append(
            RawDependency(
                name=image_name,
                ecosystem="containers",
                version=ver,
                is_direct=True,
                manifest=manifest,
                source=registry,
                is_lockfile=True,
            )
        )
    return results


def parse_compose_yml(text: str, manifest: str) -> list[RawDependency]:
    """Parse container image: lines from compose.yml / docker-compose.yml."""
    results: list[RawDependency] = []
    for raw_line in text.splitlines():
        stripped_comment = raw_line.split(" #", 1)[0]
        if stripped_comment.lstrip().startswith("#"):
            continue
        match = _COMPOSE_IMAGE_RE.match(stripped_comment)
        if not match:
            continue
        parsed = _split_container_image(match.group(1))
        if parsed is None:
            continue
        image_name, ver, registry = parsed
        results.append(
            RawDependency(
                name=image_name,
                ecosystem="containers",
                version=ver,
                is_direct=True,
                manifest=manifest,
                source=registry,
                is_lockfile=True,
            )
        )
    return results


class _CdnHtmlParser(HTMLParser):
    """Extract external https:// script src and link href attributes safely."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower not in {"script", "link"}:
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        url = attr_map.get("src") if tag_lower == "script" else attr_map.get("href")
        if not url or not url.lower().startswith("https://"):
            return
        if tag_lower == "link":
            rel = attr_map.get("rel", "").lower()
            if rel in {"canonical", "alternate", "author", "license", "prev", "next", "preconnect"}:
                return
        self.urls.append(url)


def _describe_cdn_url(url: str) -> tuple[str, str, str] | None:
    """Convert an external https:// CDN URL into (name, version, host)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"}:
        return None
    path = parsed.path or ""

    if "jsdelivr.net" in host:
        m = _CDN_JSDELIVR_RE.match(path)
        if m:
            return m.group(1), m.group(2), host
    if "unpkg.com" in host:
        m = _CDN_UNPKG_RE.match(path)
        if m:
            return m.group(1), m.group(2), host
    if "cdnjs.cloudflare.com" in host:
        m = _CDN_CDNJS_RE.match(path)
        if m:
            return m.group(1), m.group(2), host

    segments = [seg for seg in path.split("/") if seg]
    tail = segments[-1] if segments else host
    ver_match = re.search(r"(\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9.]+)?)", path)
    version = ver_match.group(1) if ver_match else "external"
    name = f"{host}/{tail}" if tail != host else host
    return name[:120], version, host


def parse_html_cdn(text: str, manifest: str) -> list[RawDependency]:
    """Parse external https:// CDN script/stylesheet references from HTML files."""
    parser = _CdnHtmlParser()
    parser.feed(text)
    results: list[RawDependency] = []
    seen: set[tuple[str, str]] = set()
    for url in parser.urls:
        described = _describe_cdn_url(url)
        if described is None:
            continue
        name, ver, host = described
        if (name, ver) in seen:
            continue
        seen.add((name, ver))
        results.append(
            RawDependency(
                name=name,
                ecosystem="cdn",
                version=ver,
                is_direct=True,
                manifest=manifest,
                source=host,
                is_lockfile=True,
            )
        )
    return results
