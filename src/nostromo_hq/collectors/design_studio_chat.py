"""AI-assisted Design Studio wizard chat runner and brand proposal synthesizer."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from nostromo_hq.collectors.design_studio_common import (
    _HEX_COLOR_RE,
    _JSON_FENCE_RE,
    ARCHETYPE_PRESETS,
    BRAND_AXIS_KEYS,
    DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
    MAX_CHAT_STDOUT_BYTES,
    MOOD_PRESET_DEFAULTS,
    DesignChatRunner,
    DesignStudioError,
    _resolve_safe_project,
)
from nostromo_hq.collectors.uber_agent_io import (
    UberAgentError,
    _drain_stream_bounded,
    _resolve_agy_binary,
    _sanitize_inline_text,
    _terminate_process_group,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    DesignBrandProposal,
    DesignChatRequest,
    DesignChatResponse,
    DesignTheme,
)

logger = logging.getLogger(__name__)

MAX_CONCURRENT_DESIGN_CHATS = 2
_DESIGN_CHAT_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_DESIGN_CHATS)


def _validate_example_urls(urls: list[str]) -> list[str]:
    """Validate user-supplied inspiration URLs strictly as http(s) metadata (never fetched)."""
    validated: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if len(cleaned) > 512 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
            raise DesignStudioError(400, f"Invalid example URL: {cleaned[:80]}")
        try:
            parsed = urlparse(cleaned)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError as exc:
            raise DesignStudioError(400, f"Invalid example URL: {cleaned[:80]}") from exc
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not hostname:
            raise DesignStudioError(
                400,
                f"Example URLs must use http:// or https:// with a valid host: {cleaned[:80]}",
            )
        if parsed.username or parsed.password:
            raise DesignStudioError(400, "Example URLs must not include embedded credentials.")
        if cleaned not in seen:
            seen.add(cleaned)
            validated.append(cleaned)
    return validated


def _normalize_hex_colors(raw_colors: Any, fallback: list[str]) -> list[str]:
    """Normalize a list of hex color codes into crisp uppercase #RRGGBB values."""
    normalized: list[str] = []
    candidates: list[str] = []
    if isinstance(raw_colors, list):
        candidates = [str(item) for item in raw_colors if isinstance(item, str)]
    elif isinstance(raw_colors, str):
        candidates = _HEX_COLOR_RE.findall(raw_colors)

    for token in candidates:
        match = _HEX_COLOR_RE.search(token.strip())
        if not match:
            continue
        hex_code = match.group(0).upper()
        if len(hex_code) == 4:
            hex_code = "#" + "".join(ch * 2 for ch in hex_code[1:])
        if hex_code not in normalized:
            normalized.append(hex_code)
        if len(normalized) >= 6:
            break
    return normalized if len(normalized) >= 2 else list(fallback)


def _preset_for_mood(
    mood: str,
    default_theme: DesignTheme,
    archetype: str = "",
) -> dict[str, Any]:
    """Resolve archetype or legacy mood preset defaults by slug or label substring."""
    arch_key = archetype.strip().lower().replace("_", "-")
    if arch_key in ARCHETYPE_PRESETS:
        arch = ARCHETYPE_PRESETS[arch_key]
        return {
            "label": mood.strip() or arch_key,
            "default_theme": arch["default_theme"],
            "palette_hexes": list(arch["palette"]),
            "typography": arch["fonts"],
            "mood_summary": arch["summary"],
            "style_rules": [
                arch["summary"],
                "Bundle self-hosted .woff2 fonts with explicit @font-face and font-display: swap",
                "Maintain WCAG AA >= 4.5:1 contrast across both Dark and Light themes",
            ],
        }
    key = mood.strip().lower().replace(" ", "-").replace("/", "-").replace("--", "-")
    if key in ARCHETYPE_PRESETS:
        arch = ARCHETYPE_PRESETS[key]
        return {
            "label": mood.strip() or key,
            "default_theme": arch["default_theme"],
            "palette_hexes": list(arch["palette"]),
            "typography": arch["fonts"],
            "mood_summary": arch["summary"],
            "style_rules": [
                arch["summary"],
                "Bundle self-hosted .woff2 fonts with explicit @font-face and font-display: swap",
                "Maintain WCAG AA >= 4.5:1 contrast across both Dark and Light themes",
            ],
        }
    if key in MOOD_PRESET_DEFAULTS:
        return MOOD_PRESET_DEFAULTS[key]
    for slug, preset in MOOD_PRESET_DEFAULTS.items():
        if slug in key or preset["label"].lower() in mood.strip().lower():
            return preset
    if default_theme == "light":
        return MOOD_PRESET_DEFAULTS["minimal-consumer-app"]
    return MOOD_PRESET_DEFAULTS["dark-studio"]


