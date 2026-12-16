"""Per-project Design Studio API collector (.design/BRAND.md and reference uploads)."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as default_email_policy
from pathlib import Path
from urllib.parse import unquote

from nostromo_hq.collectors._file_io import read_bounded_text
from nostromo_hq.collectors.design_studio_chat import run_design_chat
from nostromo_hq.collectors.design_studio_common import (
    _ALLOWED_DECLARED_MIMES,
    _EXT_TO_CANONICAL_MEDIA,
    _MEDIA_TYPE_BY_EXT,
    _STEM_SANITIZE_RE,
    BRAND_AXIS_KEYS,
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    MAX_BRAND_FILE_BYTES,
    MAX_REF_IMAGES,
    DesignChatRunner,
    DesignStudioError,
    _build_ref_url,
    _list_refs_in_dir,
    _normalize_custom_brand_markdown,
    _parse_brand_metadata,
    _resolve_design_dir,
    _resolve_refs_dir,
    _resolve_safe_project,
    _validate_ref_filename,
    build_pragmatic_light_brand_markdown,
    parse_brand_axes,
    summarize_project_design,
)
from nostromo_hq.collectors.tickets import TicketsServiceError, create_ticket
from nostromo_hq.collectors.uber_agent import (
    MAX_UPLOAD_BYTES,
    UberAgentError,
    _atomic_write_bytes,
    detect_image_format,
    parse_upload_request_bytes,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    DesignBrandSaveRequest,
    DesignBrandSaveResponse,
    DesignRefDeleteResponse,
    DesignRefImage,
    ProjectDesignConfig,
    TicketSummary,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS",
    "MAX_REF_IMAGES",
    "DesignChatRunner",
    "DesignStudioError",
    "build_pragmatic_light_brand_markdown",
    "delete_project_design_ref",
    "get_project_design",
    "resolve_project_design_ref",
    "run_design_chat",
    "save_project_brand",
    "save_project_design_ref",
    "summarize_project_design",
]


def get_project_design(settings: DashboardSettings, project_name: str) -> ProjectDesignConfig:
    """Read current design mode, BRAND.md content, and saved ref images for project_name."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    design_dir = _resolve_design_dir(project_dir, create=False)
    refs_dir = _resolve_refs_dir(project_dir, create=False) if design_dir is not None else None
    refs = _list_refs_in_dir(safe_name, refs_dir)

    if design_dir is None:
        return ProjectDesignConfig(
            project=safe_name,
            mode="pragmatic",
            default_theme="dark",
            user_theme_switch=True,
            has_brand_file=False,
            brand_markdown="",
            refs=refs,
        )

    brand_path = design_dir / "BRAND.md"
    if brand_path.is_symlink():
        raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
    if not brand_path.exists():
        return ProjectDesignConfig(
            project=safe_name,
            mode="pragmatic",
            default_theme="dark",
            user_theme_switch=True,
            has_brand_file=False,
            brand_markdown="",
            refs=refs,
        )
    if not brand_path.is_file():
        raise DesignStudioError(400, "Invalid .design/BRAND.md path.")

    try:
        resolved_brand = brand_path.resolve()
        if resolved_brand.parent != design_dir or not resolved_brand.is_relative_to(
            project_dir.resolve()
        ):
            raise DesignStudioError(400, "Invalid .design/BRAND.md scope.")
        markdown, _ = read_bounded_text(resolved_brand, MAX_BRAND_FILE_BYTES)
    except DesignStudioError:
        raise
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to read .design/BRAND.md: {exc}") from exc

    mode, default_theme, user_theme_switch = _parse_brand_metadata(markdown)
    axes = parse_brand_axes(markdown)
    return ProjectDesignConfig(
        project=safe_name,
        mode=mode,
        default_theme=default_theme,
        user_theme_switch=user_theme_switch,
        has_brand_file=True,
        brand_markdown=markdown,
        refs=refs,
        archetype=axes["archetype"],
        boldness=axes["boldness"],
        composition=axes["composition"],
        layout_rhythm=axes["layout_rhythm"],
        shape_language=axes["shape_language"],
        depth_and_shadow=axes["depth_and_shadow"],
        surface_material=axes["surface_material"],
        typography_voice=axes["typography_voice"],
    )


