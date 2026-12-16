"""Nano Banana visual concept mockup generator for Design Studio Phase 4 (TKT-0343)."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import subprocess
import tempfile
import time
import uuid
import weakref
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path

from nostromo_hq.collectors import design_studio_chat as _ds_chat
from nostromo_hq.collectors import design_studio_common as _ds_common
from nostromo_hq.collectors import uber_agent as _ua
from nostromo_hq.collectors.design_studio_common import DesignStudioError
from nostromo_hq.collectors.uber_agent_io import (
    UberAgentError,
    _resolve_agy_binary,
    _sanitize_inline_text,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import DesignConceptRequest, DesignConceptResponse, DesignRefImage

logger = logging.getLogger(__name__)
DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS = 180.0
DesignConceptRunner = Callable[[list[str], Path, float], Awaitable[str] | str]
_DESIGN_CONCEPT_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Semaphore
] = weakref.WeakKeyDictionary()
_IMAGE_PATH_RE = re.compile(r"(/[^\s\"'<>|]+?\.(?:png|jpe?g|webp))", re.IGNORECASE)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_BRAIN_ROOT = Path.home() / ".gemini" / "antigravity-cli" / "brain"
_AGY_CONCEPT_FLAGS = ("--output-format", "json", "--disable-slash-commands", "--print-timeout")


def _get_concept_semaphore() -> asyncio.Semaphore:
    return _DESIGN_CONCEPT_SEMAPHORES.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(1))


def _require_refs_dir_with_capacity(safe_name: str, project_dir: Path) -> Path:
    refs_dir = _ds_common._resolve_refs_dir(project_dir, create=True)
    if refs_dir is None:
        raise DesignStudioError(500, "Unable to initialize .design/refs directory.")
    if len(_ds_common._list_refs_in_dir(safe_name, refs_dir)) >= _ds_common.MAX_REF_IMAGES:
        raise DesignStudioError(
            400,
            f"Maximum of {_ds_common.MAX_REF_IMAGES} reference images reached. "
            "Remove one before generating.",
        )
    return refs_dir


def _slugify_concept_label(raw: str, fallback: str = "mockup") -> str:
    cleaned = re.sub(
        r"-{2,}", "-", _ds_common._STEM_SANITIZE_RE.sub("-", raw.strip().lower()).strip("-_")
    )
    return (cleaned[:28].rstrip("-_") or fallback) if cleaned else fallback


def build_concept_prompt(
    *, project_name: str, payload: DesignConceptRequest, output_path: Path
) -> str:
    """Build an Anti-AI-Slop Nano Banana art-direction prompt from Design Studio selections."""
    arch_key = payload.archetype.strip().lower().replace("_", "-")
    presets = _ds_common.ARCHETYPE_PRESETS
    preset = presets.get(arch_key) or presets["obsidian-instrument"]
    palette = _ds_chat._normalize_hex_colors(payload.palette_hexes, list(preset["palette"]))
    vibe = _sanitize_inline_text(payload.vibe_note, max_len=360)
    custom = _sanitize_inline_text(payload.custom_prompt, max_len=600)
    lines = [
        f"Use your built-in `image-generator` (Nano Banana) subagent to create ONE high-craft UI "
        f"visual concept mockup for `{project_name}` and save it to: {output_path}",
        "ART DIRECTION (ANTI-AI-SLOP): Crisp desktop UI composition with clear hierarchy. "
        "FORBIDDEN: third-party trademarks, real brand logos, watermarks, or generic 'enterprise "
        "spaceship cockpit' layouts (heavy top bar + 4 equal KPI boxes + purple-cyan neon blobs).",
        f"- Archetype: {arch_key or 'obsidian-instrument'} ({preset['summary']})",
        f"- Boldness: {payload.boldness} | Default Lighting: {payload.default_theme}",
        f"- Composition / Layout Rhythm: "
        f"{payload.composition or payload.layout_rhythm or preset['composition']}",
        f"- Shape Language: {payload.shape_language or preset['shape_language']} | "
        f"Depth & Shadow: {payload.depth_and_shadow or preset['depth_and_shadow']} | "
        f"Surface Material: {payload.surface_material or preset['surface_material']}",
        f"- Typography Voice: {payload.typography_voice or preset['typography_voice']} "
        f"({preset['fonts']})",
        f"- Palette Hexes: {', '.join(palette)}",
        *([f"- Vibe Note: {vibe}"] if vibe else []),
        *([f"- User Refinement Request: {custom}"] if custom else []),
        'Reply ONLY with JSON: {"image_path": "<saved_path>", "summary": "<1 concise sentence>"}',
    ]
    return "\n".join(lines)


def _extract_output_metadata(raw_output: str, _depth: int = 0) -> tuple[str | None, str]:
    """Extract optional (image_path, summary) from raw agy JSON or plain stdout."""
    text = raw_output.strip()
    if not text or _depth > 4:
        return (None, "")
    for candidate in (text, *(m.group(1) for m in _ds_common._JSON_FENCE_RE.finditer(text))):
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        img = obj.get("image_path") or obj.get("path") or obj.get("file")
        summary = _sanitize_inline_text(
            str(obj.get("summary") or obj.get("description") or ""), max_len=240
        )
        if isinstance(img, str) and img.strip():
            return (img.strip(), summary)
        for key in ("result", "response", "text", "content", "output"):
            inner = obj.get(key)
            raw_inner = json.dumps(inner) if isinstance(inner, dict) else inner
            if isinstance(raw_inner, str) and raw_inner.strip():
                found = _extract_output_metadata(raw_inner, _depth + 1)
                if found[0] or found[1]:
                    return found
        if summary:
            return (None, summary)
    match = _IMAGE_PATH_RE.search(text)
    return (match.group(1) if match else None, "")


def _extract_top_level_conversation_id(raw_output: str) -> str | None:
    """Extract a validated single-segment conversation_id from the top-level agy JSON envelope."""
    try:
        obj = json.loads(raw_output.strip())
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    raw_id = next(
        (
            obj[k]
            for k in ("conversation_id", "conversationId", "session_id")
            if obj.get(k) is not None
        ),
        None,
    )
    if (
        not isinstance(raw_id, str)
        or not raw_id
        or raw_id != raw_id.strip()
        or ".." in raw_id
        or not _CONVERSATION_ID_RE.fullmatch(raw_id)
    ):
        return None
    return raw_id


def _resolve_brain_fallback_root(conversation_id: str | None) -> Path | None:
    """Return a validated, non-symlinked per-conversation brain root, or None."""
    if (
        not conversation_id
        or ".." in conversation_id
        or not _CONVERSATION_ID_RE.fullmatch(conversation_id)
        or _ALLOWED_BRAIN_ROOT.is_symlink()
    ):
        return None
    conv_root = _ALLOWED_BRAIN_ROOT / conversation_id
    if conv_root.is_symlink():
        return None
    brain_real = _ALLOWED_BRAIN_ROOT.resolve()
    conv_real = conv_root.resolve()
    if conv_real == brain_real or not conv_real.is_relative_to(brain_real):
        return None
    return conv_root


def _validate_allowed_concept_path(cand: Path, allowed_roots: tuple[Path, ...]) -> Path:
    """Confine candidate path to allowlisted roots and reject any symlinked path component."""
    if not cand.is_absolute() or ".." in cand.parts:
        raise DesignStudioError(400, "Generated concept path is outside allowed staging dirs.")
    for root in allowed_roots:
        root_real = root.resolve()
        for base in (root, root_real):
            if not cand.is_relative_to(base):
                continue
            cur = base
            for part in cand.relative_to(base).parts:
                cur = cur / part
                if cur.is_symlink():
                    raise DesignStudioError(
                        400, "Symlinked generated concept image is not allowed."
                    )
            if cand.resolve().is_relative_to(root_real):
                return cand
    raise DesignStudioError(400, "Generated concept path is outside allowed staging dirs.")


def _read_validated_concept_bytes(
    staging_dir: Path,
    staging_path: Path,
    reported_path: str | None,
    *,
    conversation_id: str | None = None,
    started_epoch: float | None = None,
) -> tuple[bytes, str, str]:
    """Locate, confine, symlink-check, mtime-check, size-check, and magic-byte validate image."""
    brain_root = (
        _resolve_brain_fallback_root(conversation_id) if started_epoch is not None else None
    )
    allowed_roots: tuple[Path, ...] = (
        (staging_dir, brain_root) if brain_root is not None else (staging_dir,)
    )
    extras = [
        p
        for p in sorted(staging_dir.iterdir())
        if p != staging_path and p.suffix.lower() in _IMAGE_SUFFIXES
    ]
    candidates = [staging_path, *extras, *([Path(reported_path)] if reported_path else [])]
    chosen: Path | None = None
    for cand in candidates:
        safe_cand = _validate_allowed_concept_path(cand, allowed_roots)
        if safe_cand.exists():
            if not safe_cand.is_file():
                raise DesignStudioError(400, "Generated concept target is not a regular file.")
            chosen = safe_cand
            break
    if chosen is None:
        raise DesignStudioError(502, "Nano Banana did not produce an image file. Try retrying.")
    try:
        st = chosen.stat()
        if (
            brain_root is not None
            and not chosen.resolve().is_relative_to(staging_dir.resolve())
            and (started_epoch is None or st.st_mtime < started_epoch)
        ):
            raise DesignStudioError(400, "Generated concept image predates this request.")
        size = st.st_size
        if size <= 0:
            raise DesignStudioError(400, "Generated concept image is empty.")
        if size > _ua.MAX_UPLOAD_BYTES:
            raise DesignStudioError(
                400, f"Generated image exceeds {_ua.MAX_UPLOAD_BYTES // (1024 * 1024)} MiB limit."
            )
        data = chosen.read_bytes()
    except DesignStudioError:
        raise
    except OSError as exc:
        raise DesignStudioError(500, f"Failed to read generated image: {exc}") from exc
    detected = _ua.detect_image_format(data) if 0 < len(data) <= _ua.MAX_UPLOAD_BYTES else None
    if detected is None:
        raise DesignStudioError(400, "Generated concept file is not a valid PNG, JPEG, or WebP.")
    return (data, detected[0], detected[1])


async def generate_design_concept(
    settings: DashboardSettings,
    project_name: str,
    payload: DesignConceptRequest,
    *,
    runner: DesignConceptRunner | None = None,
    timeout_seconds: float = DEFAULT_DESIGN_CONCEPT_TIMEOUT_SECONDS,
) -> DesignConceptResponse:
    """Generate a Nano Banana visual concept mockup and save it into <project>/.design/refs/."""
    safe_name, project_dir = _ds_common._resolve_safe_project(settings.workspace_dir, project_name)
    _require_refs_dir_with_capacity(safe_name, project_dir)
    if runner is None:
        try:
            agy_bin = _resolve_agy_binary(settings)
        except UberAgentError as exc:
            raise DesignStudioError(exc.status_code, exc.detail) from exc
    else:
        agy_bin = settings.agy_bin or "agy"
    slug = _slugify_concept_label(payload.archetype or payload.mood or safe_name)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    timeout_int = max(10, int(round(timeout_seconds)))

    async with _get_concept_semaphore():
        _require_refs_dir_with_capacity(safe_name, project_dir)
        with tempfile.TemporaryDirectory(prefix="nostromo-concept-") as tmp_dir:
            staging_dir = Path(tmp_dir)
            staging_path = staging_dir / f"concept-{slug}-{ts}.png"
            prompt = build_concept_prompt(
                project_name=safe_name, payload=payload, output_path=staging_path
            )
            argv = [agy_bin, "-p", prompt]
            if settings.uber_agent_skip_permissions:
                argv.append("--dangerously-skip-permissions")
            argv.extend([*_AGY_CONCEPT_FLAGS, f"{timeout_int}s"])
            started_epoch = min(time.time(), staging_dir.stat().st_mtime)
            try:
                if runner is not None:
                    res = runner(argv, project_dir, timeout_seconds)
                    raw_output = (
                        await asyncio.wait_for(res, timeout=timeout_seconds)
                        if inspect.isawaitable(res)
                        else str(res)
                    )
                else:
                    raw_output = await _ds_chat._default_design_chat_subprocess_runner(
                        argv, project_dir, timeout_seconds
                    )
            except (TimeoutError, subprocess.TimeoutExpired) as exc:
                raise DesignStudioError(504, "Visual concept generation timed out.") from exc
            except DesignStudioError:
                raise
            except Exception as exc:
                logger.warning("Design concept generation error for %s: %s", safe_name, exc)
                msg = _sanitize_inline_text(str(exc), max_len=260) or "Concept generation failed."
                raise DesignStudioError(502, msg) from exc
            reported_path, parsed_summary = _extract_output_metadata(raw_output)
            conversation_id = _extract_top_level_conversation_id(raw_output)
            data, verified_ext, media_type = _read_validated_concept_bytes(
                staging_dir,
                staging_path,
                reported_path,
                conversation_id=conversation_id,
                started_epoch=started_epoch,
            )

        refs_dir = _require_refs_dir_with_capacity(safe_name, project_dir)
        filename = f"concept-{slug}-{ts}{verified_ext}"
        target = refs_dir / filename
        if target.exists():
            filename = f"concept-{slug}-{ts}-{uuid.uuid4().hex[:4]}{verified_ext}"
            target = refs_dir / filename
        if target.is_symlink():
            raise DesignStudioError(400, "Symlinked destination file is not allowed.")
        try:
            _ua._atomic_write_bytes(target, data)
            st = target.stat()
        except OSError as exc:
            raise DesignStudioError(500, f"Failed to save generated concept image: {exc}") from exc
        all_refs = _ds_common._list_refs_in_dir(safe_name, refs_dir)

    saved_ref = DesignRefImage(
        filename=filename,
        url=_ds_common._build_ref_url(safe_name, filename),
        media_type=media_type,
        size_bytes=st.st_size,
        updated_at=datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
    )
    fallback = (
        f"Generated {payload.archetype or 'custom'} ({payload.default_theme}) "
        f"visual concept mockup for {safe_name}."
    )
    return DesignConceptResponse(ref=saved_ref, summary=parsed_summary or fallback, refs=all_refs)
