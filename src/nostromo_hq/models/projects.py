"""Workspace, project overview, archive, git action, and Design Studio models."""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nostromo_hq.models._types import (
    CollectorStatus,
    DesignArchetype,
    DesignBoldness,
    DesignComposition,
    DesignDepthAndShadow,
    DesignFleetRerunStatus,
    DesignMode,
    DesignShapeLanguage,
    DesignSurfaceMaterial,
    DesignTheme,
    DesignTypographyVoice,
)
from nostromo_hq.models.agents import TicketSummary

_VALID_COMPOSITIONS: frozenset[str] = frozenset(
    val for val in get_args(DesignComposition) if isinstance(val, str) and val
)


def _validate_single_line_axis(value: str) -> str:
    """Reject newlines and ASCII control characters in free-form frontmatter axis fields."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Value must be single-line without control characters.")
    return value.strip()


class LastCommit(BaseModel):
    """Summary metadata for the most recent Git commit."""

    sha: str
    subject: str
    timestamp: str
    author: str


class DirtyFileEntry(BaseModel):
    """Single dirty file entry parsed from git status --porcelain."""

    status: str
    path: str


class WorkspaceProject(BaseModel):
    """Git and agent-board summary for a single workspace directory."""

    name: str
    path: str
    is_git_repo: bool
    branch: str | None = None
    dirty: bool = False
    dirty_files_count: int = 0
    dirty_files: list[DirtyFileEntry] = Field(default_factory=list)
    last_commit: LastCommit | None = None
    agent_board_files: list[str] = Field(default_factory=list)
    design_mode: DesignMode = "pragmatic"
    design_default_theme: DesignTheme = "dark"


class WorkspacesPayload(BaseModel):
    """Response model for GET /api/workspaces."""

    status: CollectorStatus
    error: str | None = None
    workspace_dir: str
    total_projects: int = 0
    dirty_projects: int = 0
    archived_count: int = 0
    projects: list[WorkspaceProject] = Field(default_factory=list)


class ProjectServiceStatus(BaseModel):
    """Live systemd --user service status and URLs for a workspace project."""

    service_name: str
    active: bool = False
    port: int | None = None
    lan_url: str | None = None
    local_url: str | None = None


class ProjectLastCommit(BaseModel):
    """Compact latest commit summary for the Project Overview drawer."""

    short_sha: str
    subject: str
    committed_at: str
    author: str | None = None


class ProjectGitSummary(BaseModel):
    """Compact Git status summary for the Project Overview drawer."""

    is_git_repo: bool = True
    branch: str | None = None
    dirty: bool = False
    dirty_files_count: int = 0
    last_commit: ProjectLastCommit | None = None


class ProjectActiveCrew(BaseModel):
    """Active running crew info for a workspace project."""

    crew_id: str | None = None
    ticket_key: str
    stage: str | None = None
    title: str | None = None


class ProjectTicketsSummary(BaseModel):
    """Compact per-project ticket counts and active crew status."""

    total: int = 0
    open: int = 0
    in_progress: int = 0
    in_review: int = 0
    blocked: int = 0
    done: int = 0
    active_crew: ProjectActiveCrew | None = None
    active_crews: list[ProjectActiveCrew] = Field(default_factory=list)


ProjectDownloadKind = Literal["extension_zip", "release_file"]


class ProjectDownloadItem(BaseModel):
    """Allowlisted downloadable deliverable for a workspace project."""

    id: str
    label: str
    kind: ProjectDownloadKind
    filename: str
    size_bytes: int
    download_url: str


class ProjectOverview(BaseModel):
    """Response model for GET /api/projects/{project_name}."""

    name: str
    description: str = ""
    protected: bool = False
    version: str | None = None
    readme_markdown: str | None = None
    changelog_markdown: str | None = None
    service: ProjectServiceStatus | None = None
    git: ProjectGitSummary
    tickets: ProjectTicketsSummary
    downloads: list[ProjectDownloadItem] = Field(default_factory=list)
    design_mode: DesignMode = "pragmatic"
    design_default_theme: DesignTheme = "dark"


class ArchivedProjectItem(BaseModel):
    """Metadata for a workspace project stored in the local archive."""

    name: str
    archived_at: str
    branch: str | None = None
    last_commit_sha: str | None = None
    last_commit_subject: str | None = None
    size_bytes: int = 0
    had_service: bool = False
    had_data_dir: bool = False
    description: str = ""


class ArchivedProjectsResponse(BaseModel):
    """Response model for GET /api/projects/archived."""

    projects: list[ArchivedProjectItem] = Field(default_factory=list)
    total: int = 0


class ProjectArchiveActionResponse(BaseModel):
    """Response model for project archive/restore/delete operations."""

    name: str
    status: Literal["archived", "restored", "deleted"]
    archived_at: str | None = None
    message: str


class ProjectGitDiffResponse(BaseModel):
    """Response model for GET /api/projects/{project_name}/git/diff."""

    project: str
    branch: str | None = None
    dirty_count: int = 0
    diff_text: str = ""
    truncated: bool = False


class ProjectGitActionResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/git/stash|discard."""

    project: str
    action: Literal["stash", "discard"]
    ok: bool = True
    message: str
    dirty_count: int = 0


