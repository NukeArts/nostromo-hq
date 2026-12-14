"""Unit, API, security, SBOM export, and Node VM UI tests for TKT-0142."""

from __future__ import annotations

import csv
import io
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.dependencies import (
    DependenciesError,
    build_cyclonedx_sbom,
    build_dependencies_csv,
    collect_dependencies,
)
from nostromo_hq.collectors.dependencies_sbom import csv_safe_cell
from nostromo_hq.config import DashboardSettings

STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _find_node_binary() -> str | None:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _make_settings(tmp_path: Path, workspace_dir: Path) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=workspace_dir,
        telemetry_file=tmp_path / "runs.jsonl",
        metrics_history_db=tmp_path / "metrics.sqlite",
        metrics_sample_interval_sec=0.0,
        security_loops_dir=tmp_path / "sec-loops",
        refactor_loops_dir=tmp_path / "ref-loops",
    )


def _create_polyglot_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()

    # Project 1: Python (pyproject + uv.lock + requirements) + Container + CDN
    p1 = ws / "alpha-py"
    p1.mkdir()
    (p1 / "pyproject.toml").write_text(
        """
[project]
name = "alpha-py"
version = "1.0.0"
dependencies = [
    "FastAPI>=0.110.0",
    "PyYAML>=6.0",
    "foo_bar>=1.0",
]

[project.optional-dependencies]
extra = ["httpx>=0.27"]

[dependency-groups]
dev = ["pytest>=8.0"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p1 / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "alpha-py"
version = "1.0.0"
source = { virtual = "." }
dependencies = [
    { name = "fastapi" },
    { name = "pyyaml" },
]

[[package]]
name = "fastapi"
version = "0.115.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "starlette"
version = "0.41.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "pyyaml"
version = "6.0.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "foo-bar"
version = "1.2.0"
source = { registry = "https://pypi.org/simple" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p1 / "Containerfile").write_text(
        """
FROM python:3.13-slim AS builder
FROM builder AS runtime
FROM scratch
FROM ghcr.io/acme/helper:1.2.3
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p1 / "index.html").write_text(
        """
<!doctype html>
<html>
<head>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css">
  <link rel="canonical" href="https://example.com/home">
  <script src="https://unpkg.com/htmx.org@2.0.2/dist/htmx.min.js"></script>
  <script src="/static/local.js"></script>
  <script src="https://localhost:8080/dev.js"></script>
</head>
</html>
""".strip()
        + "\n",
        encoding="utf-8",
    )

    # Project 2: Python drift (pyyaml 6.0.2, foo-bar 2.0.0) + npm + Go + Rust + Maven + compose
    p2 = ws / "beta-polyglot"
    p2.mkdir()
    (p2 / "requirements.txt").write_text(
        """
# Comment line
-r other.txt
pyyaml==6.0.2
foo-bar==2.0.0
requests==2.32.3
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "package.json").write_text(
        json.dumps(
            {
                "name": "beta-web",
                "dependencies": {"react": "^18.2.0", "@scope/ui": "^1.0.0"},
                "devDependencies": {"vitest": "^2.0.0"},
            }
        ),
        encoding="utf-8",
    )
    (p2 / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"dependencies": {"react": "^18.2.0"}},
                    "node_modules/react": {
                        "version": "18.3.1",
                        "resolved": "https://registry.npmjs.org/react/-/react-18.3.1.tgz",
                    },
                    "node_modules/loose-envify": {
                        "version": "1.4.0",
                        "resolved": "https://registry.npmjs.org/loose-envify/-/loose-envify-1.4.0.tgz",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    (p2 / "go.mod").write_text(
        """
module example.com/beta

go 1.23

require (
    github.com/gin-gonic/gin v1.10.0
    golang.org/x/sys v0.25.0 // indirect
)
require github.com/google/uuid v1.6.0
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "go.sum").write_text(
        """
github.com/gin-gonic/gin v1.10.0 h1:abc=
github.com/gin-gonic/gin v1.10.0/go.mod h1:def=
gopkg.in/yaml.v3 v3.0.1 h1:ghi=
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "Cargo.toml").write_text(
        """
[package]
name = "beta-rs"
version = "0.1.0"

[dependencies]
serde = "1.0"
my_alias = { package = "tokio", version = "1.40" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "Cargo.lock").write_text(
        """
version = 3

[[package]]
name = "beta-rs"
version = "0.1.0"

[[package]]
name = "serde"
version = "1.0.210"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "syn"
version = "2.0.79"
source = "registry+https://github.com/rust-lang/crates.io-index"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "pom.xml").write_text(
        """
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <properties>
    <jackson.version>2.17.2</jackson.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>com.fasterxml.jackson.core</groupId>
      <artifactId>jackson-databind</artifactId>
      <version>${jackson.version}</version>
    </dependency>
  </dependencies>
</project>
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "build.gradle.kts").write_text(
        """
dependencies {
    implementation("org.slf4j:slf4j-api:2.0.16")
    testImplementation(group: 'junit', name: 'junit', version: '4.13.2')
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p2 / "compose.yml").write_text(
        """
services:
  db:
    image: postgres:16-alpine
  app:
    image: python:3.12-slim
""".strip()
        + "\n",
        encoding="utf-8",
    )

    # Project 3: pnpm + yarn lockfiles + cdnjs
    p3 = ws / "gamma-js"
    p3.mkdir()
    (p3 / "pnpm-lock.yaml").write_text(
        """
lockfileVersion: '9.0'
importers:
  .:
    dependencies:
      zod:
        specifier: ^3.23.0
        version: 3.23.8
packages:
  zod@3.23.8:
    resolution: {integrity: sha512-abc}
  /@types/node@20.14.0:
    resolution: {integrity: sha512-def}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p3 / "yarn.lock").write_text(
        """
# yarn lockfile v1

"lodash@^4.17.20", "lodash@^4.17.21":
  version "4.17.21"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (p3 / "page.html").write_text(
        '<script src="https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"></script>\n',
        encoding="utf-8",
    )

    return ws


def test_polyglot_parsing_direct_vs_transitive_and_pep503_drift(tmp_path: Path) -> None:
    ws = _create_polyglot_workspace(tmp_path)
    settings = _make_settings(tmp_path, ws)
    payload = collect_dependencies(settings)

    assert payload.status == "ok"
    assert payload.summary.projects_scanned == 3
    assert payload.summary.advisory_count == 0

    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}

    # PyPI direct vs transitive & lockfile reconciliation (no false self-drift)
    fastapi = pkg_map[("pypi", "fastapi")]
    assert fastapi.versions == ["0.115.0"]
    assert fastapi.is_direct is True
    assert fastapi.has_version_drift is False

    starlette = pkg_map[("pypi", "starlette")]
    assert starlette.versions == ["0.41.0"]
    assert starlette.is_direct is False

    # PEP-503 normalization drift: PyYAML vs pyyaml and foo_bar vs foo-bar
    pyyaml = pkg_map[("pypi", "pyyaml")]
    assert pyyaml.versions == ["6.0.1", "6.0.2"]
    assert pyyaml.has_version_drift is True
    assert pyyaml.projects == ["alpha-py", "beta-polyglot"]

    foobar = pkg_map[("pypi", "foo-bar")]
    assert foobar.versions == ["1.2.0", "2.0.0"]
    assert foobar.has_version_drift is True

    # npm (package-lock + pnpm + yarn)
    assert pkg_map[("npm", "react")].versions == ["18.3.1"]
    assert pkg_map[("npm", "react")].is_direct is True
    assert pkg_map[("npm", "loose-envify")].is_direct is False
    assert pkg_map[("npm", "zod")].versions == ["3.23.8"]
    assert pkg_map[("npm", "zod")].is_direct is True
    assert pkg_map[("npm", "@types/node")].versions == ["20.14.0"]
    assert pkg_map[("npm", "lodash")].versions == ["4.17.21"]

    # Go (direct vs indirect + go.sum)
    assert pkg_map[("go", "github.com/gin-gonic/gin")].is_direct is True
    assert pkg_map[("go", "github.com/google/uuid")].is_direct is True
    assert pkg_map[("go", "golang.org/x/sys")].is_direct is False
    assert pkg_map[("go", "gopkg.in/yaml.v3")].is_direct is False

    # crates.io (local workspace crate excluded, direct vs transitive preserved)
    assert ("crates", "beta-rs") not in pkg_map
    assert pkg_map[("crates", "serde")].versions == ["1.0.210"]
    assert pkg_map[("crates", "serde")].is_direct is True
    assert pkg_map[("crates", "syn")].is_direct is False
    assert pkg_map[("crates", "tokio")].is_direct is True

    # Maven + Gradle
    assert pkg_map[("maven", "com.fasterxml.jackson.core:jackson-databind")].versions == ["2.17.2"]
    assert pkg_map[("maven", "org.slf4j:slf4j-api")].versions == ["2.0.16"]
    assert pkg_map[("maven", "junit:junit")].versions == ["4.13.2"]

    # Containers (drift on python 3.12-slim vs 3.13-slim; scratch & multi-stage skipped)
    python_img = pkg_map[("containers", "python")]
    assert python_img.versions == ["3.12-slim", "3.13-slim"]
    assert python_img.has_version_drift is True
    assert ("containers", "builder") not in pkg_map
    assert ("containers", "scratch") not in pkg_map
    assert pkg_map[("containers", "postgres")].versions == ["16-alpine"]
    assert pkg_map[("containers", "ghcr.io/acme/helper")].source == "ghcr.io"

    # CDN (jsdelivr, unpkg, cdnjs; localhost & canonical excluded)
    assert pkg_map[("cdn", "bootstrap")].versions == ["5.3.3"]
    assert pkg_map[("cdn", "htmx.org")].versions == ["2.0.2"]
    assert pkg_map[("cdn", "marked")].versions == ["12.0.2"]
    assert all("localhost" not in p.name for p in payload.packages if p.ecosystem == "cdn")
    assert all("example.com" not in p.name for p in payload.packages if p.ecosystem == "cdn")

    # Summary counts consistent
    assert payload.summary.version_drift_count >= 3
    assert payload.summary.unique_packages == len(payload.packages)
    assert (
        payload.summary.total_direct + payload.summary.total_transitive
        == payload.summary.unique_packages
    )


def test_security_symlink_xxe_malformed_oversized_and_depth_bounds(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()

    # External secret file outside workspace
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_req = outside / "requirements.txt"
    outside_req.write_text("leaked-secret-pkg==9.9.9\n", encoding="utf-8")

    # Symlinked top-level project dir escaping workspace
    (ws / "evil-link-proj").symlink_to(outside)

    proj = ws / "safe-proj"
    proj.mkdir()
    (proj / "requirements.txt").write_text("legit-pkg==1.0.0\n", encoding="utf-8")

    # Symlinked manifest inside project
    (proj / "requirements-evil.txt").symlink_to(outside_req)

    # Symlinked subdir inside project
    (proj / "linked-sub").symlink_to(outside)

    # Ignored build/hidden directories
    nm = proj / "node_modules" / "ignored-pkg"
    nm.mkdir(parents=True)
    (nm / "package.json").write_text('{"dependencies": {"should-ignore": "1.0.0"}}')
    venv = proj / ".venv"
    venv.mkdir()
    (venv / "requirements.txt").write_text("venv-ignored==1.0.0\n")

    # Malformed manifests + XXE entity expansion bomb in pom.xml
    (proj / "pyproject.toml").write_text("[project\nbroken toml!!!", encoding="utf-8")
    (proj / "package.json").write_text("{not valid json", encoding="utf-8")
    (proj / "pom.xml").write_text(
        """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">
]>
<project><dependencies><dependency><groupId>x</groupId><artifactId>y</artifactId><version>&lol2;</version></dependency></dependencies></project>
""",
        encoding="utf-8",
    )

    # Oversized manifest (> custom 1024 byte cap)
    (proj / "requirements-huge.txt").write_text("huge-pkg==1.0.0\n" * 200, encoding="utf-8")

    # Deeply nested manifest beyond max_depth=2
    deep = proj / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    (deep / "requirements.txt").write_text("too-deep==1.0.0\n", encoding="utf-8")

    settings = _make_settings(tmp_path, ws)
    payload = collect_dependencies(settings, max_file_bytes=1024, max_depth=2)

    assert payload.status == "ok"
    assert [p.project for p in payload.projects] == ["safe-proj"]
    names = {p.normalized_name for p in payload.packages}
    assert names == {"legit-pkg"}
    assert any("oversized" in w.lower() for w in payload.warnings)
    assert any("malformed" in w.lower() for w in payload.warnings)

    # Path traversal & invalid project names rejected with 400; missing with 404
    for bad in ("../outside", "safe-proj/sub", ".hidden", ""):
        with pytest.raises(DependenciesError) as exc_info:
            collect_dependencies(settings, project=bad or "..")
        assert exc_info.value.status_code == 400

    with pytest.raises(DependenciesError) as missing_exc:
        collect_dependencies(settings, project="does-not-exist")
    assert missing_exc.value.status_code == 404


def test_api_endpoints_and_sbom_exports_with_csv_injection_guard(tmp_path: Path) -> None:
    ws = _create_polyglot_workspace(tmp_path)
    # Add a project with CSV-formula-like package/CDN strings to verify formula neutralization
    evil_proj = ws / "delta-csv"
    evil_proj.mkdir()
    (evil_proj / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {
                    "=cmd|' /C calc'!A0": "1.0.0",
                    "+sum(1,2)": "2.0.0",
                    "-evil": "3.0.0",
                    "@scope/pkg": "4.0.0",
                }
            }
        ),
        encoding="utf-8",
    )

    settings = _make_settings(tmp_path, ws)
    app = create_app(settings)
    client = TestClient(app)

    # Fleet GET /api/dependencies
    resp = client.get("/api/dependencies")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["summary"]["projects_scanned"] == 4
    assert body["summary"]["advisory_count"] == 0

    # Project filter GET /api/dependencies?project=alpha-py
    resp_proj = client.get("/api/dependencies", params={"project": "alpha-py"})
    assert resp_proj.status_code == 200
    proj_body = resp_proj.json()
    assert proj_body["project_filter"] == "alpha-py"
    assert [p["project"] for p in proj_body["projects"]] == ["alpha-py"]

    # Invalid & missing project errors
    assert client.get("/api/dependencies", params={"project": "../etc"}).status_code == 400
    assert client.get("/api/dependencies", params={"project": "nope-proj"}).status_code == 404

    # CycloneDX 1.5 JSON export
    cdx_resp = client.get("/api/dependencies/export", params={"format": "cyclonedx"})
    assert cdx_resp.status_code == 200
    assert "attachment" in cdx_resp.headers["content-disposition"]
    assert cdx_resp.headers["x-content-type-options"] == "nosniff"
    assert cdx_resp.headers["cache-control"] == "no-store"
    cdx = cdx_resp.json()
    assert cdx["bomFormat"] == "CycloneDX"
    assert cdx["specVersion"] == "1.5"
    assert cdx["serialNumber"].startswith("urn:uuid:")
    assert len(cdx["components"]) > 0
    assert any(c["purl"].startswith("pkg:pypi/fastapi@0.115.0") for c in cdx["components"])
    assert any(c["type"] == "container" for c in cdx["components"])

    # Filtered CycloneDX export
    cdx_drift = client.get(
        "/api/dependencies/export",
        params={"format": "cyclonedx", "drift_only": "true", "ecosystem": "pypi"},
    )
    assert cdx_drift.status_code == 200
    cdx_drift_doc = cdx_drift.json()
    assert len(cdx_drift_doc["components"]) >= 2
    assert all(
        any(p["name"] == "nostromo:ecosystem" and p["value"] == "pypi" for p in c["properties"])
        for c in cdx_drift_doc["components"]
    )

    # Invalid ecosystem or project filters return 400 / 404 on export
    assert (
        client.get(
            "/api/dependencies/export", params={"format": "csv", "ecosystem": "bogus"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/dependencies/export", params={"format": "csv", "project": "../etc"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/dependencies/export", params={"format": "csv", "project": "nope-proj"}
        ).status_code
        == 404
    )

    # Project-scoped drift_only export preserves cross-project drift
    cdx_proj_drift = client.get(
        "/api/dependencies/export",
        params={"format": "cyclonedx", "project": "alpha-py", "drift_only": "true"},
    )
    assert cdx_proj_drift.status_code == 200
    assert "nostromo-sbom-alpha-py.cdx.json" in cdx_proj_drift.headers["content-disposition"]
    cdx_proj_names = {c["name"].lower() for c in cdx_proj_drift.json()["components"]}
    assert "pyyaml" in cdx_proj_names
    assert "foo-bar" in cdx_proj_names

    # CSV export with RFC-4180 CRLF and formula neutralization
    csv_resp = client.get(
        "/api/dependencies/export", params={"format": "csv", "project": "delta-csv"}
    )
    assert csv_resp.status_code == 200
    assert "attachment" in csv_resp.headers["content-disposition"]
    assert csv_resp.headers["x-content-type-options"] == "nosniff"
    assert csv_resp.headers["cache-control"] == "no-store"
    assert "\r\n" in csv_resp.text

    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    pkg_cells = {r["Package"] for r in rows}
    assert "'=cmd|' /C calc'!A0" in pkg_cells
    assert "'+sum(1,2)" in pkg_cells
    assert "'-evil" in pkg_cells
    assert "'@scope/pkg" in pkg_cells
    assert csv_safe_cell("  =1+1") == "'  =1+1"
    assert csv_safe_cell("\t=1") == "'\t=1"
    assert csv_safe_cell("normal-pkg") == "normal-pkg"

    # Direct builder smoke test
    direct_payload = collect_dependencies(settings, project="alpha-py")
    assert build_cyclonedx_sbom(direct_payload)["specVersion"] == "1.5"
    assert "Ecosystem,Package," in build_dependencies_csv(direct_payload)


def test_secondary_parser_variants_poetry_v1_lock_yarn_berry_digests_and_cdn(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    proj = ws / "variants"
    proj.mkdir()

    (proj / "pyproject.toml").write_text(
        """
[tool.poetry]
name = "variants"

[tool.poetry.dependencies]
python = "^3.13"
rich = "^13.9.0"

[tool.poetry.group.dev.dependencies]
mypy = { version = "^1.11.0" }
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (proj / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 1,
                "dependencies": {
                    "express": {
                        "version": "4.21.0",
                        "resolved": "https://registry.npmjs.org/express/-/express-4.21.0.tgz",
                        "dependencies": {
                            "accepts": {"version": "1.3.8"},
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (proj / "yarn.lock").write_text(
        """
__metadata:
  version: 8

"dayjs@npm:^1.11.0":
  version: 1.11.13
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (proj / "Dockerfile").write_text(
        "FROM --platform=linux/amd64 docker.io/library/alpine:3.20@sha256:1234567890abcdef\n",
        encoding="utf-8",
    )
    (proj / "index.html").write_text(
        '<link rel="stylesheet" href="https://static.example.org/assets/theme-2.4.1.css">\n',
        encoding="utf-8",
    )

    payload = collect_dependencies(_make_settings(tmp_path, ws))
    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}

    assert "python" not in {p.normalized_name for p in payload.packages if p.ecosystem == "pypi"}
    assert pkg_map[("pypi", "rich")].versions == ["^13.9.0"]
    assert pkg_map[("pypi", "mypy")].versions == ["^1.11.0"]
    assert pkg_map[("npm", "express")].is_direct is True
    assert pkg_map[("npm", "accepts")].is_direct is False
    assert pkg_map[("npm", "dayjs")].versions == ["1.11.13"]
    assert pkg_map[("containers", "docker.io/library/alpine")].versions == ["3.20@sha256:12345"]
    assert pkg_map[("cdn", "static.example.org/theme-2.4.1.css")].versions == ["2.4.1"]