def _validate_raw_upload_filename(filename: str | None) -> None:
    """Reject path-traversal or control characters in raw/URL-encoded upload filenames."""
    if not filename:
        return
    for candidate in (filename, unquote(filename)):
        if (
            "/" in candidate
            or "\\" in candidate
            or "\x00" in candidate
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate)
        ):
            raise DesignStudioError(400, "Invalid uploaded filename.")
        base = candidate.strip()
        if base in {".", ".."} or ".." in base:
            raise DesignStudioError(400, "Invalid uploaded filename.")


def _extract_upload_payload_and_mime(
    body: bytes,
    content_type: str | None,
    filename_header: str | None = None,
) -> tuple[bytes, str | None, str | None]:
    """Extract (data, original_name, declared_mime) from multipart or raw binary upload."""
    ct = (content_type or "").strip()
    if ct.lower().startswith("multipart/form-data"):
        header_block = f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode(
            "latin-1", errors="ignore"
        )
        try:
            msg = BytesParser(policy=default_email_policy).parsebytes(header_block + body)
        except Exception as exc:
            raise DesignStudioError(400, "Malformed multipart upload payload.") from exc
        if not msg.is_multipart():
            raise DesignStudioError(400, "Malformed multipart upload payload.")

        fallback: tuple[bytes, str | None, str | None] | None = None
        for part in msg.iter_parts():
            disposition = part.get_content_disposition()
            part_name = part.get_param("name", header="content-disposition")
            part_filename = part.get_filename()
            part_mime = (part.get_content_type() or "").strip().lower() or None
            # Email parser defaults to text/plain when a part has no explicit Content-Type header.
            if part.get("Content-Type") is None:
                part_mime = None
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            if part_filename or part_name in {"file", "image", "screenshot", "ref"}:
                return (payload, part_filename, part_mime)
            if disposition == "form-data" and fallback is None:
                fallback = (payload, None, part_mime)
        if fallback is not None:
            return fallback
        raise DesignStudioError(400, "Missing uploaded reference image.")

    _validate_raw_upload_filename(filename_header)
    try:
        data, original_name = parse_upload_request_bytes(
            body,
            content_type=content_type,
            filename_header=filename_header,
        )
    except UberAgentError as exc:
        raise DesignStudioError(exc.status_code, exc.detail) from exc
    raw_mime = ct.split(";", 1)[0].strip().lower() if ct else None
    return (data, original_name, raw_mime)


def _validate_declared_mime_and_extension(
    declared_mime: str | None,
    original_name: str | None,
    detected_media_type: str,
) -> None:
    """Reject fake/polyglot MIME headers and misleading file extensions."""
    if declared_mime:
        if declared_mime not in _ALLOWED_DECLARED_MIMES:
            raise DesignStudioError(
                400,
                f"Unsupported MIME type '{declared_mime}'. Only PNG, JPEG, and WebP are allowed.",
            )
        expected_mime = _ALLOWED_DECLARED_MIMES[declared_mime]
        if expected_mime is not None and expected_mime != detected_media_type:
            raise DesignStudioError(
                400,
                "Uploaded file content does not match its declared MIME type.",
            )

    if original_name:
        _validate_raw_upload_filename(original_name)
        base = original_name.strip()
        suffix = Path(base).suffix.lower()
        if suffix:
            if suffix not in _EXT_TO_CANONICAL_MEDIA:
                raise DesignStudioError(
                    400,
                    f"Unsupported file extension '{suffix}'. Only PNG, JPEG, and WebP are allowed.",
                )
            if _EXT_TO_CANONICAL_MEDIA[suffix] != detected_media_type:
                raise DesignStudioError(
                    400,
                    "Uploaded file extension does not match its image content.",
                )


def _build_safe_ref_filename(original_name: str | None, verified_ext: str) -> str:
    """Build a collision-resistant sanitized filename using the magic-byte-verified extension."""
    stem = "ref"
    if original_name:
        raw_stem = Path(original_name).stem.lower()
        cleaned = _STEM_SANITIZE_RE.sub("-", raw_stem).strip("-_")
        if cleaned:
            stem = cleaned[:40].rstrip("-_") or "ref"
    return f"{stem}-{uuid.uuid4().hex[:8]}{verified_ext}"