_ANTI_SLOP_ART_DIRECTOR_RULES: tuple[str, ...] = (
    "ANTI-AI-SLOP ART DIRECTOR MANDATE (grounded in ~/.gemini/workflows/anti-slop-playbook.md):",
    "- Actively REJECT generic AI-slop templates: default Inter-only monotony, purple-to-cyan "
    "gradients, uniform nested card grids, glowing neon glass blobs, and the 'enterprise "
    "spaceship cockpit' skeleton (heavy top bar + 4 equal KPI boxes + bordered dark cards).",
    "- Design the COMPLETE visual picture — composition, silhouettes/shape_language, "
    "lighting/depth_and_shadow, surface_material, and expressive typography — never a "
    "color-only palette swap.",
    "- Require REAL self-hosted .woff2 font pairings bundled under static/fonts/ (or "
    "extension/fonts/ for browser extensions) with explicit @font-face + font-display: swap; "
    "pair distinct display, body, and mono voices (never fake external font stacks).",
    "- Preserve daily human ergonomics: WCAG AA >= 4.5:1 contrast, tabular-nums on live metrics, "
    "0px hover CLS, native modal scrolling, and clean 390x844 mobile ergonomics.",
)


def _extract_selected_axes(payload: DesignChatRequest) -> dict[str, str]:
    """Collect active breakout axis selections from a DesignChatRequest."""
    axes: dict[str, str] = {}
    for key in BRAND_AXIS_KEYS:
        raw = getattr(payload, key, "")
        if isinstance(raw, str) and raw.strip():
            axes[key] = raw.strip()
    return axes


def _synthesize_brand_markdown(
    *,
    project_name: str,
    mood_label: str,
    default_theme: DesignTheme,
    palette_hexes: list[str],
    typography: str,
    mood_summary: str,
    style_rules: list[str],
    example_urls: list[str],
    ref_filenames: list[str],
    axes: dict[str, str] | None = None,
) -> str:
    """Build a crisp, ready-to-save .design/BRAND.md document from structured proposal fields."""
    swatches_line = ", ".join(f"`{hx}`" for hx in palette_hexes)
    rules_md = "\n".join(f"- {rule}" for rule in style_rules)
    frontmatter_lines = [
        "---",
        "mode: custom",
        f"default_theme: {default_theme}",
        "user_theme_switch: true",
        f"mood: {mood_label}",
    ]
    if axes:
        for key in BRAND_AXIS_KEYS:
            val = axes.get(key)
            if isinstance(val, str):
                sanitized = _sanitize_inline_text(val, max_len=64)
                if sanitized:
                    frontmatter_lines.append(f"{key}: {sanitized}")
    frontmatter_lines.append("---")

    lines = [
        *frontmatter_lines,
        "",
        f"# Brand Brief — {project_name}",
        "",
        f"> {mood_summary}",
        "",
        "## Palette",
        f"- **Core Swatches:** {swatches_line}",
        f"- **Default Lighting:** `{default_theme}`",
        "",
        "## Typography & Self-Hosted Fonts",
        f"- {typography}",
        "- Bundle self-hosted `.woff2` files in `static/fonts/` (or `extension/fonts/`) with "
        "`@font-face` + `font-display: swap` (zero silent system fallbacks).",
        "",
        "## Style Rules",
        rules_md or "- Maintain WCAG AA >= 4.5:1 contrast across all surfaces and controls.",
    ]
    if example_urls:
        lines.extend(["", "## Inspiration URLs (Metadata Only)"])
        lines.extend(f"- {url}" for url in example_urls)
    if ref_filenames:
        lines.extend(["", "## Reference Screenshots (`.design/refs/`)"])
        lines.extend(f"- `.design/refs/{name}`" for name in ref_filenames)
    return "\n".join(lines).strip() + "\n"


