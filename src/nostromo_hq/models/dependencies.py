"""Pydantic response schemas for external libraries & supply-chain inventory (SBOM)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from nostromo_hq.models._types import CollectorStatus

DependencyEcosystem = Literal[
    "pypi",
    "npm",
    "go",
    "crates",
    "maven",
    "containers",
    "cdn",
]


class ProjectDependencyOccurrence(BaseModel):
    """A single package occurrence inside a specific workspace project."""

    project: str
    version: str
    is_direct: bool = False
    manifest: str
    source: str | None = None


class DependencyPackage(BaseModel):
    """Deduplicated external package aggregated across scanned workspace projects."""

    name: str
    normalized_name: str
    ecosystem: DependencyEcosystem
    versions: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    project_versions: list[ProjectDependencyOccurrence] = Field(default_factory=list)
    is_direct: bool = False
    has_version_drift: bool = False
    source: str | None = None
    manifests: list[str] = Field(default_factory=list)
    purl: str | None = None


class ProjectDependencyItem(BaseModel):
    """Dependency entry listed inside a per-project breakdown."""

    name: str
    normalized_name: str
    ecosystem: DependencyEcosystem
    version: str
    is_direct: bool = False
    manifest: str
    source: str | None = None
    has_version_drift: bool = False


class ProjectDependenciesBreakdown(BaseModel):
    """Per-project external dependency summary and package list."""

    project: str
    path: str
    total_packages: int = 0
    direct_count: int = 0
    transitive_count: int = 0
    version_drift_count: int = 0
    ecosystems: dict[str, int] = Field(default_factory=dict)
    manifests: list[str] = Field(default_factory=list)
    packages: list[ProjectDependencyItem] = Field(default_factory=list)


class DependenciesSummary(BaseModel):
    """Fleet-level KPI summary across scanned workspace projects."""

    unique_packages: int = 0
    total_direct: int = 0
    total_transitive: int = 0
    projects_scanned: int = 0
    version_drift_count: int = 0
    advisory_count: int = 0
    ecosystems: dict[str, int] = Field(default_factory=dict)


class DependenciesPayload(BaseModel):
    """Response payload for GET /api/dependencies."""

    status: CollectorStatus
    error: str | None = None
    generated_at: str
    workspace_dir: str
    project_filter: str | None = None
    summary: DependenciesSummary = Field(default_factory=DependenciesSummary)
    packages: list[DependencyPackage] = Field(default_factory=list)
    projects: list[ProjectDependenciesBreakdown] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