def save_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    body: bytes,
    *,
    content_type: str | None,
    filename_header: str | None = None,
) -> DesignRefImage:
    """Validate and atomically store a PNG/JPEG/WebP ref image under <project>/.design/refs/."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    data, original_name, declared_mime = _extract_upload_payload_and_mime(
        body,
        content_type=content_type,
        filename_header=filename_header,
    )

    if not data:
        raise DesignStudioError(400, "Uploaded image is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DesignStudioError(
            400,
            f"Uploaded image exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB.",
        )

    detected = detect_image_format(data)
    if detected is None:
        raise DesignStudioError(
            400,
            "Unsupported image format. Only PNG, JPEG, and WebP images are allowed.",
        )
    verified_ext, detected_media_type = detected
    _validate_declared_mime_and_extension(declared_mime, original_name, detected_media_type)

    refs_dir = _resolve_refs_dir(project_dir, create=True)
    if refs_dir is None:
        raise DesignStudioError(500, "Unable to initialize .design/refs directory.")

    existing = _list_refs_in_dir(safe_name, refs_dir)
    if len(existing) >= MAX_REF_IMAGES:
        raise DesignStudioError(
            400,
            f"Maximum of {MAX_REF_IMAGES} reference images reached. Remove one before uploading.",
        )

    filename = _build_safe_ref_filename(original_name, verified_ext)
    target = refs_dir / filename
    if target.is_symlink():
        raise DesignStudioError(400, "Symlinked destination file is not allowed.")

    try:
        _atomic_write_bytes(target, data)
        stat_result = target.stat()
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to save reference image: {exc}") from exc

    updated_at = (
        datetime.fromtimestamp(stat_result.st_mtime).astimezone().isoformat(timespec="seconds")
    )
    return DesignRefImage(
        filename=filename,
        url=_build_ref_url(safe_name, filename),
        media_type=detected_media_type,
        size_bytes=stat_result.st_size,
        updated_at=updated_at,
    )


def resolve_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    filename: str,
) -> tuple[Path, str]:
    """Resolve an allowlisted ref image in .design/refs/, rejecting symlinks and traversal."""
    _safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    safe_filename = _validate_ref_filename(filename)

    refs_dir = _resolve_refs_dir(project_dir, create=False)
    if refs_dir is None:
        raise DesignStudioError(404, "Reference image not found.")

    candidate = refs_dir / safe_filename
    if candidate.is_symlink():
        raise DesignStudioError(400, "Symlinked reference image is not allowed.")
    if not candidate.exists():
        raise DesignStudioError(404, "Reference image not found.")
    if not candidate.is_file():
        raise DesignStudioError(400, "Invalid reference image target.")

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise DesignStudioError(404, "Reference image not found.") from exc

    if resolved.parent != refs_dir or not resolved.is_relative_to(project_dir.resolve()):
        raise DesignStudioError(400, "Reference image path escapes project scope.")

    media_type = _MEDIA_TYPE_BY_EXT.get(resolved.suffix.lower())
    if not media_type:
        raise DesignStudioError(400, "Unsupported reference image format.")
    return (resolved, media_type)


def delete_project_design_ref(
    settings: DashboardSettings,
    project_name: str,
    filename: str,
) -> DesignRefDeleteResponse:
    """Safely delete an allowlisted ref image from <project>/.design/refs/."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    resolved, _media_type = resolve_project_design_ref(settings, safe_name, filename)
    try:
        resolved.unlink()
    except FileNotFoundError as exc:
        raise DesignStudioError(404, "Reference image not found.") from exc
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to delete reference image: {exc}") from exc

    refs_dir = _resolve_refs_dir(project_dir, create=False)
    return DesignRefDeleteResponse(
        deleted=resolved.name,
        refs=_list_refs_in_dir(safe_name, refs_dir),
    )


