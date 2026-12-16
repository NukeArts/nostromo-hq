"""Security regression tests for TKT-0354 (CWE-200: dependency URL credential redaction)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.cve_osv import build_osv_query, clean_query_version
from nostromo_hq.collectors.cve_researcher import CveResearcherManager
from nostromo_hq.collectors.dependencies import collect_dependencies
from nostromo_hq.collectors.dependencies_parsers import (
    _extract_host,
    _parse_pep508,
    build_purl,
    is_concrete_version,
    parse_package_json,
    parse_package_lock_json,
    parse_pyproject_toml,
    parse_requirements_txt,
    parse_uv_lock,
)
from nostromo_hq.collectors.dependencies_parsers_extra import parse_cargo_lock
from nostromo_hq.models.dependencies import DependencyPackage
from tests._test_helpers import make_settings


class _RecordingHttpResponse:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": "application/json"}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> _RecordingHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        self._buf.close()


def test_parse_pep508_direct_url_redacts_credentials_to_unpinned() -> None:
    assert _parse_pep508(
        "private-pkg @ https://alice:supersecret-cred@private.example.com/org/repo.git"
    ) == ("private-pkg", "unpinned")
    assert _parse_pep508(
        "private-extra[dev,test] @ "
        "git+https://bot:tok-placeholder@git.example.com/repo.git@v1.0"
        ' ; python_version >= "3.11"'
    ) == ("private-extra", "unpinned")

    # Bare credential-bearing or scheme-prefixed URLs are rejected rather than parsed as packages
    assert _parse_pep508("ssh://alice:supersecret-cred@git.example.com/org/repo.git") is None
    assert _parse_pep508("https://alice:supersecret-cred@private.example.com/pkg.whl") is None
    assert _parse_pep508("file:///var/private/secret-wheel.whl") is None

    pyproject_deps = parse_pyproject_toml(
        """
[project]
name = "demo"
dependencies = [
    "private-pkg @ https://alice:supersecret-cred@private.example.com/org/repo.git",
    "requests==2.32.3",
]
""",
        "pyproject.toml",
    )
    by_name = {d.name: d for d in pyproject_deps}
    assert by_name["private-pkg"].version == "unpinned"
    assert by_name["requests"].version == "2.32.3"
    assert all("supersecret-cred" not in f"{d.name}:{d.version}:{d.source}" for d in pyproject_deps)

    req_deps = parse_requirements_txt(
        "\n".join(
            [
                "internal-lib @ https://bob:req-secret-val@pypi.example.com/internal-lib.whl",
                "ssh://bob:req-secret-val@git.example.com/org/repo.git",
                "httpx==0.27.2",
            ]
        ),
        "requirements.txt",
    )
    req_map = {d.name: d for d in req_deps}
    assert list(req_map) == ["internal-lib", "httpx"]
    assert req_map["internal-lib"].version == "unpinned"
    assert req_map["httpx"].version == "0.27.2"
    assert all("req-secret-val" not in f"{d.name}:{d.version}:{d.source}" for d in req_deps)


def test_extract_host_strips_userinfo_and_rejects_malformed_credentials() -> None:
    assert (
        _extract_host("https://user:supersecret@private.example.com:8443/pkg.tgz")
        == "private.example.com"
    )
    assert (
        _extract_host("git+https://deploy:token-val@GIT.EXAMPLE.ORG/team/repo.git#rev")
        == "git.example.org"
    )
    assert _extract_host("registry+https://ci:tok@Crates.Example.Net/index") == "crates.example.net"

    # Malformed or schemeless credential strings must return None (never raw url_or_ref[:120])
    for malformed in (
        "user:supersecret@private.example.com/pkg.tgz",
        "https://user:supersecret@:8443/pkg.tgz",
        "https://user:supersecret@[bad/pkg.tgz",
        "git@git.example.com:org/private.git",
        "file:///tmp/secret-token",
        "",
        None,
    ):
        assert _extract_host(malformed) is None


def test_lockfile_and_manifest_parsers_redact_credential_urls() -> None:
    uv_items, _ = parse_uv_lock(
        """
version = 1

[[package]]
name = "priv-reg-pkg"
version = "1.2.3"
source = { registry = "https://user:uv-secret-1@pypi.example.com:8443/simple" }

[[package]]
name = "priv-git-pkg"
version = "0.4.0"
source = { git = "https://bot:uv-secret-2@git.example.com/org/pkg.git" }