class ProjectRestoreRequest(BaseModel):
    """Optional request body for POST /api/projects/{project_name}/restore."""

    restart_service: bool = True


class ProjectPermanentDeleteRequest(BaseModel):
    """Confirmation payload for DELETE /api/projects/{project_name}/archive."""

    confirm_name: str


class DesignRefImage(BaseModel):
    """Metadata for a reference screenshot stored under <project>/.design/refs/."""

    filename: str
    url: str
    media_type: str
    size_bytes: int = Field(ge=0)
    updated_at: str | None = None


class ProjectDesignConfig(BaseModel):
    """Response model for GET /api/projects/{project_name}/design."""

    project: str
    mode: DesignMode = "pragmatic"
    default_theme: DesignTheme = "dark"
    user_theme_switch: bool = True
    has_brand_file: bool = False
    brand_path: str = ".design/BRAND.md"
    brand_markdown: str = ""
    refs: list[DesignRefImage] = Field(default_factory=list)
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    composition: DesignComposition = ""
    layout_rhythm: str = ""
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""


class DesignRefDeleteResponse(BaseModel):
    """Response model for DELETE /api/projects/{project_name}/design/refs/{filename}."""

    deleted: str
    refs: list[DesignRefImage] = Field(default_factory=list)


class DesignChatMessage(BaseModel):
    """Single message turn in the Design Studio UI Designer consultation chat."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=12000)


class DesignBrandProposal(BaseModel):
    """Structured live Brand Brief preview returned by the UI Designer consultation."""

    palette_hexes: list[str] = Field(default_factory=list)
    typography: str = ""
    mood_summary: str = ""
    style_rules: list[str] = Field(default_factory=list)
    default_theme: DesignTheme = "dark"
    brand_markdown: str = ""


class DesignChatRequest(BaseModel):
    """Request payload for POST /api/projects/{project_name}/design/chat."""

    model_config = ConfigDict(extra="forbid")

    mood: str = Field(default="", max_length=120)
    vibe_note: str = Field(default="", max_length=600)
    example_urls: list[str] = Field(default_factory=list, max_length=12)
    ref_filenames: list[str] = Field(default_factory=list, max_length=16)
    messages: list[DesignChatMessage] = Field(default_factory=list, max_length=30)
    draft_brand: str = Field(default="", max_length=40000)
    default_theme: DesignTheme = "dark"
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    composition: DesignComposition = ""
    layout_rhythm: str = Field(default="", max_length=64)
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""

    @field_validator("layout_rhythm")
    @classmethod
    def _validate_layout_rhythm(cls, value: str) -> str:
        return _validate_single_line_axis(value)

    @model_validator(mode="after")
    def _sync_legacy_layout_rhythm(self) -> DesignChatRequest:
        if not self.composition and self.layout_rhythm in _VALID_COMPOSITIONS:
            self.composition = self.layout_rhythm  # type: ignore[assignment]
        return self


class DesignChatResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/design/chat."""

    reply: str
    proposal: DesignBrandProposal
    used_fallback: bool = False


class DesignConceptRequest(BaseModel):
    """Request payload for POST /api/projects/{project_name}/design/generate-concept."""

    model_config = ConfigDict(extra="forbid")

    mood: str = Field(default="", max_length=120)
    vibe_note: str = Field(default="", max_length=600)
    custom_prompt: str = Field(default="", max_length=1000)
    default_theme: DesignTheme = "dark"
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    composition: DesignComposition = ""
    layout_rhythm: str = Field(default="", max_length=64)
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""
    palette_hexes: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("layout_rhythm")
    @classmethod
    def _validate_layout_rhythm(cls, value: str) -> str:
        return _validate_single_line_axis(value)

    @model_validator(mode="after")
    def _sync_legacy_layout_rhythm(self) -> DesignConceptRequest:
        if not self.composition and self.layout_rhythm in _VALID_COMPOSITIONS:
            self.composition = self.layout_rhythm  # type: ignore[assignment]
        return self


class DesignConceptResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/design/generate-concept."""

    ref: DesignRefImage
    summary: str
    refs: list[DesignRefImage] = Field(default_factory=list)


class DesignBrandSaveRequest(BaseModel):
    """Request payload for PUT /api/projects/{project_name}/design/brand."""

    model_config = ConfigDict(extra="forbid")

    mode: DesignMode
    default_theme: DesignTheme = "dark"
    brand_markdown: str = Field(default="", max_length=65536)
    create_restyle_ticket: bool = False
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    composition: DesignComposition = ""
    layout_rhythm: str = Field(default="", max_length=64)
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""

    @field_validator("layout_rhythm")
    @classmethod
    def _validate_layout_rhythm(cls, value: str) -> str:
        return _validate_single_line_axis(value)

    @model_validator(mode="after")
    def _sync_legacy_layout_rhythm(self) -> DesignBrandSaveRequest:
        if not self.composition and self.layout_rhythm in _VALID_COMPOSITIONS:
            self.composition = self.layout_rhythm  # type: ignore[assignment]
        return self


class DesignBrandSaveResponse(BaseModel):
    """Response model for PUT /api/projects/{project_name}/design/brand."""

    design: ProjectDesignConfig
    created_ticket: TicketSummary | None = None
    ticket_error: str | None = None


class DesignFleetCandidate(BaseModel):
    """UI-eligibility and domain recommendation summary for a workspace project."""

    project: str
    eligible: bool
    skip_reason: str | None = None
    ui_signals: list[str] = Field(default_factory=list)
    current_mode: DesignMode = "pragmatic"
    current_default_theme: DesignTheme = "dark"
    current_archetype: DesignArchetype = ""
    recommended_archetype: DesignArchetype = ""
    recommended_boldness: DesignBoldness = "distinctive"
    recommended_default_theme: DesignTheme = "light"
    has_refs: bool = False
    refs_count: int = 0


class DesignFleetCandidatesResponse(BaseModel):
    """Response model for GET /api/design/fleet-candidates."""

    candidates: list[DesignFleetCandidate] = Field(default_factory=list)
    eligible_count: int = 0
    skipped_count: int = 0
    total_count: int = 0


class DesignFleetRerunProjectOverride(BaseModel):
    """Optional per-project breakout overrides for POST /api/design/fleet-rerun."""

    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, max_length=128)
    archetype: DesignArchetype = ""
    boldness: DesignBoldness | None = None
    default_theme: DesignTheme | None = None
    composition: DesignComposition = ""
    layout_rhythm: str = Field(default="", max_length=64)
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""
    brand_markdown: str = Field(default="", max_length=65536)

    @field_validator("layout_rhythm")
    @classmethod
    def _validate_layout_rhythm(cls, value: str) -> str:
        return _validate_single_line_axis(value)

    @model_validator(mode="after")
    def _sync_legacy_layout_rhythm(self) -> DesignFleetRerunProjectOverride:
        if not self.composition and self.layout_rhythm in _VALID_COMPOSITIONS:
            self.composition = self.layout_rhythm  # type: ignore[assignment]
        return self


class DesignFleetRerunRequest(BaseModel):
    """Request payload for POST /api/design/fleet-rerun."""

    model_config = ConfigDict(extra="forbid")

    projects: list[str] = Field(default_factory=list, max_length=64)
    overrides: list[DesignFleetRerunProjectOverride] = Field(default_factory=list, max_length=64)
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    default_theme: DesignTheme | None = None
    composition: DesignComposition = ""
    layout_rhythm: str = Field(default="", max_length=64)
    shape_language: DesignShapeLanguage = ""
    depth_and_shadow: DesignDepthAndShadow = ""
    surface_material: DesignSurfaceMaterial = ""
    typography_voice: DesignTypographyVoice = ""
    create_tickets: bool = True
    overnight: bool = False
    dry_run: bool = False

    @field_validator("layout_rhythm")
    @classmethod
    def _validate_layout_rhythm(cls, value: str) -> str:
        return _validate_single_line_axis(value)

    @model_validator(mode="after")
    def _sync_legacy_layout_rhythm(self) -> DesignFleetRerunRequest:
        if not self.composition and self.layout_rhythm in _VALID_COMPOSITIONS:
            self.composition = self.layout_rhythm  # type: ignore[assignment]
        return self


class DesignFleetRerunItem(BaseModel):
    """Per-project outcome for POST /api/design/fleet-rerun."""

    project: str
    status: DesignFleetRerunStatus
    archetype: DesignArchetype = ""
    boldness: DesignBoldness = "distinctive"
    default_theme: DesignTheme = "dark"
    brand_written: bool = False
    refs_preserved: int = 0
    ticket_id: str | None = None
    existing_ticket_id: str | None = None
    reason: str | None = None


class DesignFleetRerunResponse(BaseModel):
    """Response model for POST /api/design/fleet-rerun."""

    results: list[DesignFleetRerunItem] = Field(default_factory=list)
    updated_count: int = 0
    tickets_created: int = 0
    tickets_deduplicated: int = 0
    skipped_count: int = 0
    error_count: int = 0
    dry_run: bool = False