def _build_design_chat_prompt(
    *,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_paths: list[Path],
) -> str:
    """Build a compact read-only Anti-AI-Slop Art Director consultation prompt for agy."""
    preset = _preset_for_mood(payload.mood, payload.default_theme, payload.archetype)
    mood_label = _sanitize_inline_text(payload.mood or preset["label"], max_len=80)
    vibe_note = _sanitize_inline_text(payload.vibe_note, max_len=400)
    selected_axes = _extract_selected_axes(payload)

    lines = [
        "You are an opinionated Anti-AI-Slop Art Director & UI Designer consulting in nostromo-hq.",
        "IMPORTANT: Read-only consultation only. Do NOT modify any files or fetch external URLs.",
        "",
        *_ANTI_SLOP_ART_DIRECTOR_RULES,
        "",
        f"Project: {project_name}",
        f"Selected Mood: {mood_label}",
        f"Preferred Default Theme: {payload.default_theme}",
    ]
    if selected_axes:
        lines.append("Selected Breakout Axes (honor and persist in BRAND.md frontmatter):")
        for key in BRAND_AXIS_KEYS:
            if key in selected_axes:
                lines.append(f"- {key}: {selected_axes[key]}")
    if vibe_note:
        lines.append(f"User Vibe Note: {vibe_note}")
    if validated_urls:
        lines.append("Inspiration URLs (metadata reference only — do NOT browse/fetch):")
        lines.extend(f"- {u}" for u in validated_urls)
    if ref_paths:
        lines.append("Attached Reference Screenshots (you may inspect locally with read_file):")
        lines.extend(f"- {path}" for path in ref_paths)
    if payload.draft_brand.strip():
        lines.extend(["", "Current Draft BRAND.md:", payload.draft_brand.strip()[:6000]])

    if payload.messages:
        lines.append("")
        lines.append("Conversation History:")
        for msg in payload.messages[-10:]:
            role_label = "User" if msg.role == "user" else "UI Designer"
            content = _sanitize_inline_text(msg.content, max_len=1000)
            if content:
                lines.append(f"- {role_label}: {content}")

    lines.extend(
        [
            "",
            "Respond ONLY with a single JSON object (no surrounding commentary) matching:",
            "{",
            '  "reply": "2-4 crisp sentences proposing whole-picture form, silhouette, lighting, '
            'and typography choices",',
            '  "proposal": {',
            '    "palette_hexes": ["#Canvas", "#Surface", "#Ink", "#Accent"],',
            '    "typography": "Display / Body / Mono self-hosted .woff2 pairing",',
            '    "mood_summary": "1-2 sentence aesthetic character summary",',
            '    "style_rules": ["Concise rule on composition/shape/shadow/self-hosted .woff2"],',
            '    "default_theme": "dark or light",',
            '    "brand_markdown": "Complete ready-to-save .design/BRAND.md with YAML '
            "frontmatter (mode: custom, default_theme, archetype, boldness, composition, "
            'shape_language, depth_and_shadow, surface_material, typography_voice)"',
            "  }",
            "}",
        ]
    )
    return "\n".join(lines)