[[package]]
name = "priv-malformed-pkg"
version = "0.5.0"
source = { url = "user:uv-secret-3@broken.example.com/pkg.whl" }
""",
        "uv.lock",
    )
    uv_map = {d.name: d for d in uv_items}
    assert uv_map["priv-reg-pkg"].source == "pypi.example.com"
    assert uv_map["priv-git-pkg"].source == "git.example.com"
    assert uv_map["priv-malformed-pkg"].source == "pypi.org"
    assert all("uv-secret" not in str(d) for d in uv_items)

    pkg_json_items = parse_package_json(
        json.dumps(
            {
                "dependencies": {
                    "priv-tarball": "https://user:npm-secret-1@npm.example.com/priv.tgz",
                    "priv-git": "git+https://bot:npm-secret-2@git.example.com/org/lib.git",
                    "normal-pkg": "^1.4.0",
                }
            }
        ),
        "package.json",
    )
    pkg_json_map = {d.name: d for d in pkg_json_items}
    assert pkg_json_map["priv-tarball"].version == "unpinned"
    assert pkg_json_map["priv-git"].version == "unpinned"
    assert pkg_json_map["normal-pkg"].version == "^1.4.0"
    assert all("npm-secret" not in str(d) for d in pkg_json_items)

    v3_items, _ = parse_package_lock_json(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "node_modules/priv-v3": {
                        "version": "2.1.0",
                        "resolved": "https://user:npm-secret-3@npm.example.com:8443/priv-v3.tgz",
                    },
                    "node_modules/priv-v3-urlver": {
                        "version": "https://user:npm-secret-4@npm.example.com/priv.tgz",
                        "resolved": "user:npm-secret-5@npm.example.com/priv.tgz",
                    },
                },
            }
        ),
        "package-lock.json",
    )
    v3_map = {d.name: d for d in v3_items}
    assert v3_map["priv-v3"].source == "npm.example.com"
    assert v3_map["priv-v3"].version == "2.1.0"
    assert v3_map["priv-v3-urlver"].version == "unpinned"
    assert v3_map["priv-v3-urlver"].source == "registry.npmjs.org"
    assert all("npm-secret" not in str(d) for d in v3_items)

    v1_items, _ = parse_package_lock_json(
        json.dumps(
            {
                "lockfileVersion": 1,
                "dependencies": {
                    "priv-v1": {
                        "version": "https://user:npm-secret-6@npm.example.com/priv-v1.tgz",
                        "resolved": "https://user:npm-secret-6@npm.example.com/priv-v1.tgz",
                    }
                },
            }
        ),
        "package-lock.json",
    )
    assert len(v1_items) == 1
    assert v1_items[0].version == "unpinned"
    assert v1_items[0].source == "npm.example.com"
    assert "npm-secret-6" not in str(v1_items[0])

    cargo_items = parse_cargo_lock(
        """
version = 3

[[package]]
name = "priv-crate"
version = "0.9.1"
source = "git+https://user:cargo-secret-1@git.example.com/org/priv-crate.git#abcdef"
""",
        "Cargo.lock",
    )
    assert len(cargo_items) == 1
    assert cargo_items[0].source == "git.example.com"
    assert "cargo-secret-1" not in str(cargo_items[0])


def test_is_concrete_version_and_osv_query_reject_url_and_credential_strings() -> None:
    bad_versions = (
        "https://user:supersecret@private.example.com/repo.git",
        "git+https://token@git.example.com/org/repo.git",
        "user:supersecret@private.example.com/pkg.tgz",
        "org/repo",
        "1.0.0@sha256:abcdef",
        "unpinned",
        "*",
        "",
    )
    for bad in bad_versions:
        assert is_concrete_version(bad) is False
        assert clean_query_version("pypi", bad) is None
        assert clean_query_version("npm", bad) is None
        assert clean_query_version("go", bad) is None
        assert build_purl("pypi", "private-pkg", bad) == "pkg:pypi/private-pkg"

        pkg = DependencyPackage(
            name="private-pkg",
            normalized_name="private-pkg",
            ecosystem="pypi",
            versions=[bad],
            projects=["demo"],
            manifests=["pyproject.toml"],
            purl="pkg:pypi/private-pkg",
        )
        assert build_osv_query(pkg, bad) is None

    assert is_concrete_version("2.32.3") is True
    assert clean_query_version("pypi", "==2.32.3") == "2.32.3"
    assert clean_query_version("go", "1.10.0") == "v1.10.0"


def test_exports_and_osv_scan_never_leak_embedded_credentials(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    proj = ws / "cred-proj"
    proj.mkdir()

    sentinels = (
        "pep508-secret-alpha",
        "uvlock-secret-beta",
        "npmlock-secret-gamma",
        "cargo-secret-delta",
    )

    (proj / "pyproject.toml").write_text(
        f"""
