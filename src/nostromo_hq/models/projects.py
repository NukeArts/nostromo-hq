"""Workspace, project overview, archive, git action, and Design Studio models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from nostromo_hq.models._types import (
    CollectorStatus,
    DesignMode,
    DesignTheme,
)
from nostromo_hq.models.agents import TicketSummary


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


class DesignChatResponse(BaseModel):
    """Response model for POST /api/projects/{project_name}/design/chat."""

    reply: str
    proposal: DesignBrandProposal
    used_fallback: bool = False


class DesignBrandSaveRequest(BaseModel):
    """Request payload for PUT /api/projects/{project_name}/design/brand."""

    model_config = ConfigDict(extra="forbid")

    mode: DesignMode
    default_theme: DesignTheme = "dark"
    brand_markdown: str = Field(default="", max_length=65536)
    create_restyle_ticket: bool = False


class DesignBrandSaveResponse(BaseModel):
    """Response model for PUT /api/projects/{project_name}/design/brand."""

    design: ProjectDesignConfig
    created_ticket: TicketSummary | None = None
    ticket_error: str | None = None
