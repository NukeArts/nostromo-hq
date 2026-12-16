"""Regression tests for TKT-0362: OCI tag-and-digest container pins."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import cve_watchdog
from nostromo_hq.collectors.cve_osv import build_osv_query, clean_query_version
from nostromo_hq.collectors.cve_researcher import CveResearcherManager
from nostromo_hq.collectors.dependencies import collect_dependencies
from nostromo_hq.collectors.dependencies_parsers import (
    build_purl,
    is_concrete_version,
    oci_tag_from_digest_pin,
)
from nostromo_hq.models.cve_researcher import DriftRemediateItem, DriftRemediateRequest
from nostromo_hq.models.dependencies import (
    DependencyEcosystem,
    DependencyPackage,
)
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


def test_oci_tag_from_digest_pin_and_concrete_version_scoping() -> None:
    valid_pins = (
        ("3.19@sha256:abcde", "3.19"),
        (
            "3.19@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "3.19",
        ),
        ("3.19-alpine@sha512:abcdef012345", "3.19-alpine"),
        ("1.25.3-bookworm@sha384:ABCDEF1234", "1.25.3-bookworm"),
        ("latest@sha256:abcdef012345", "latest"),
    )
    non_container_ecosystems: tuple[DependencyEcosystem, ...] = (
        "pypi",
        "npm",
        "go",
        "crates",
        "maven",
        "cdn",
    )

    for pin, expected_tag in valid_pins:
        assert oci_tag_from_digest_pin(pin) == expected_tag
        assert is_concrete_version(pin, "containers") is True
        assert is_concrete_version(pin) is False
        for eco in non_container_ecosystems:
            assert is_concrete_version(pin, eco) is False

    invalid_strings = (
        "user:pass@sha256:abcdef012345",
        "https://user:pass@sha256:abcdef012345",
        "user:pass@registry.example.com/alpine:3.19",
        "https://user:supersecret@private.example.com/repo.git",
        "1.0.0@sha256:abcd",
        "1.0.0@md5:abcdef012345",
        "1.0.0@sha256:zzzzzz",
        "1.0.0@sha256:abcdef/extra",
        "@sha256:abcdef012345",
        "sha256:abcdef012345",
        ".hidden@sha256:abcdef012345",
        "-flag@sha256:abcdef012345",
        "",
    )
    for bad in invalid_strings:
        assert oci_tag_from_digest_pin(bad) is None
        if "@" in bad or "://" in bad or "/" in bad or not bad:
            assert is_concrete_version(bad, "containers") is False
            assert clean_query_version("containers", bad) is None


def test_clean_query_version_build_osv_query_and_purl_for_container_pins() -> None:
    pin = "3.19@sha256:01234"
    assert clean_query_version("containers", pin) == "3.19"
    assert clean_query_version("pypi", pin) is None
    assert build_purl("containers", "alpine", pin) == "pkg:oci/alpine@3.19%40sha256%3A01234"
    assert build_purl("pypi", "requests", pin) == "pkg:pypi/requests"

    # Floating tags with digests must remain excluded from OSV queries
    floating_pin = "latest@sha256:01234"
    assert clean_query_version("containers", floating_pin) is None

    # Crafted credential-like strings must never leak into PURLs or OSV queries
    cred_like = "user:pass@sha256:abcdef012345"
    assert build_purl("containers", "alpine", cred_like) == "pkg:oci/alpine"
    assert clean_query_version("containers", cred_like) is None

    alpine_pkg = DependencyPackage(
        name="alpine",
        normalized_name="alpine",
        ecosystem="containers",
        versions=[pin],
        projects=["proj-a"],
        manifests=["Dockerfile"],
        purl=build_purl("containers", "alpine", pin),
    )
    assert build_osv_query(alpine_pkg, pin) == {"package": {"purl": "pkg:oci/alpine@3.19"}}
    assert build_osv_query(alpine_pkg, floating_pin) is None
    assert build_osv_query(alpine_pkg, cred_like) is None


def test_dockerfile_and_compose_tag_digest_pins_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()

    alpine_319_digest = "0123456789abcdef" * 4
    alpine_320_digest = "a" * 64
    nginx_digest = "fedcba9876543210" * 4
    redis_digest = "1" * 64

    proj_a = ws / "proj-a"
    proj_a.mkdir()
    (proj_a / "Dockerfile").write_text(
        "\n".join(
            [
                f"FROM alpine:3.19@sha256:{alpine_319_digest}",
                f"FROM nginx:latest@sha256:{nginx_digest}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (proj_a / "compose.yml").write_text(
        "\n".join(
            [
                "services:",
                "  cache:",
                f"    image: redis:7.2.4@sha256:{redis_digest}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    secret_sentinel = "tkt0362-cred-secret"
    (proj_a / "pyproject.toml").write_text(
        f"""
