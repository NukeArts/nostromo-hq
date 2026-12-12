"""Deterministic backend, security, CSS/WCAG, and JS DOM tests for TKT-0055 Design Studio."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import design_studio as ds_mod
from nostromo_hq.collectors.tickets import TicketsServiceError
from nostromo_hq.collectors.uber_agent import MAX_UPLOAD_BYTES
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketSummary

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 32
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"VP8 " + b"\x00" * 24


def _make_client(
    tmp_path: Path,
    *,
    workspace_dir: Path | None = None,
    design_chat_runner: Any = None,
    design_chat_timeout_seconds: float = 5.0,
) -> TestClient:
    ws = workspace_dir or (tmp_path / "workspace")
    ws.mkdir(parents=True, exist_ok=True)
    return TestClient(
        create_app(
            DashboardSettings(
                workspace_dir=ws,
                telemetry_file=tmp_path / "runs.jsonl",
                crew_state_dir=tmp_path / "crew-state",
                autopilot_state_dir=tmp_path / "autopilot-state",
            ),
            design_chat_runner=design_chat_runner,
            design_chat_timeout_seconds=design_chat_timeout_seconds,
        )
    )


def _find_node_binary() -> str:
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in cache_root.glob(
            "archive-v0/*/lib/python*/site-packages/playwright/driver/node"
        ):
            if candidate.is_file():
                return str(candidate)
    raise AssertionError("Node.js runtime not found for deterministic JS verification")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    assert len(cleaned) == 6
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.722 * 0 + 0.0722 * _channel(b)


def _contrast_ratio(hex_fg: str, hex_bg: str) -> float:
    l1 = _relative_luminance(_hex_to_rgb(hex_fg))
    l2 = _relative_luminance(_hex_to_rgb(hex_bg))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class _DesignHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.title_attrs: list[tuple[str, str]] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k: (v or "") for k, v in attrs}
        if amap.get("id"):
            self.ids.add(amap["id"])
        if "title" in amap:
            self.title_attrs.append((tag, amap.get("id", "")))
        if tag == "link" and amap.get("rel") == "stylesheet" and amap.get("href"):
            self.stylesheets.append(amap["href"])
        if tag == "script" and amap.get("src"):
            self.scripts.append(amap["src"])


# ---------------------------------------------------------------------------
# AC-1: Design Read, Mode Parsing & Workspace/Overview Summary Fields
# ---------------------------------------------------------------------------


def test_ac1_design_read_mode_parsing_and_summaries(tmp_path: Path) -> None:
    """AC-1: Detect pragmatic dark/light vs custom modes and surface summary fields."""
    ws = tmp_path / "workspace"
    (ws / "alpha-dark").mkdir(parents=True)

    beta = ws / "beta-light"
    (beta / ".design").mkdir(parents=True)
    (beta / ".design" / "BRAND.md").write_text(
        ds_mod.build_pragmatic_light_brand_markdown(),
        encoding="utf-8",
    )

    gamma = ws / "gamma-custom"
    (gamma / ".design" / "refs").mkdir(parents=True)
    (gamma / ".design" / "BRAND.md").write_text(
        "---\nmode: custom\ndefault_theme: light\n---\n\n# Gamma Brand\n\nCrisp editorial.\n",
        encoding="utf-8",
    )
    (gamma / ".design" / "refs" / "inspo-1.png").write_bytes(PNG_BYTES)
    (gamma / ".design" / "refs" / "ignored.txt").write_text("nope", encoding="utf-8")

    # Symlinked .design in passive summary should degrade safely to pragmatic/dark
    delta = ws / "delta-symlink"
    delta.mkdir(parents=True)
    outside = tmp_path / "outside-design"
    outside.mkdir()
    (outside / "BRAND.md").write_text("# Secret\n", encoding="utf-8")
    (delta / ".design").symlink_to(outside)

    client = _make_client(tmp_path, workspace_dir=ws)

    r_dark = client.get("/api/projects/alpha-dark/design")
    assert r_dark.status_code == 200
    d_dark = r_dark.json()
    assert d_dark["mode"] == "pragmatic"
    assert d_dark["default_theme"] == "dark"
    assert d_dark["user_theme_switch"] is True
    assert d_dark["has_brand_file"] is False
    assert d_dark["brand_markdown"] == ""
    assert d_dark["refs"] == []

    r_light = client.get("/api/projects/beta-light/design")
    assert r_light.status_code == 200
    d_light = r_light.json()
    assert d_light["mode"] == "pragmatic"
    assert d_light["default_theme"] == "light"
    assert d_light["user_theme_switch"] is True
    assert d_light["has_brand_file"] is True

    r_custom = client.get("/api/projects/gamma-custom/design")
    assert r_custom.status_code == 200
    d_custom = r_custom.json()
    assert d_custom["mode"] == "custom"
    assert d_custom["default_theme"] == "light"
    assert d_custom["has_brand_file"] is True
    assert "# Gamma Brand" in d_custom["brand_markdown"]
    assert [ref["filename"] for ref in d_custom["refs"]] == ["inspo-1.png"]

    # Explicit Design Studio endpoint MUST reject symlinked .design with 400
    assert client.get("/api/projects/delta-symlink/design").status_code == 400

    # Invalid/missing project checks
    assert client.get("/api/projects/..secret/design").status_code == 400
    assert client.get("/api/projects/does-not-exist/design").status_code == 404

    # Compact summary fields on /api/workspaces and /api/projects/{project}
    ws_resp = client.get("/api/workspaces")
    assert ws_resp.status_code == 200
    by_name = {p["name"]: p for p in ws_resp.json()["projects"]}
    assert (
        by_name["alpha-dark"]["design_mode"],
        by_name["alpha-dark"]["design_default_theme"],
    ) == (
        "pragmatic",
        "dark",
    )
    assert (
        by_name["beta-light"]["design_mode"],
        by_name["beta-light"]["design_default_theme"],
    ) == (
        "pragmatic",
        "light",
    )
    assert (
        by_name["gamma-custom"]["design_mode"],
        by_name["gamma-custom"]["design_default_theme"],
    ) == ("custom", "light")
    assert (
        by_name["delta-symlink"]["design_mode"],
        by_name["delta-symlink"]["design_default_theme"],
    ) == ("pragmatic", "dark")

    ov_resp = client.get("/api/projects/gamma-custom")
    assert ov_resp.status_code == 200
    assert ov_resp.json()["design_mode"] == "custom"
    assert ov_resp.json()["design_default_theme"] == "light"


# ---------------------------------------------------------------------------
# AC-2: Safe Ref Image CRUD, Polyglot/Fake-Extension, Traversal & Symlinks
# ---------------------------------------------------------------------------


def test_ac2_ref_image_upload_serve_delete_and_security_probes(tmp_path: Path) -> None:
    """AC-2 & AC-7: PNG/JPEG/WebP CRUD, 5 MiB cap, polyglot/fake-ext, traversal & symlink blocks."""
    ws = tmp_path / "workspace"
    proj = ws / "studio-app"
    proj.mkdir(parents=True)
    secret_file = tmp_path / "host-secret.png"
    secret_file.write_bytes(PNG_BYTES)

    client = _make_client(tmp_path, workspace_dir=ws)

    # 1. Multipart PNG upload
    up_png = client.post(
        "/api/projects/studio-app/design/refs",
        files={"file": ("Hero Shot!!.PNG", PNG_BYTES, "image/png")},
    )
    assert up_png.status_code == 201
    png_meta = up_png.json()
    assert png_meta["filename"].startswith("hero-shot-")
    assert png_meta["filename"].endswith(".png")
    assert png_meta["media_type"] == "image/png"
    assert png_meta["size_bytes"] == len(PNG_BYTES)

    # 2. Raw binary JPEG & WebP uploads
    up_jpg = client.post(
        "/api/projects/studio-app/design/refs",
        content=JPEG_BYTES,
        headers={"Content-Type": "image/jpeg", "X-Upload-Filename": "mood.jpg"},
    )
    assert up_jpg.status_code == 201
    assert up_jpg.json()["filename"].endswith(".jpg")

    up_webp = client.post(
        "/api/projects/studio-app/design/refs",
        content=WEBP_BYTES,
        headers={"Content-Type": "image/webp", "X-Upload-Filename": "card.webp"},
    )
    assert up_webp.status_code == 201
    assert up_webp.json()["filename"].endswith(".webp")

    # 3. Serve image with nosniff & no-store headers
    served = client.get(png_meta["url"])
    assert served.status_code == 200
    assert served.content == PNG_BYTES
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "no-store"
    assert served.headers["content-type"].startswith("image/png")

    # 4. Reject oversized (> 5 MiB), empty, wrong magic bytes, fake extensions, polyglot MIME
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            content=b"",
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    oversized = PNG_BYTES + (b"\x00" * (MAX_UPLOAD_BYTES + 1))
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            content=oversized,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            files={"file": ("evil.png", b"<svg onload=alert(1)></svg>", "image/png")},
        ).status_code
        == 400
    )
    # Fake extension: PNG bytes claiming .jpg or .html
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            files={"file": ("fake.jpg", PNG_BYTES, "application/octet-stream")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            files={"file": ("polyglot.html", PNG_BYTES, "application/octet-stream")},
        ).status_code
        == 400
    )
    # Mismatched MIME header
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/jpeg"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/projects/studio-app/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/svg+xml"},
        ).status_code
        == 400
    )

    # 5. Path traversal and missing file checks on GET & DELETE
    assert client.get("/api/projects/studio-app/design/refs/..%2Fsecret.png").status_code == 400
    assert client.get("/api/projects/studio-app/design/refs/.hidden.png").status_code == 400
    assert client.get("/api/projects/studio-app/design/refs/missing.png").status_code == 404
    assert client.delete("/api/projects/studio-app/design/refs/..%2Fsecret.png").status_code == 400
    assert client.delete("/api/projects/studio-app/design/refs/missing.png").status_code == 404

    # 6. Symlinked ref file (both valid target and broken target) MUST return 400
    refs_dir = proj / ".design" / "refs"
    (refs_dir / "escape.png").symlink_to(secret_file)
    (refs_dir / "broken.png").symlink_to(tmp_path / "nonexistent.png")
    assert client.get("/api/projects/studio-app/design/refs/escape.png").status_code == 400
    assert client.delete("/api/projects/studio-app/design/refs/escape.png").status_code == 400
    assert client.get("/api/projects/studio-app/design/refs/broken.png").status_code == 400
    assert client.delete("/api/projects/studio-app/design/refs/broken.png").status_code == 400

    # 7. Delete valid ref succeeds and returns remaining refs
    del_resp = client.delete(png_meta["url"])
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == png_meta["filename"]
    remaining = {r["filename"] for r in del_resp.json()["refs"]}
    assert png_meta["filename"] not in remaining
    assert up_jpg.json()["filename"] in remaining

    # 8. Symlinked .design/refs directory blocks upload, get, delete
    sym_proj = ws / "sym-refs-proj"
    (sym_proj / ".design").mkdir(parents=True)
    outside_refs = tmp_path / "outside-refs"
    outside_refs.mkdir()
    (outside_refs / "leak.png").write_bytes(PNG_BYTES)
    (sym_proj / ".design" / "refs").symlink_to(outside_refs)
    assert (
        client.post(
            "/api/projects/sym-refs-proj/design/refs",
            content=PNG_BYTES,
            headers={"Content-Type": "image/png"},
        ).status_code
        == 400
    )
    assert client.get("/api/projects/sym-refs-proj/design/refs/leak.png").status_code == 400
    assert client.delete("/api/projects/sym-refs-proj/design/refs/leak.png").status_code == 400


# ---------------------------------------------------------------------------
# AC-3: Mockable UI Designer Chat Consultation, Validation & Recovery
# ---------------------------------------------------------------------------


def test_ac3_design_chat_mocked_runner_validation_and_recovery(tmp_path: Path) -> None:
    """AC-3 & AC-7: Validated URLs/refs, read-only agy args, malformed & timeout recovery."""
    ws = tmp_path / "workspace"
    proj = ws / "shop-app"
    (proj / ".design" / "refs").mkdir(parents=True)
    (proj / ".design" / "refs" / "ref-a.png").write_bytes(PNG_BYTES)

    captured: list[tuple[list[str], Path, float]] = []

    async def structured_runner(argv: list[str], cwd: Path, timeout: float) -> str:
        captured.append((argv, cwd, timeout))
        inner = {
            "reply": "Warm parchment canvas with deep forest accents gives a tactile club feel.",
            "proposal": {
                "palette_hexes": ["#f7f2ea", "#fffdf9", "#1e1915", "#1f5e4b"],
                "typography": "Fraunces / Plus Jakarta Sans",
                "mood_summary": "Warm editorial club storefront with calm contrast.",
                "style_rules": [
                    "Keep header quiet with a single forest primary CTA",
                    "Use 1px warm borders and >= 4.5:1 ink contrast",
                ],
                "default_theme": "light",
                "brand_markdown": (
                    "---\nmode: custom\ndefault_theme: light\n---\n\n# Shop App Brand\n"
                ),
            },
        }
        return json.dumps({"result": f"```json\n{json.dumps(inner)}\n```"})

    client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=structured_runner)
    resp = client.post(
        "/api/projects/shop-app/design/chat",
        json={
            "mood": "Warm Club / Brand Shop",
            "vibe_note": "Tactile stationery shop vibe",
            "example_urls": ["https://linear.app", "http://example.com/inspo"],
            "ref_filenames": ["ref-a.png"],
            "messages": [{"role": "user", "content": "Draft brief from mood & refs"}],
            "draft_brand": "",
            "default_theme": "light",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["used_fallback"] is False
    assert "forest accents" in body["reply"]
    assert body["proposal"]["palette_hexes"] == ["#F7F2EA", "#FFFDF9", "#1E1915", "#1F5E4B"]
    assert body["proposal"]["default_theme"] == "light"
    assert "# Shop App Brand" in body["proposal"]["brand_markdown"]

    assert len(captured) == 1
    argv, cwd, _timeout = captured[0]
    assert cwd == proj.resolve()
    assert "--mode" in argv and "plan" in argv
    assert "--disable-slash-commands" in argv
    assert "--dangerously-skip-permissions" not in argv
    prompt_arg = argv[argv.index("-p") + 1]
    assert "https://linear.app" in prompt_arg
    assert "ref-a.png" in prompt_arg

    # Reject non-http(s) URLs, embedded credentials, and nonexistent/traversal ref filenames
    for bad_url in (
        "javascript:alert(1)",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "https://user:pass@example.com",
    ):
        bad_resp = client.post(
            "/api/projects/shop-app/design/chat",
            json={"example_urls": [bad_url], "messages": [{"role": "user", "content": "hi"}]},
        )
        assert bad_resp.status_code == 400

    for bad_ref in ("../escape.png", "does-not-exist.png"):
        bad_resp = client.post(
            "/api/projects/shop-app/design/chat",
            json={"ref_filenames": [bad_ref], "messages": [{"role": "user", "content": "hi"}]},
        )
        assert bad_resp.status_code == 400

    # Malformed / plain-text agy output recovers gracefully instead of 500
    def malformed_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return "Try using #101820 canvas with #F2AA4C gold highlights and clean typography."

    malformed_client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=malformed_runner)
    fallback_resp = malformed_client.post(
        "/api/projects/shop-app/design/chat",
        json={
            "mood": "Dark Studio",
            "messages": [{"role": "user", "content": "Try gold"}],
            "default_theme": "dark",
        },
    )
    assert fallback_resp.status_code == 200
    fb = fallback_resp.json()
    assert fb["used_fallback"] is True
    assert "#101820" in fb["proposal"]["palette_hexes"]
    assert "#F2AA4C" in fb["proposal"]["palette_hexes"]
    assert "mode: custom" in fb["proposal"]["brand_markdown"]

    # Timeout from runner maps cleanly to HTTP 504
    async def timeout_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        raise TimeoutError("timed out")

    timeout_client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=timeout_runner)
    to_resp = timeout_client.post(
        "/api/projects/shop-app/design/chat",
        json={"messages": [{"role": "user", "content": "Draft"}]},
    )
    assert to_resp.status_code == 504
    assert "timed out" in to_resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# AC-4: Brand Persistence, Round-Trip & Optional Restyle Ticket
# ---------------------------------------------------------------------------


def test_ac4_brand_save_roundtrip_and_restyle_ticket_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC-4 & AC-7: Pragmatic Light <-> Custom <-> Pragmatic Dark round-trip + restyle ticket."""
    ws = tmp_path / "workspace"
    proj = ws / "portal"
    (proj / ".design" / "refs").mkdir(parents=True)
    (proj / ".design" / "refs" / "keep-me.png").write_bytes(PNG_BYTES)

    client = _make_client(tmp_path, workspace_dir=ws)

    # 1. Save Pragmatic · Light
    r1 = client.put(
        "/api/projects/portal/design/brand",
        json={"mode": "pragmatic", "default_theme": "light", "create_restyle_ticket": False},
    )
    assert r1.status_code == 200
    assert r1.json()["design"]["mode"] == "pragmatic"
    assert r1.json()["design"]["default_theme"] == "light"
    assert r1.json()["design"]["has_brand_file"] is True
    assert (proj / ".design" / "BRAND.md").is_file()

    # 2. Save Custom + queue restyle ticket (mocked tickets service success)
    created_calls: list[dict[str, Any]] = []

    def fake_create_ticket(_settings: Any, **kwargs: Any) -> TicketSummary:
        created_calls.append(kwargs)
        return TicketSummary(
            id=88,
            ticket_key="TKT-0088",
            project=kwargs["project"],
            type=kwargs["ticket_type"],
            title=kwargs["title"],
            description=kwargs["description"],
            status="open",
            created_at="2026-12-12T23:00:00+01:00",
            updated_at="2026-12-12T23:00:00+01:00",
        )

    monkeypatch.setattr(ds_mod, "create_ticket", fake_create_ticket)

    custom_md = (
        "---\nmode: custom\ndefault_theme: dark\n---\n\n# Portal Brand\n\nBold industrial.\n"
    )
    r2 = client.put(
        "/api/projects/portal/design/brand",
        json={
            "mode": "custom",
            "default_theme": "dark",
            "brand_markdown": custom_md,
            "create_restyle_ticket": True,
        },
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["design"]["mode"] == "custom"
    assert b2["design"]["default_theme"] == "dark"
    assert b2["created_ticket"]["ticket_key"] == "TKT-0088"
    assert b2["ticket_error"] is None
    assert created_calls[0]["title"] == "Restyle portal using .design/BRAND.md"

    # 3. Reset to Pragmatic · Dark removes BRAND.md while preserving .design/refs/
    r3 = client.put(
        "/api/projects/portal/design/brand",
        json={"mode": "pragmatic", "default_theme": "dark", "create_restyle_ticket": False},
    )
    assert r3.status_code == 200
    assert r3.json()["design"]["mode"] == "pragmatic"
    assert r3.json()["design"]["default_theme"] == "dark"
    assert r3.json()["design"]["has_brand_file"] is False
    assert not (proj / ".design" / "BRAND.md").exists()
    assert (proj / ".design" / "refs" / "keep-me.png").is_file()

    # 4. Non-fatal tickets API failure preserves saved BRAND.md
    def failing_create_ticket(_settings: Any, **_kwargs: Any) -> TicketSummary:
        raise TicketsServiceError(503, "Tickets service unreachable")

    monkeypatch.setattr(ds_mod, "create_ticket", failing_create_ticket)
    r4 = client.put(
        "/api/projects/portal/design/brand",
        json={
            "mode": "custom",
            "default_theme": "light",
            "brand_markdown": "---\nmode: custom\ndefault_theme: light\n---\n\n# Still Saved\n",
            "create_restyle_ticket": True,
        },
    )
    assert r4.status_code == 200
    assert r4.json()["created_ticket"] is None
    assert "unreachable" in r4.json()["ticket_error"].lower()
    assert "# Still Saved" in (proj / ".design" / "BRAND.md").read_text(encoding="utf-8")

    # 5. Empty custom markdown rejected (400), symlinked BRAND.md rejected (400)
    assert (
        client.put(
            "/api/projects/portal/design/brand",
            json={"mode": "custom", "default_theme": "dark", "brand_markdown": "   "},
        ).status_code
        == 400
    )

    sym_proj = ws / "sym-brand"
    (sym_proj / ".design").mkdir(parents=True)
    target = tmp_path / "outside.md"
    target.write_text("# Outside\n", encoding="utf-8")
    (sym_proj / ".design" / "BRAND.md").symlink_to(target)
    assert (
        client.put(
            "/api/projects/sym-brand/design/brand",
            json={"mode": "pragmatic", "default_theme": "dark"},
        ).status_code
        == 400
    )


# ---------------------------------------------------------------------------
# AC-5 & AC-6: HTML, CSS Viewport Bounds, Concentric Radii, WCAG AA & JS DOM
# ---------------------------------------------------------------------------


def test_ac5_ac6_html_css_viewport_bounds_radii_and_wcag_contrast(tmp_path: Path) -> None:
    """AC-5 & AC-6: Zero native title attrs, auto-cache-busting, viewport shell, radii, WCAG AA."""
    client = _make_client(tmp_path)
    idx = client.get("/")
    assert idx.status_code == 200
    assert idx.headers.get("cache-control") == "no-cache"

    parser = _DesignHtmlParser()
    parser.feed(idx.text)
    assert parser.title_attrs == []
    assert any(re.fullmatch(r"/static/styles\.css\?v=[0-9a-f]{8}", u) for u in parser.stylesheets)
    assert any(re.fullmatch(r"/static/app\.js\?v=[0-9a-f]{8}", u) for u in parser.scripts)

    required_ids = {
        "project-modal-design-strip",
        "project-modal-design-chip",
        "project-modal-open-design-studio",
        "design-studio-backdrop",
        "design-studio-modal",
        "ds-mode-pragmatic-dark",
        "ds-mode-pragmatic-light",
        "ds-mode-custom",
        "ds-step-bar",
        "ds-stage-pragmatic",
        "ds-stage-step-1",
        "ds-stage-step-2",
        "ds-stage-step-3",
        "ds-stage-step-4",
        "ds-chat-log",
        "ds-brief-preview",
        "ds-brand-preview-box",
        "ds-brand-edit-textarea",
        "ds-footer-primary-btn",
    }
    assert required_ids <= parser.ids

    css = client.get("/static/styles.css").text
    assert "width: min(920px, calc(100vw - 32px));" in css
    assert "height: min(680px, calc(100dvh - 32px));" in css
    assert "max-height: 340px;" in css
    assert "border-radius: 12px;" in css
    assert "border-radius: 10px;" in css
    assert "border-radius: 7px;" in css

    # Verify Step 2 placeholder stays offline-safe and mobile touch/grid rules are enforced
    assert 'placeholder="Paste inspiration site URL (e.g. linear.app)"' in idx.text
    mobile_css = css.split("@media (max-width: 768px)", 1)[-1]
    assert ".ds-segment-track.ds-segment-compact" in mobile_css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in mobile_css
    assert ".ds-segment-compact .ds-segment-btn" in mobile_css
    assert ".ds-starter-chip" in mobile_css
    assert ".workspace-design-btn" in mobile_css
    assert ".ds-subview-select" in mobile_css
    assert ".ds-subview-open-btn" in mobile_css
    assert "min-height: 36px;" in mobile_css

    # Verify WCAG AA >= 4.5:1 on both Dark & Light dashboard token pairs used by Design Studio
    assert _contrast_ratio("#eef3f9", "#121a24") >= 4.5  # Dark primary text on panel
    assert _contrast_ratio("#aec0d6", "#182231") >= 4.5  # Dark secondary text on card
    assert _contrast_ratio("#7dd3fc", "#122943") >= 4.5  # Dark active segment chip
    assert _contrast_ratio("#ffffff", "#1763b0") >= 4.5  # Dark primary CTA
    assert _contrast_ratio("#0f172a", "#ffffff") >= 4.5  # Light primary text on panel
    assert _contrast_ratio("#3f4f66", "#f0f4f9") >= 4.5  # Light secondary text on card
    assert _contrast_ratio("#0f5298", "#e6f2fc") >= 4.5  # Light active segment chip
    assert _contrast_ratio("#ffffff", "#1d5fa7") >= 4.5  # Light primary CTA


def test_ac5_ac6_ac7_wizard_js_runtime_entry_points_poll_safety_and_navigation(
    tmp_path: Path,
) -> None:
    """AC-5/AC-6/AC-7: Entry points, 1-step-at-a-time wizard, chat, save, poll safety, Esc/Back."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text
    assert "innerHTML" not in js

    script = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

let innerHtmlAssignments = 0;
class ClassList {
  constructor(node) { this._node = node; this._set = new Set(); }
  _syncFrom(val) {
    this._set = new Set(String(val || "").split(/\s+/).filter(Boolean));
  }
  add(...names) {
    names.forEach(n => n && this._set.add(n));
    this._node._className = [...this._set].join(" ");
  }
  remove(...names) {
    names.forEach(n => this._set.delete(n));
    this._node._className = [...this._set].join(" ");
  }
  toggle(name, force) {
    const on = force === undefined ? !this._set.has(name) : Boolean(force);
    if (on) this._set.add(name); else this._set.delete(name);
    this._node._className = [...this._set].join(" ");
    return on;
  }
  contains(name) { return this._set.has(name); }
}

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = new ClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {};
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollHeight = 120;
    this.focused = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); this.classList._syncFrom(this._className); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  get options() { return this.children.filter(c => c.tagName === "OPTION"); }
  get innerHTML() { return ""; }
  set innerHTML(_v) { innerHtmlAssignments += 1; }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const c of [...child.children]) this.appendChild(c);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) this.children.splice(idx, 1);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
    if (k.startsWith("data-")) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const event = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(event);
  }
  click() { this.dispatch("click"); }
  focus() { this.focused = true; documentMock.activeElement = this; }
  querySelectorAll(sel) {
    const out = [];
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const walk = (node) => {
      for (const c of node.children || []) {
        if (cls && c.classList && c.classList.contains(cls)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const neededIds = [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "panel-tab-ui-designer", "project-overview-backdrop", "project-overview-modal",
  "project-modal-title", "project-modal-service-badge", "project-modal-open-app",
  "project-modal-close", "project-modal-error", "project-modal-body",
  "project-modal-description", "project-modal-git-body", "project-modal-tickets-body",
  "project-modal-view-boss", "project-modal-crew-strip", "project-modal-design-strip",
  "project-modal-design-chip", "project-modal-open-design-studio", "project-modal-downloads-body",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-pragmatic-preview-label", "ds-pragmatic-mini-ui",
  "ds-pragmatic-swatches", "ds-pragmatic-heading", "ds-pragmatic-desc", "ds-pragmatic-file-fact",
  "ds-pragmatic-restyle-switch", "ds-stage-step-1", "ds-mood-grid", "ds-vibe-input",
  "ds-custom-theme-light", "ds-custom-theme-dark", "ds-stage-step-2", "ds-url-form",
  "ds-url-input", "ds-url-list", "ds-ref-dropzone", "ds-ref-file-input", "ds-ref-grid",
  "ds-stage-step-3", "ds-step3-grid", "ds-step3-tab-chat", "ds-step3-tab-brief",
  "ds-chat-log", "ds-chat-form", "ds-chat-input", "ds-chat-send-btn",
  "ds-brief-theme-chip", "ds-brief-swatches", "ds-brief-typography", "ds-brief-mood",
  "ds-brief-rules", "ds-stage-step-4", "ds-step4-summary-meta", "ds-brand-mode-preview",
  "ds-brand-mode-edit", "ds-brand-preview-box", "ds-brand-edit-textarea",
  "ds-custom-restyle-switch", "ds-custom-restyle-sub", "ds-footer-back-btn",
  "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn", "nostromo-tooltip",
];
for (const id of neededIds) new Elem("div", id);

byId.get("ds-mode-pragmatic-dark").setAttribute("data-ds-mode", "pragmatic-dark");
byId.get("ds-mode-pragmatic-light").setAttribute("data-ds-mode", "pragmatic-light");
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
for (let s = 1; s <= 4; s += 1) {
  const b = new Elem("button");
  b.className = "ds-step-btn";
  b.setAttribute("data-ds-step", String(s));
  byId.get("ds-step-bar").appendChild(b);
}
const starter = new Elem("button");
starter.className = "ds-starter-chip";
starter.setAttribute("data-ds-prompt", "Draft brief from mood & refs");
byId.get("ds-stage-step-3").appendChild(starter);
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

const bodyEl = new Elem("body");
const docListeners = new Map();
const winListeners = new Map();
const historyStack = [{}];
const documentMock = {
  body: bodyEl,
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => {
    if (!byId.has(id)) new Elem("div", id);
    return byId.get(id);
  },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => {
    const f = new Elem("fragment");
    f.nodeType = 11;
    return f;
  },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
};

const windowMock = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { hash: "" },
  history: {
    get state() { return historyStack[historyStack.length - 1]; },
    pushState(st) { historyStack.push(st); },
    replaceState(st) { historyStack[historyStack.length - 1] = st; },
    back() {
      if (historyStack.length > 1) historyStack.pop();
      for (const fn of winListeners.get("popstate") || []) fn({ state: windowMock.history.state });
    },
  },
  addEventListener(type, fn) {
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  },
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1,
  clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; },
  clearTimeout: () => {},
  scrollTo: () => {},
};

const fetchCalls = [];
const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  const method = (opts.method || "GET").toUpperCase();
  fetchCalls.push({ url: u, method, body: opts.body || null });
  if (u === "/api/projects/alpha/design" && method === "GET") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        project: "alpha",
        mode: "pragmatic",
        default_theme: "dark",
        user_theme_switch: true,
        has_brand_file: false,
        brand_markdown: "",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/chat" && method === "POST") {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        reply: "Drafted a bold editorial direction with warm paper cards.",
        used_fallback: false,
        proposal: {
          palette_hexes: ["#FAFAF8", "#FFFFFF", "#171717", "#B84A27"],
          typography: "Newsreader / Inter",
          mood_summary: "Crisp light editorial system.",
          style_rules: ["Use 1px hairline borders", "Single vermilion CTA"],
          default_theme: "light",
          brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Alpha Editorial\n",
        },
      }),
    };
  }
  if (u === "/api/projects/alpha/design/brand" && method === "PUT") {
    const parsed = JSON.parse(opts.body);
    return {
      ok: true,
      status: 200,
      json: async () => ({
        design: {
          project: "alpha",
          mode: parsed.mode,
          default_theme: parsed.default_theme,
          user_theme_switch: true,
          has_brand_file: parsed.mode === "custom" || parsed.default_theme === "light",
          brand_markdown: parsed.brand_markdown,
          refs: [],
        },
        created_ticket: parsed.create_restyle_ticket
          ? {
              id: 91,
              ticket_key: "TKT-0091",
              project: "alpha",
              type: "task",
              title: "Restyle alpha using .design/BRAND.md",
              status: "open",
              created_at: "2026-12-12T23:00:00+01:00",
              updated_at: "2026-12-12T23:00:00+01:00",
            }
          : null,
        ticket_error: null,
      }),
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, els, renderWorkspaces, renderAgentView,
    openDesignStudioModal, closeDesignStudioModal, handleGlobalKeydown,
  };
})();`
);

const ctx = {
  window: windowMock,
  document: documentMock,
  fetch: fetchMock,
  URL,
  URLSearchParams,
  console,
  setTimeout: windowMock.setTimeout,
  clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval,
  clearInterval: windowMock.clearInterval,
};
vm.runInNewContext(instrumented, ctx);
const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Render workspace card and verify quiet design strip + stopPropagation isolation
  hq.renderWorkspaces({
    status: "ok",
    total_projects: 1,
    dirty_projects: 0,
    projects: [{
      name: "alpha",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      agent_board_files: [],
      design_mode: "pragmatic",
      design_default_theme: "dark",
    }],
  });
  const studioBtn = byId.get("workspaces-body").querySelector(".workspace-design-btn");
  if (!studioBtn) throw new Error("Missing workspace card Design Studio button");

  // 2. Render UI-Designer tab and verify subview launcher inside .agent-subview-bar
  hq.renderAgentView({
    role: "ui-designer",
    label: "UI-Designer",
    description: "Design",
    artifact_filename: "DESIGN.md",
    artifacts: [],
    runs: [],
    active_processes: [],
    active_containers: [],
    total_runs: 0,
  });
  const launcher = byId.get("panel-tab-ui-designer").querySelector(".ds-subview-launcher");
  if (!launcher) throw new Error("Missing UI-Designer subview launcher");

  // 3. Open Design Studio modal from workspace button
  studioBtn.click();
  await flush();
  if (!hq.state.designStudio.open || hq.state.projectModalOpen) {
    throw new Error("Design Studio should open without opening Project Overview modal");
  }

  // 4. Switch to Custom Design Studio -> Step 1 visible alone (6 mood cards)
  byId.get("ds-mode-custom").click();
  const moodCards = byId.get("ds-mood-grid").querySelectorAll(".ds-mood-card");
  if (moodCards.length !== 6) throw new Error(`Expected 6 mood cards, got ${moodCards.length}`);
  if (byId.get("ds-stage-step-1").classList.contains("hidden")) throw new Error("Step 1 hidden");
  if (!byId.get("ds-stage-step-2").classList.contains("hidden")) throw new Error("Step 2 visible");
  moodCards[0].click(); // Crisp Light Editorial
  byId.get("ds-vibe-input").value = "Warm paper editorial";
  byId.get("ds-vibe-input").dispatch("input");

  // 5. Step 2: add valid URL, reject invalid URL
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 2
  if (hq.state.designStudio.step !== 2) throw new Error("Expected Step 2");
  byId.get("ds-url-input").value = "javascript:alert(1)";
  byId.get("ds-url-form").dispatch("submit");
  if (hq.state.designStudio.exampleUrls.length !== 0) throw new Error("Invalid URL accepted");
  byId.get("ds-url-input").value = "https://stripe.com";
  byId.get("ds-url-form").dispatch("submit");
  if (hq.state.designStudio.exampleUrls[0] !== "https://stripe.com") {
    throw new Error("Valid URL missing");
  }

  // 6. Step 3: starter prompt triggers chat & updates Live Brand Brief preview
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 3
  if (hq.state.designStudio.step !== 3) throw new Error("Expected Step 3");
  starter.click();
  await flush();
  if (hq.state.designStudio.messages.length !== 2) throw new Error("Expected 2 chat messages");
  if (byId.get("ds-brief-typography").textContent !== "Newsreader / Inter") {
    throw new Error("Brief preview typography not updated");
  }

  // 7. Poll safety: background renderWorkspaces MUST NOT close or clobber open wizard state!
  hq.renderWorkspaces({
    status: "ok",
    total_projects: 1,
    dirty_projects: 0,
    projects: [{
      name: "alpha",
      is_git_repo: true,
      branch: "main",
      dirty: false,
      dirty_files_count: 0,
      agent_board_files: [],
      design_mode: "pragmatic",
      design_default_theme: "dark",
    }],
  });
  if (
    !hq.state.designStudio.open ||
    hq.state.designStudio.step !== 3 ||
    hq.state.designStudio.vibeNote !== "Warm paper editorial" ||
    hq.state.designStudio.messages.length !== 2
  ) {
    throw new Error("Background poll clobbered open Design Studio state!");
  }

  // 8. Step 4: Preview | Edit toggle, queue restyle ticket, Save Brand Brief
  byId.get("ds-footer-primary-btn").click(); // Next -> Step 4
  if (hq.state.designStudio.step !== 4) throw new Error("Expected Step 4");
  byId.get("ds-brand-mode-edit").click();
  if (byId.get("ds-brand-edit-textarea").classList.contains("hidden")) {
    throw new Error("Edit textarea should be visible");
  }
  byId.get("ds-custom-restyle-switch").checked = true;
  byId.get("ds-custom-restyle-switch").dispatch("change");
  byId.get("ds-footer-primary-btn").click(); // Save Brand Brief
  await flush();
  if (!byId.get("ds-alert-text").textContent.includes("TKT-0091")) {
    throw new Error(`Expected TKT-0091, got: ${byId.get("ds-alert-text").textContent}`);
  }
  // Workspace project badge updated immediately to Custom · Light
  const updatedChip = byId.get("workspaces-body").querySelector(".ds-mode-chip");
  if (!updatedChip || updatedChip.textContent !== "Custom · Light") {
    throw new Error(`Workspace badge did not update: ${updatedChip && updatedChip.textContent}`);
  }

  // 9. Esc closes modal and restores focus; Back-swipe (popstate) also closes cleanly
  hq.handleGlobalKeydown({ key: "Escape", preventDefault() {} });
  if (hq.state.designStudio.open) throw new Error("Esc did not close Design Studio");

  hq.openDesignStudioModal("alpha", studioBtn);
  await flush();
  windowMock.history.back();
  if (hq.state.designStudio.open) {
    throw new Error("popstate Back swipe did not close Design Studio");
  }

  process.stdout.write(
    JSON.stringify({ ok: true, innerHtmlAssignments, fetchCount: fetchCalls.length })
  );
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, (
        f"Node runtime failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    result = json.loads(proc.stdout)
    assert result["ok"] is True
    assert result["innerHtmlAssignments"] == 0
    assert result["fetchCount"] >= 3


def test_cycle2_url_normalization_frontmatter_preview_and_stale_save_isolation(
    tmp_path: Path,
) -> None:
    """Verify bare-domain URL normalization, Step 4 frontmatter preview, and stale save guard."""
    node_bin = _find_node_binary()
    client = _make_client(tmp_path)
    js = client.get("/static/app.js").text

    script = r"""
const fs = require("fs");
const vm = require("vm");
const js = fs.readFileSync(0, "utf8");

class ClassList {
  constructor(node) { this._node = node; this._set = new Set(); }
  _syncFrom(val) { this._set = new Set(String(val || "").split(/\s+/).filter(Boolean)); }
  add(...names) {
    names.forEach(n => n && this._set.add(n));
    this._node._className = [...this._set].join(" ");
  }
  remove(...names) {
    names.forEach(n => n && this._set.delete(n));
    this._node._className = [...this._set].join(" ");
  }
  toggle(name, force) {
    const on = force === undefined ? !this._set.has(name) : Boolean(force);
    if (on) this._set.add(name); else this._set.delete(name);
    this._node._className = [...this._set].join(" ");
    return on;
  }
  contains(name) { return this._set.has(name); }
}

const byId = new Map();
class Elem {
  constructor(tag, id = "") {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this._id = id;
    this._className = "";
    this.classList = new ClassList(this);
    this.children = [];
    this.childNodes = this.children;
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.style = {};
    this.dataset = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.isConnected = true;
    this._text = "";
    if (id) byId.set(id, this);
  }
  get id() { return this._id; }
  set id(v) { this._id = String(v || ""); if (this._id) byId.set(this._id, this); }
  get className() { return this._className; }
  set className(v) {
    this._className = String(v || "");
    this.classList._syncFrom(this._className);
  }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent || "").join("");
  }
  set textContent(v) { this._text = String(v ?? ""); this.children.length = 0; }
  appendChild(child) {
    if (!child) return child;
    if (child.nodeType === 11) {
      for (const c of [...child.children]) this.appendChild(c);
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children.length = 0;
    this._text = "";
    for (const n of nodes) this.appendChild(n);
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "id") this.id = String(v);
    if (k === "class") this.className = String(v);
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    const e = { target: this, preventDefault() {}, stopPropagation() {}, ...evt };
    for (const fn of this.listeners.get(type) || []) fn(e);
  }
  click() { this.dispatch("click"); }
  focus() { documentMock.activeElement = this; }
  querySelectorAll(sel) {
    const out = [];
    const cls = sel.startsWith(".") ? sel.slice(1) : null;
    const walk = (node) => {
      for (const c of node.children || []) {
        if (cls && c.classList && c.classList.contains(cls)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

for (const id of [
  "workspaces-body", "workspaces-status-badge", "workspaces-summary", "workspaces-notice",
  "design-studio-backdrop", "design-studio-modal", "ds-project-name-chip", "ds-unsaved-badge",
  "ds-modal-close", "ds-mode-pragmatic-dark", "ds-mode-pragmatic-light", "ds-mode-custom",
  "ds-step-bar", "ds-alert-banner", "ds-alert-text", "ds-alert-dismiss",
  "ds-stage-pragmatic", "ds-stage-step-1", "ds-stage-step-2", "ds-stage-step-3", "ds-stage-step-4",
  "ds-custom-theme-light", "ds-custom-theme-dark",
  "ds-url-form", "ds-url-input", "ds-url-list", "ds-ref-grid",
  "ds-brand-preview-box", "ds-brand-edit-textarea", "ds-brand-mode-preview", "ds-brand-mode-edit",
  "ds-step4-summary-meta", "ds-custom-restyle-sub", "ds-custom-restyle-switch",
  "ds-footer-back-btn", "ds-footer-hint", "ds-footer-cancel-btn", "ds-footer-primary-btn",
  "nostromo-tooltip",
]) new Elem("div", id);
byId.get("ds-mode-custom").setAttribute("data-ds-mode", "custom");
byId.get("design-studio-backdrop").className = "ds-backdrop hidden";

let resolveAlphaSave = null;
const fetchMock = async (url, opts = {}) => {
  const u = String(url);
  if (u === "/api/projects/alpha/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "alpha", mode: "custom", default_theme: "dark",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: dark\n---\n\n# Alpha Brand\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/beta/design") {
    return {
      ok: true, status: 200,
      json: async () => ({
        project: "beta", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Beta Brand\n",
        refs: [],
      }),
    };
  }
  if (u === "/api/projects/alpha/design/brand" && opts.method === "PUT") {
    return await new Promise((resolve) => { resolveAlphaSave = resolve; });
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

const documentMock = {
  body: new Elem("body"),
  documentElement: new Elem("html"),
  activeElement: null,
  getElementById: (id) => { if (!byId.has(id)) new Elem("div", id); return byId.get(id); },
  querySelectorAll: () => [],
  querySelector: () => null,
  createElement: (tag) => new Elem(tag),
  createTextNode: (txt) => ({ nodeType: 3, textContent: String(txt ?? "") }),
  createDocumentFragment: () => { const f = new Elem("fragment"); f.nodeType = 11; return f; },
  addEventListener() {},
};
const windowMock = {
  innerWidth: 1440, innerHeight: 900, location: { hash: "" },
  history: { state: {}, pushState() {}, replaceState() {}, back() {} },
  addEventListener() {},
  matchMedia: () => ({ matches: false }),
  setInterval: () => 1, clearInterval: () => {},
  setTimeout: (fn) => { fn(); return 1; }, clearTimeout: () => {},
  scrollTo: () => {},
};

const instrumented = js.replace(
  /void refreshDashboard\(\);\s*\}\)\(\);/,
  `window.__hq = {
    state, renderWorkspaces, openDesignStudioModal, closeDesignStudioModal,
    saveDesignStudioBrand, normalizeDesignExampleUrl, renderDesignStudioStep4,
  }; })();`
);
vm.runInNewContext(instrumented, {
  window: windowMock, document: documentMock, fetch: fetchMock,
  URL, URLSearchParams, console,
  setTimeout: windowMock.setTimeout, clearTimeout: windowMock.clearTimeout,
  setInterval: windowMock.setInterval, clearInterval: windowMock.clearInterval,
});

const hq = windowMock.__hq;
const flush = () => new Promise((resolve) => setImmediate(resolve));

(async () => {
  // 1. Bare domain URL normalization (including host:port) + strict rejection
  if (hq.normalizeDesignExampleUrl("linear.app") !== "https://linear.app") {
    throw new Error("Expected linear.app -> https://linear.app");
  }
  if (hq.normalizeDesignExampleUrl("stripe.com/pricing") !== "https://stripe.com/pricing") {
    throw new Error("Expected stripe.com/pricing -> https://stripe.com/pricing");
  }
  if (hq.normalizeDesignExampleUrl("linear.app:8080") !== "https://linear.app:8080") {
    throw new Error("Expected linear.app:8080 -> https://linear.app:8080");
  }
  if (
    hq.normalizeDesignExampleUrl("sub.domain.io:8443/pricing") !==
    "https://sub.domain.io:8443/pricing"
  ) {
    throw new Error("Expected sub.domain.io:8443/pricing -> https://sub.domain.io:8443/pricing");
  }
  for (const bad of [
    "javascript:alert(1)",
    "http://:8080/x",
    "not-a-host",
    "https://u:p@a.com",
    "linear.app:99999",
    "tel:123.456",
    "a.b:123abc",
  ]) {
    if (hq.normalizeDesignExampleUrl(bad) !== null) {
      throw new Error(`Expected null for invalid URL: ${bad}`);
    }
  }

  hq.renderWorkspaces({
    status: "ok", total_projects: 2, dirty_projects: 0,
    projects: [
      {
        name: "alpha", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "custom", design_default_theme: "dark",
      },
      {
        name: "beta", is_git_repo: true, branch: "main", dirty: false,
        dirty_files_count: 0, agent_board_files: [],
        design_mode: "custom", design_default_theme: "light",
      },
    ],
  });

  // 2. Frontmatter preview renders clean chip strip & Step 1 light toggle syncs frontmatter
  hq.openDesignStudioModal("alpha");
  await flush();
  byId.get("ds-custom-theme-light").click();
  if (!hq.state.designStudio.brandMarkdown.includes("default_theme: light")) {
    throw new Error("Expected Step 1 light toggle to sync BRAND.md frontmatter default_theme");
  }
  hq.state.designStudio.step = 4;
  hq.renderDesignStudioStep4();
  const previewBox = byId.get("ds-brand-preview-box");
  const fmStrip = previewBox.querySelector(".ds-frontmatter-strip");
  if (!fmStrip || !fmStrip.textContent.includes("default_theme: light")) {
    throw new Error("Expected clean .ds-frontmatter-strip in Step 4 Rendered Preview");
  }

  // 3. Stale save on alpha updates alpha's dashboard badge but does NOT clobber beta's open modal
  const pendingSave = hq.saveDesignStudioBrand();
  await flush();
  if (!resolveAlphaSave) throw new Error("Alpha save did not start");

  hq.closeDesignStudioModal({ restoreFocus: false });
  hq.openDesignStudioModal("beta");
  await flush();

  resolveAlphaSave({
    ok: true, status: 200,
    json: async () => ({
      design: {
        project: "alpha", mode: "custom", default_theme: "light",
        user_theme_switch: true, has_brand_file: true,
        brand_markdown: "---\nmode: custom\ndefault_theme: light\n---\n\n# Alpha Saved\n",
        refs: [],
      },
      created_ticket: null, ticket_error: null,
    }),
  });
  await pendingSave;
  await flush();

  if (hq.state.designStudio.project !== "beta") {
    throw new Error("Active wizard project should remain beta");
  }
  if (hq.state.designStudio.brandMarkdown.includes("Alpha Saved")) {
    throw new Error("Stale alpha save overwrote beta's brandMarkdown");
  }
  if (hq.state.designStudio.alertText.includes("alpha")) {
    throw new Error("Stale alpha save injected alert banner into beta's modal");
  }
  const alphaRec = hq.state.latestWorkspaces.projects.find((p) => p.name === "alpha");
  if (!alphaRec || alphaRec.design_default_theme !== "light") {
    throw new Error("Completed background save for alpha should still update dashboard badge");
  }

  process.stdout.write(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script],
        input=js,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert json.loads(proc.stdout)["ok"] is True


def test_cycle3_chat_url_validation_rejects_malformed_ipv6_and_invalid_ports(
    tmp_path: Path,
) -> None:
    """Chat example URL validation must return 400 on malformed IPv6/ports and accept valid ones."""
    ws = tmp_path / "workspace"
    (ws / "studio").mkdir(parents=True)

    def _runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        return json.dumps({"reply": "ok", "proposal": {"default_theme": "dark"}})

    client = _make_client(tmp_path, workspace_dir=ws, design_chat_runner=_runner)

    for bad_url in (
        "http://[::1",
        "http://]invalid",
        "http://example.com:99999",
        "http://example.com:abc",
        "http://example.com:-1",
        "http://example.com:80:90",
    ):
        resp = client.post(
            "/api/projects/studio/design/chat",
            json={
                "example_urls": [bad_url],
                "messages": [{"role": "user", "content": "Draft"}],
            },
        )
        assert resp.status_code == 400, f"Expected 400 for {bad_url!r}, got {resp.status_code}"

    ok_resp = client.post(
        "/api/projects/studio/design/chat",
        json={
            "example_urls": ["https://linear.app:8443/pricing", "http://[::1]:8080"],
            "messages": [{"role": "user", "content": "Draft"}],
        },
    )
    assert ok_resp.status_code == 200
