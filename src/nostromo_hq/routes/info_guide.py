"""FastAPI routes for Nostromo Guide (TL;DR + Info Sheets) and /agent-specs."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse

from nostromo_hq.collectors.info_guide import (
    AgentSpecItem,
    AgentSpecsPayload,
    InfoGuidePayload,
    InfoSheetDetail,
    collect_agent_spec,
    collect_agent_specs,
    collect_info_guide,
    collect_info_sheet_detail,
    is_valid_sheet_id,
    is_valid_spec_id,
)
from nostromo_hq.config import DashboardSettings

_ASSET_REF_RE = re.compile(r"(/static/(?:css|js)/[A-Za-z0-9_.-]+\.(?:css|js))(?:\?v=[^\"'\s>]+)?")


def _hash_static_file(static_dir: Path, rel_url: str) -> str | None:
    """Compute an 8-char SHA-256 hash for a static asset under ``static_dir``."""
    rel_path = rel_url.removeprefix("/static/")
    resolved_root = static_dir.resolve()
    candidate = (resolved_root / rel_path).resolve()
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        return None
    try:
        return hashlib.sha256(candidate.read_bytes()).hexdigest()[:8]
    except OSError:
        return None


def render_agent_specs_html(static_dir: Path) -> str:
    """Load ``agent-specs.html`` and inject content-hash ``?v=<sha256[:8]>`` parameters."""
    html_path = static_dir.resolve() / "agent-specs.html"
    raw_html = html_path.read_text(encoding="utf-8")

    def _inject_hash(match: re.Match[str]) -> str:
        asset_url = match.group(1)
        digest = _hash_static_file(static_dir, asset_url)
        return f"{asset_url}?v={digest}" if digest else asset_url

    return _ASSET_REF_RE.sub(_inject_hash, raw_html)


def register_info_guide_routes(
    app: FastAPI,
    *,
    settings: DashboardSettings,
    static_dir: Path,
) -> None:
    """Register /agent-specs standalone page and strictly read-only /api/info-guide endpoints."""

    @app.get("/agent-specs", include_in_schema=False)
    def serve_agent_specs_page() -> HTMLResponse:
        try:
            html = render_agent_specs_html(static_dir)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Agent specs page not found.",
            ) from exc
        return HTMLResponse(content=html)

    @app.get("/api/info-guide", response_model=InfoGuidePayload)
    def get_info_guide() -> InfoGuidePayload:
        return collect_info_guide(settings)

    @app.get("/api/info-guide/sheets/{sheet_id:path}", response_model=InfoSheetDetail)
    def get_info_guide_sheet(sheet_id: str) -> InfoSheetDetail:
        if not is_valid_sheet_id(sheet_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid info sheet ID.",
            )
        detail = collect_info_sheet_detail(settings, sheet_id)
        if detail is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Info sheet not found.",
            )
        return detail

    @app.get("/api/info-guide/specs", response_model=AgentSpecsPayload)
    def get_info_guide_specs() -> AgentSpecsPayload:
        return collect_agent_specs(settings)

    @app.get("/api/info-guide/specs/{spec_id:path}", response_model=AgentSpecItem)
    def get_info_guide_spec(spec_id: str) -> AgentSpecItem:
        if not is_valid_spec_id(spec_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid agent specification ID.",
            )
        item = collect_agent_spec(settings, spec_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Agent specification not found.",
            )
        return item