[project]
name = "proj-a"
version = "0.1.0"
dependencies = [
    "private-lib @ https://alice:{secret_sentinel}@private.example.com/org/private-lib.git",
]
""".strip()
        + "\n",
        encoding="utf-8",
    )

    proj_b = ws / "proj-b"
    proj_b.mkdir()
    (proj_b / "compose.yml").write_text(
        "\n".join(
            [
                "services:",
                "  app:",
                f"    image: alpine:3.20@sha256:{alpine_320_digest}",
                "  cache:",
                f"    image: redis:7.2.4@sha256:{redis_digest}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        ensure_workspace=True,
        systemd_user_dir=tmp_path / "systemd-user",
    )

    # 1. Collector: concrete versions, versioned SBOM PURL, drift calculation, credential redaction
    payload = collect_dependencies(settings)
    assert secret_sentinel not in payload.model_dump_json()

    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}
    alpine = pkg_map[("containers", "alpine")]
    assert alpine.versions == ["3.19@sha256:01234", "3.20@sha256:aaaaa"]
    assert alpine.has_version_drift is True

    redis = pkg_map[("containers", "redis")]
    assert redis.versions == ["7.2.4@sha256:11111"]
    assert redis.has_version_drift is False
    assert redis.purl == "pkg:oci/redis@7.2.4%40sha256%3A11111"

    assert pkg_map[("pypi", "private-lib")].versions == ["unpinned"]

    # 2. CycloneDX export preserves versioned container PURL and zero credentials
    app = create_app(settings)
    client = TestClient(app)
    cdx_resp = client.get("/api/dependencies/export", params={"format": "cyclonedx"})
    assert cdx_resp.status_code == 200
    assert secret_sentinel not in cdx_resp.text
    cdx_components = {c["name"]: c for c in cdx_resp.json()["components"]}
    assert cdx_components["redis"]["purl"] == "pkg:oci/redis@7.2.4%40sha256%3A11111"

    # 3. Outbound OSV.dev querybatch emits normalized OCI PURLs for tag-and-digest pins,
    #    skips floating latest@sha256:..., and never leaks credentials.
    sent_queries: list[dict[str, Any]] = []
    sent_bodies: list[str] = []

    def _recording_opener(req: Any, timeout: float = 15.0) -> _RecordingHttpResponse:
        body_text = (req.data or b"").decode("utf-8", errors="replace")
        sent_bodies.append(body_text)
        data = json.loads(body_text) if body_text else {}
        queries = data.get("queries", [])
        sent_queries.extend(queries)
        return _RecordingHttpResponse(
            json.dumps({"results": [{} for _ in queries]}).encode("utf-8")
        )

    mgr = CveResearcherManager(settings, opener=_recording_opener, query_systemd=False)
    report = mgr.run_scan_sync(trigger="manual")
    assert report.status == "ok"
    assert {"package": {"purl": "pkg:oci/alpine@3.19"}} in sent_queries
    assert {"package": {"purl": "pkg:oci/alpine@3.20"}} in sent_queries
    assert {"package": {"purl": "pkg:oci/redis@7.2.4"}} in sent_queries
    assert not any("nginx" in json.dumps(q) for q in sent_queries)
    combined_outbound = "\n".join(sent_bodies)
    assert secret_sentinel not in combined_outbound
    assert "private-lib" not in combined_outbound

    # 4. Drift remediation recognizes tag-and-digest container pins as concrete versions
    monkeypatch.setattr(cve_watchdog, "_index_existing_drift_tickets", lambda *_a, **_kw: {})
    recorded_remediations: list[tuple[str, list[tuple[str, str]], str]] = []

    def _fake_create(
        _settings: Any,
        project: str,
        lagging: list[tuple[str, str]],
        ctx: Any,
    ) -> DriftRemediateItem:
        recorded_remediations.append((project, lagging, ctx.target_version))
        return DriftRemediateItem(
            project=project,
            current_version=lagging[0][0],
            target_version=ctx.target_version,
            manifest=lagging[0][1],
            ticket_id="TKT-9999",
            status="created",
            title=ctx.title,
            detail="stubbed",
        )

    monkeypatch.setattr(cve_watchdog, "_create_or_reuse_drift_ticket", _fake_create)
    drift_resp = cve_watchdog.remediate_version_drift(
        settings,
        DriftRemediateRequest(package="alpine", ecosystem="containers"),
    )
    assert drift_resp.target_version == "3.20@sha256:aaaaa"
    assert recorded_remediations == [
        ("proj-a", [("3.19@sha256:01234", "Dockerfile")], "3.20@sha256:aaaaa")
    ]


def test_godel_adversarial_credentials_unicode_and_length_boundaries() -> None:
    """GÖDEL Probe 1: credential smuggling, Unicode lookalikes, and exact regex length bounds."""
    alpine_pkg = DependencyPackage(
        name="alpine",
        normalized_name="alpine",
        ecosystem="containers",
        versions=["3.19@sha256:01234"],
        projects=["proj-a"],
        manifests=["Dockerfile"],
        purl="pkg:oci/alpine@3.19%40sha256%3A01234",
    )

    # Exact upper/lower valid boundaries per OCI tag (1..128) and digest hex (5..128)
    max_tag = "a" * 128
    max_hex = "f" * 128
    assert oci_tag_from_digest_pin(f"{max_tag}@sha512:{max_hex}") == max_tag
    assert is_concrete_version(f"{max_tag}@sha512:{max_hex}", "containers") is True
    assert oci_tag_from_digest_pin("1@sha256:01234") == "1"

    adversarial_inputs = (
        # Over-boundary lengths
        f"{'a' * 129}@sha256:01234",
        f"3.19@sha512:{'f' * 129}",
        "3.19@sha256:0123",
        # Percent-encoded / double-@ / path-traversal credential smuggling
        "user%3Apass@sha256:012345",
        "alice@host@sha256:012345",
        "../etc/passwd@sha256:012345",
        "user:pass@sha384:abcdef012345",
        "user:pass@sha512:abcdef012345",
        # Embedded control chars / newlines
        "3.19\n@sha256:012345",
        "3.19@sha256:012345\nextra",
        "3.19\x00@sha256:012345",
        # Non-ASCII Unicode digits / lookalikes (must be rejected by re.ASCII)
        "\u0663.\u0661\u0669@sha256:012345",
        "3.19@sha256:\uff10\uff11\uff12\uff13\uff14",
        "3.19\u200b@sha256:012345",
    )
    for bad in adversarial_inputs:
        assert oci_tag_from_digest_pin(bad) is None, f"expected None for {bad!r}"
        assert is_concrete_version(bad, "containers") is False, f"expected False for {bad!r}"
        assert clean_query_version("containers", bad) is None, f"expected None for {bad!r}"
        assert build_osv_query(alpine_pkg, bad) is None, f"expected None OSV query for {bad!r}"
        assert build_purl("containers", "alpine", bad) == "pkg:oci/alpine"


def test_godel_floating_and_placeholder_tags_with_digests_excluded() -> None:
    """GÖDEL Probe 2: floating/placeholder tags with digests and uppercase algo fail closed."""
    nginx_pkg = DependencyPackage(
        name="nginx",
        normalized_name="nginx",
        ecosystem="containers",
        versions=["latest@sha256:01234"],
        projects=["proj-a"],
        manifests=["Dockerfile"],
        purl="pkg:oci/nginx@latest%40sha256%3A01234",
    )

    excluded_tags = (
        "latest",
        "LATEST",
        "stable",
        "STABLE",
        "main",
        "master",
        "edge",
        "lts",
        "unpinned",
        "unknown",
        "unspecified",
        "workspace",
    )
    for tag in excluded_tags:
        for algo in ("sha256", "sha384", "sha512"):
            pin = f"{tag}@{algo}:abcdef012345"
            assert clean_query_version("containers", pin) is None
            assert build_osv_query(nginx_pkg, pin) is None

    # Uppercase algorithm prefix fails closed on oci_tag_from_digest_pin and OSV queries
    upper_algo = "3.19@SHA256:abcdef012345"
    assert oci_tag_from_digest_pin(upper_algo) is None
    assert clean_query_version("containers", upper_algo) is None
    assert build_osv_query(nginx_pkg, upper_algo) is None


def test_godel_registry_port_and_malformed_container_credentials_e2e(tmp_path: Path) -> None:
    """GÖDEL Probe 3: registry:port tag@digest pins work while container creds never leak."""
    ws = tmp_path / "workspace"
    ws.mkdir()

    proj = ws / "proj-godel"
    proj.mkdir()
    secret_sentinel = "godel-secret-token"
    (proj / "Containerfile").write_text(
        "\n".join(
            [
                f"FROM ghcr.io/org/python:3.12.7-slim@sha384:{'a' * 96}",
                f"FROM ubuntu:edge@sha256:{'b' * 64}",
                f"FROM alice:{secret_sentinel}@private.registry.example/alpine:3.19",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (proj / "compose.yml").write_text(
        "\n".join(
            [
                "services:",
                "  db:",
                f"    image: localhost:5000/postgres:16.4@sha512:{'c' * 128}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = make_settings(
        tmp_path,
        workspace_dir=ws,
        ensure_workspace=True,
        systemd_user_dir=tmp_path / "systemd-user",
    )

    payload = collect_dependencies(settings)
    pkg_map = {(p.ecosystem, p.normalized_name): p for p in payload.packages}

    python_pkg = pkg_map[("containers", "ghcr.io/org/python")]
    assert python_pkg.versions == ["3.12.7-slim@sha384:aaaaa"]
    assert python_pkg.purl == "pkg:oci/ghcr.io/org/python@3.12.7-slim%40sha384%3Aaaaaa"

    pg_pkg = pkg_map[("containers", "localhost:5000/postgres")]
    assert pg_pkg.versions == ["16.4@sha512:ccccc"]
    assert pg_pkg.purl == "pkg:oci/localhost%3A5000/postgres@16.4%40sha512%3Accccc"

    # Malformed credential-bearing container ref must never produce a versioned PURL or leak secret
    for pkg in payload.packages:
        assert secret_sentinel not in (pkg.purl or "")

    sent_queries: list[dict[str, Any]] = []
    sent_bodies: list[str] = []

    def _recording_opener(req: Any, timeout: float = 15.0) -> _RecordingHttpResponse:
        body_text = (req.data or b"").decode("utf-8", errors="replace")
        sent_bodies.append(body_text)
        data = json.loads(body_text) if body_text else {}
        queries = data.get("queries", [])
        sent_queries.extend(queries)
        return _RecordingHttpResponse(
            json.dumps({"results": [{} for _ in queries]}).encode("utf-8")
        )

    mgr = CveResearcherManager(settings, opener=_recording_opener, query_systemd=False)
    report = mgr.run_scan_sync(trigger="manual")
    assert report.status == "ok"
    assert {"package": {"purl": "pkg:oci/python@3.12.7-slim"}} in sent_queries
    assert {"package": {"purl": "pkg:oci/postgres@16.4"}} in sent_queries
    assert not any("ubuntu" in json.dumps(q) for q in sent_queries)
    assert secret_sentinel not in "\n".join(sent_bodies)