def save_project_brand(
    settings: DashboardSettings,
    project_name: str,
    payload: DesignBrandSaveRequest,
) -> DesignBrandSaveResponse:
    """Atomically save or reset <project>/.design/BRAND.md and optionally queue a restyle ticket."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)

    if payload.mode == "pragmatic" and payload.default_theme == "dark":
        design_dir = _resolve_design_dir(project_dir, create=False)
        if design_dir is not None:
            brand_path = design_dir / "BRAND.md"
            if brand_path.is_symlink():
                raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
            if brand_path.exists():
                if not brand_path.is_file():
                    raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
                try:
                    brand_path.unlink()
                except OSError as exc:
                    raise DesignStudioError(
                        500, f"Failed to remove .design/BRAND.md: {exc}"
                    ) from exc
    elif payload.mode == "pragmatic" and payload.default_theme == "light":
        design_dir = _resolve_design_dir(project_dir, create=True)
        if design_dir is None:
            raise DesignStudioError(500, "Unable to initialize .design directory.")
        brand_path = design_dir / "BRAND.md"
        if brand_path.is_symlink():
            raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
        if brand_path.exists() and not brand_path.is_file():
            raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
        content = build_pragmatic_light_brand_markdown()
        try:
            _atomic_write_bytes(brand_path, content.encode("utf-8"))
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to save .design/BRAND.md: {exc}") from exc
    else:
        markdown = payload.brand_markdown.strip()
        if not markdown:
            raise DesignStudioError(
                400,
                "Brand brief Markdown must not be empty for Custom Design Studio mode.",
            )
        design_dir = _resolve_design_dir(project_dir, create=True)
        if design_dir is None:
            raise DesignStudioError(500, "Unable to initialize .design directory.")
        brand_path = design_dir / "BRAND.md"
        if brand_path.is_symlink():
            raise DesignStudioError(400, "Symlinked .design/BRAND.md is not allowed.")
        if brand_path.exists() and not brand_path.is_file():
            raise DesignStudioError(400, "Invalid .design/BRAND.md path.")
        explicit_axes: dict[str, str] = {}
        for axis_key in BRAND_AXIS_KEYS:
            if axis_key in payload.model_fields_set:
                val = getattr(payload, axis_key, "")
                if isinstance(val, str) and val.strip():
                    explicit_axes[axis_key] = val.strip()
        if (
            "composition" not in explicit_axes
            and "layout_rhythm" in payload.model_fields_set
            and payload.composition
        ):
            explicit_axes["composition"] = payload.composition
        normalized_markdown = _normalize_custom_brand_markdown(
            markdown,
            payload.default_theme,
            axes=explicit_axes or None,
        )
        try:
            _atomic_write_bytes(brand_path, normalized_markdown.encode("utf-8"))
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to save .design/BRAND.md: {exc}") from exc

    updated_design = get_project_design(settings, safe_name)

    created_ticket: TicketSummary | None = None
    ticket_error: str | None = None
    if payload.create_restyle_ticket:
        mode_label = (
            "Custom Design Studio"
            if updated_design.mode == "custom"
            else f"Pragmatic · {updated_design.default_theme.title()}"
        )
        refs_note = (
            f" Reference screenshots in `.design/refs/`: "
            f"{', '.join(r.filename for r in updated_design.refs)}."
            if updated_design.refs
            else ""
        )
        brand_state = (
            "present" if updated_design.has_brand_file else "removed / pragmatic dark default"
        )
        description = (
            f"Restyle `{safe_name}` to follow its configured design direction.\n\n"
            f"- **Design Mode:** `{mode_label}`\n"
            f"- **Default Theme:** `{updated_design.default_theme}`\n"
            f"- **Brand File:** `{updated_design.brand_path}` ({brand_state})\n"
            f"{refs_note}\n"
        ).strip()
        try:
            created_ticket = create_ticket(
                settings,
                project=safe_name,
                title=f"Restyle {safe_name} using .design/BRAND.md",
                description=description,
                ticket_type="task",
            )
        except TicketsServiceError as exc:
            logger.warning(
                "Saved BRAND.md for %s, but failed to queue restyle ticket: %s",
                safe_name,
                exc.detail,
            )
            ticket_error = exc.detail

    return DesignBrandSaveResponse(
        design=updated_design,
        created_ticket=created_ticket,
        ticket_error=ticket_error,
    )