[project]
name = "cred-proj"
version = "0.1.0"
dependencies = [
    "private-lib @ https://alice:{sentinels[0]}@private.example.com/org/private-lib.git",
    "requests==2.32.3",
]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (proj / "uv.lock").write_text(
        f"""
version = 1

[[package]]
name = "cred-proj"
version = "0.1.0"
source = {{ virtual = "." }}
dependencies = [{{ name = "private-lib" }}, {{ name = "requests" }}]

[[package]]
name = "requests"
version = "2.32.3"
source = {{ registry = "https://ci:{sentinels[1]}@pypi.example.com:8443/simple" }}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (proj / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"dependencies": {"priv-js": "^1.0.0"}},
                    "node_modules/priv-js": {
                        "version": "1.0.2",
                        "resolved": f"https://ci:{sentinels[2]}@npm.example.com:8443/priv-js.tgz",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    (proj / "Cargo.lock").write_text(
        f"""
version = 3

[[package]]
name = "priv-rs"
version = "0.2.0"
source = "git+https://ci:{sentinels[3]}@git.example.com/org/priv-rs.git#123456"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        ensure_workspace=True,
        systemd_user_dir=tmp_path / "systemd-user",
    )

    # 1. Direct collector check
    payload = collect_dependencies(settings)
    payload_text = payload.model_dump_json()
    for secret in sentinels:
        assert secret not in payload_text

    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}
    assert pkg_map[("pypi", "private-lib")].versions == ["unpinned"]
    assert pkg_map[("pypi", "requests")].source == "pypi.example.com"
    assert pkg_map[("npm", "priv-js")].source == "npm.example.com"
    assert pkg_map[("crates", "priv-rs")].source == "git.example.com"

    # 2. HTTP API + CycloneDX + CSV exports
    app = create_app(settings)
    client = TestClient(app)

    api_resp = client.get("/api/dependencies")
    assert api_resp.status_code == 200
    for secret in sentinels:
        assert secret not in api_resp.text

    cdx_resp = client.get("/api/dependencies/export", params={"format": "cyclonedx"})
    assert cdx_resp.status_code == 200
    for secret in sentinels:
        assert secret not in cdx_resp.text
    cdx_doc = cdx_resp.json()
    priv_comp = next(c for c in cdx_doc["components"] if c["name"] == "private-lib")
    assert priv_comp["version"] == "unpinned"
    assert priv_comp["purl"] == "pkg:pypi/private-lib"

    csv_resp = client.get("/api/dependencies/export", params={"format": "csv"})
    assert csv_resp.status_code == 200
    for secret in sentinels:
        assert secret not in csv_resp.text
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    rows_by_pkg = {r["Package"]: r for r in rows}
    assert rows_by_pkg["private-lib"]["Version"] == "unpinned"
    assert rows_by_pkg["requests"]["Source"] == "pypi.example.com"
    assert rows_by_pkg["priv-js"]["Source"] == "npm.example.com"
    assert rows_by_pkg["priv-rs"]["Source"] == "git.example.com"

    # 3. Outbound OSV.dev querybatch payload contains zero credentials and omits unpinned URL dep
    sent_bodies: list[str] = []

    def _recording_opener(req: Any, timeout: float = 15.0) -> _RecordingHttpResponse:
        body_text = (req.data or b"").decode("utf-8", errors="replace")
        sent_bodies.append(body_text)
        data = json.loads(body_text) if body_text else {}
        return _RecordingHttpResponse(
            json.dumps({"results": [{} for _ in data.get("queries", [])]}).encode("utf-8")
        )

    mgr = CveResearcherManager(settings, opener=_recording_opener, query_systemd=False)
    report = mgr.run_scan_sync(trigger="manual")
    assert report.status == "ok"
    assert len(sent_bodies) >= 1
    combined_outbound = "\n".join(sent_bodies)
    for secret in sentinels:
        assert secret not in combined_outbound
    assert "private-lib" not in combined_outbound