def _extract_json_dict(raw_output: str, *, _depth: int = 0) -> dict[str, Any] | None:
    """Extract a valid design proposal JSON object from raw agy stdout, unwrapping envelopes."""
    if _depth > 4:
        return None
    text = raw_output.strip()
    if not text:
        return None

    def _try_parse(candidate: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _unwrap_or_validate(obj: dict[str, Any], depth: int) -> dict[str, Any] | None:
        if depth > 4:
            return None
        has_proposal = isinstance(obj.get("proposal"), dict)
        has_reply = isinstance(obj.get("reply"), str) and bool(obj["reply"].strip())
        if has_proposal or has_reply:
            return obj
        # Unwrap agy --output-format json wrapper if present.
        for key in ("result", "response", "text", "content", "output"):
            inner = obj.get(key)
            if isinstance(inner, dict):
                nested = _unwrap_or_validate(inner, depth + 1)
                if nested is not None:
                    return nested
            elif isinstance(inner, str) and inner.strip():
                nested = _extract_json_dict(inner, _depth=depth + 1)
                if nested is not None:
                    return nested
        return None

    top = _try_parse(text)
    if top is not None:
        return _unwrap_or_validate(top, _depth)

    for fence_match in _JSON_FENCE_RE.finditer(text):
        parsed_fence = _try_parse(fence_match.group(1))
        if parsed_fence is not None:
            valid = _unwrap_or_validate(parsed_fence, _depth + 1)
            if valid is not None:
                return valid

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed_slice = _try_parse(text[start : end + 1])
        if parsed_slice is not None:
            return _unwrap_or_validate(parsed_slice, _depth + 1)
    return None


def _build_parsed_design_response(
    parsed: dict[str, Any],
    *,
    preset: dict[str, Any],
    mood_label: str,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_filenames: list[str],
) -> DesignChatResponse:
    """Build a structured ``DesignChatResponse`` from a parsed JSON dictionary."""
    raw_reply = parsed.get("reply")
    reply = (
        raw_reply.strip()
        if isinstance(raw_reply, str) and raw_reply.strip()
        else "Updated your Brand Brief proposal based on your direction."
    )
    prop = parsed.get("proposal") if isinstance(parsed.get("proposal"), dict) else {}

    raw_theme = str(prop.get("default_theme") or payload.default_theme).strip().lower()
    theme: DesignTheme = "light" if raw_theme == "light" else "dark"
    palette = _normalize_hex_colors(prop.get("palette_hexes"), preset["palette_hexes"])
    typography = _sanitize_inline_text(prop.get("typography"), max_len=180) or preset["typography"]
    mood_summary = (
        _sanitize_inline_text(prop.get("mood_summary"), max_len=360) or preset["mood_summary"]
    )

    raw_rules = prop.get("style_rules")
    style_rules = (
        [cleaned for rule in raw_rules[:8] if (cleaned := _sanitize_inline_text(rule, max_len=200))]
        if isinstance(raw_rules, list)
        else []
    ) or list(preset["style_rules"])

    raw_md = prop.get("brand_markdown")
    brand_markdown = (
        raw_md.strip() + "\n"
        if isinstance(raw_md, str) and raw_md.strip()
        else _synthesize_brand_markdown(
            project_name=project_name,
            mood_label=mood_label,
            default_theme=theme,
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            example_urls=validated_urls,
            ref_filenames=ref_filenames,
            axes=_extract_selected_axes(payload),
        )
    )
    return DesignChatResponse(
        reply=reply,
        proposal=DesignBrandProposal(
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            default_theme=theme,
            brand_markdown=brand_markdown,
        ),
        used_fallback=False,
    )


def _build_fallback_design_response(
    raw_output: str,
    *,
    preset: dict[str, Any],
    mood_label: str,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_filenames: list[str],
) -> DesignChatResponse:
    """Recover gracefully when agy returns plain text or malformed JSON."""
    unwrapped_text = raw_output.strip()
    try:
        envelope = json.loads(unwrapped_text)
        if isinstance(envelope, dict):
            for key in ("result", "response", "text", "content"):
                if isinstance(envelope.get(key), str) and envelope[key].strip():
                    unwrapped_text = envelope[key].strip()
                    break
    except json.JSONDecodeError:
        pass

    clean_reply = _sanitize_inline_text(unwrapped_text, max_len=480) or (
        "The UI Designer returned an unstructured reply; kept your current brief structured "
        "using the selected mood preset."
    )
    palette = _normalize_hex_colors(unwrapped_text, preset["palette_hexes"])
    theme = payload.default_theme
    typography = preset["typography"]
    mood_summary = (
        _sanitize_inline_text(payload.vibe_note, max_len=240)
        if payload.vibe_note.strip()
        else preset["mood_summary"]
    )
    style_rules = list(preset["style_rules"])
    brand_markdown = (
        payload.draft_brand.strip() + "\n"
        if payload.draft_brand.strip()
        else _synthesize_brand_markdown(
            project_name=project_name,
            mood_label=mood_label,
            default_theme=theme,
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            example_urls=validated_urls,
            ref_filenames=ref_filenames,
            axes=_extract_selected_axes(payload),
        )
    )
    return DesignChatResponse(
        reply=clean_reply,
        proposal=DesignBrandProposal(
            palette_hexes=palette,
            typography=typography,
            mood_summary=mood_summary,
            style_rules=style_rules,
            default_theme=theme,
            brand_markdown=brand_markdown,
        ),
        used_fallback=True,
    )


def _parse_design_chat_output(
    raw_output: str,
    *,
    project_name: str,
    payload: DesignChatRequest,
    validated_urls: list[str],
    ref_filenames: list[str],
) -> DesignChatResponse:
    """Parse structured JSON from agy output, recovering cleanly from malformed/non-JSON output."""
    preset = _preset_for_mood(payload.mood, payload.default_theme, payload.archetype)
    mood_label = _sanitize_inline_text(payload.mood or preset["label"], max_len=80)
    parsed = _extract_json_dict(raw_output)
    if parsed is not None:
        return _build_parsed_design_response(
            parsed,
            preset=preset,
            mood_label=mood_label,
            project_name=project_name,
            payload=payload,
            validated_urls=validated_urls,
            ref_filenames=ref_filenames,
        )
    return _build_fallback_design_response(
        raw_output,
        preset=preset,
        mood_label=mood_label,
        project_name=project_name,
        payload=payload,
        validated_urls=validated_urls,
        ref_filenames=ref_filenames,
    )


async def _default_design_chat_subprocess_runner(
    argv: list[str],
    cwd: Path,
    timeout_seconds: float,
) -> str:
    """Execute read-only agy consultation asynchronously with bounded output and timeout."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )

    async def _collect() -> tuple[bytes, bytes, int]:
        stdout_task = (
            asyncio.create_task(_drain_stream_bounded(proc.stdout, max_bytes=MAX_CHAT_STDOUT_BYTES))
            if proc.stdout is not None
            else None
        )
        stderr_task = (
            asyncio.create_task(_drain_stream_bounded(proc.stderr, max_bytes=16384))
            if proc.stderr is not None
            else None
        )
        try:
            stdout_bytes = await stdout_task if stdout_task is not None else b""
            stderr_bytes = await stderr_task if stderr_task is not None else b""
            returncode = await proc.wait()
            return (stdout_bytes, stderr_bytes, returncode)
        finally:
            for task in (stdout_task, stderr_task):
                if task is not None and not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task

    try:
        stdout_bytes, stderr_bytes, returncode = await asyncio.wait_for(
            _collect(),
            timeout=timeout_seconds,
        )
    except TimeoutError as exc:
        await _terminate_process_group(proc)
        raise TimeoutError("UI Designer consultation timed out.") from exc
    except asyncio.CancelledError:
        await _terminate_process_group(proc)
        raise
    finally:
        if proc.returncode is None:
            await _terminate_process_group(proc)

    if returncode != 0:
        err_text = _sanitize_inline_text(
            stderr_bytes.decode("utf-8", errors="replace"),
            max_len=240,
        )
        raise RuntimeError(
            f"UI Designer consultation failed (exit {returncode})"
            + (f": {err_text}" if err_text else ".")
        )

    return stdout_bytes.decode("utf-8", errors="replace")


async def run_design_chat(
    settings: DashboardSettings,
    project_name: str,
    payload: DesignChatRequest,
    *,
    runner: DesignChatRunner | None = None,
    timeout_seconds: float = DEFAULT_DESIGN_CHAT_TIMEOUT_SECONDS,
) -> DesignChatResponse:
    """Validate wizard state and run a fast read-only UI Designer consultation via agy."""
    safe_name, project_dir = _resolve_safe_project(settings.workspace_dir, project_name)
    validated_urls = _validate_example_urls(payload.example_urls)

    ref_paths: list[Path] = []
    validated_ref_names: list[str] = []
    seen_refs: set[str] = set()
    for raw_ref in payload.ref_filenames:
        if raw_ref in seen_refs:
            continue
        seen_refs.add(raw_ref)
        try:
            from nostromo_hq.collectors.design_studio import resolve_project_design_ref

            resolved_ref, _media = resolve_project_design_ref(settings, safe_name, raw_ref)
        except DesignStudioError as exc:
            # Missing or invalid ref filename in chat request is a 400 client validation error.
            raise DesignStudioError(
                400,
                f"Invalid or missing reference image '{raw_ref}'.",
            ) from exc
        ref_paths.append(resolved_ref)
        validated_ref_names.append(resolved_ref.name)

    prompt = _build_design_chat_prompt(
        project_name=safe_name,
        payload=payload,
        validated_urls=validated_urls,
        ref_paths=ref_paths,
    )

    if runner is not None:
        agy_bin = settings.agy_bin or "agy"
    else:
        try:
            agy_bin = _resolve_agy_binary(settings)
        except UberAgentError as exc:
            raise DesignStudioError(exc.status_code, exc.detail) from exc

    timeout_int = max(5, int(round(timeout_seconds)))
    argv = [
        agy_bin,
        "-p",
        prompt,
        "--mode",
        "plan",
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        f"{timeout_int}s",
    ]

    if _DESIGN_CHAT_SEMAPHORE.locked():
        raise DesignStudioError(
            429,
            "Too many concurrent UI Designer consultations; try again shortly.",
        )

    async with _DESIGN_CHAT_SEMAPHORE:
        try:
            if runner is not None:
                result = runner(argv, project_dir, timeout_seconds)
                raw_output = (
                    await asyncio.wait_for(result, timeout=timeout_seconds)
                    if inspect.isawaitable(result)
                    else str(result)
                )
            else:
                raw_output = await _default_design_chat_subprocess_runner(
                    argv,
                    project_dir,
                    timeout_seconds,
                )
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise DesignStudioError(
                504,
                "UI Designer consultation timed out. Retry or continue editing your draft brief.",
            ) from exc
        except DesignStudioError:
            raise
        except Exception as exc:
            logger.warning("Design Studio chat error for %s: %s", safe_name, exc)
            raise DesignStudioError(
                502,
                _sanitize_inline_text(str(exc), max_len=260) or "UI Designer consultation failed.",
            ) from exc

    return _parse_design_chat_output(
        raw_output,
        project_name=safe_name,
        payload=payload,
        validated_urls=validated_urls,
        ref_filenames=validated_ref_names,
    )
