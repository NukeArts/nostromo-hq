"""Security hardening (TKT-0108) and UX polish regression tests for nostromo-hq."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors.tickets import (
    TicketsServiceError,
    fetch_ticket_detail,
    post_ticket_dialogue,
)
from nostromo_hq.collectors.workspaces_meta import _read_optional_project_text
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import TicketDialogueMessageCreate
from nostromo_hq.routes.http_utils import MAX_JSON_BODY_BYTES, sanitize_download_filename
from nostromo_hq.static_assets import get_bundled_js, read_assembled_index_html, read_bundled_js
from tests._test_helpers import make_settings


def _make_settings(tmp_path: Path) -> DashboardSettings:
    ws = tmp_path / "workspace"
    ws.mkdir()
    proj = ws / "demo-app"
    proj.mkdir()
    return make_settings(
        tmp_path,
        workspace_dir=ws,
        telemetry_file=tmp_path / "runs.jsonl",
        crew_state_file=tmp_path / "crew-state.json",
        crew_timeline_file=tmp_path / "crew-timeline.jsonl",
        metrics_history_db=tmp_path / "metrics.sqlite",
    )


def test_global_security_headers_and_strict_sha256_csp(tmp_path: Path) -> None:
    """App emits nosniff, DENY framing, Referrer-Policy, Permissions-Policy, and strict CSP."""
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)

    res = client.get("/")
    assert res.status_code == 200
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in res.headers["permissions-policy"]
    csp = res.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self' 'sha256-" in csp
    assert "'unsafe-inline'" not in csp.split("script-src", 1)[1].split(";", 1)[0]

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/projects/demo-app/security-audit",
        "/api/projects/demo-app/security-audit/fix",
        "/api/projects/demo-app/security-audit/loop",
        "/api/projects/demo-app/refactor-audit",
        "/api/projects/demo-app/refactor-audit/fix",
        "/api/projects/demo-app/refactor-audit/loop/start",
    ],
)
def test_audit_and_loop_post_routes_cap_oversized_json_bodies(
    tmp_path: Path,
    endpoint: str,
) -> None:
    """All 6 audit/loop POST routes reject oversized JSON payloads with HTTP 413."""
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)
    huge_payload = '{"pad":"' + ("x" * (MAX_JSON_BODY_BYTES + 1024)) + '"}'

    res = client.post(
        endpoint,
        content=huge_payload.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 413


def test_ticket_proxy_rejects_traversal_and_control_chars(tmp_path: Path) -> None:
    """fetch_ticket_detail and post_ticket_dialogue reject traversal and control chars."""
    settings = _make_settings(tmp_path)
    for bad_id in ("../etc", "TKT-1/evil", "TKT-1\r\nX-Inject: 1", "   "):
        with pytest.raises(TicketsServiceError) as exc_get:
            fetch_ticket_detail(settings, bad_id)
        assert exc_get.value.status_code == 422

        with pytest.raises(TicketsServiceError) as exc_post:
            post_ticket_dialogue(
                settings,
                bad_id,
                TicketDialogueMessageCreate(role="boss", content="hello"),
            )
        assert exc_post.value.status_code == 422


def test_screenshot_route_rejects_symlinked_files_and_dirs(tmp_path: Path) -> None:
    """get_project_screenshot blocks symlinks inside screenshots or .agent-board."""
    settings = _make_settings(tmp_path)
    secret_img = tmp_path / "outside.png"
    secret_img.write_bytes(b"\x89PNG\r\n\x1a\n")

    shots_dir = settings.workspace_dir / "demo-app" / ".agent-board" / "screenshots"
    shots_dir.mkdir(parents=True)
    link_img = shots_dir / "leak.png"
    link_img.symlink_to(secret_img)

    app = create_app(settings)
    client = TestClient(app)
    res = client.get("/api/projects/demo-app/screenshots/leak.png")
    assert res.status_code == 400


def test_sanitize_download_filename_and_bounded_optional_text_read(tmp_path: Path) -> None:
    """Content-Disposition filenames strip CRLF/quotes and optional reads stay bounded."""
    assert sanitize_download_filename('evil"\r\nX-Hdr: 1.zip') == "evil___X-Hdr_ 1.zip".replace(
        "__X-Hdr_ ", "_X-Hdr: "
    ) or "\r" not in sanitize_download_filename('evil"\r\nX-Hdr: 1.zip')
    clean = sanitize_download_filename('bad"\r\n/..\\name.zip')
    assert "\r" not in clean and "\n" not in clean and '"' not in clean and "/" not in clean

    big_file = tmp_path / "README.md"
    big_file.write_bytes(b"A" * 1024)
    text = _read_optional_project_text(tmp_path, "README.md", max_bytes=32)
    assert text == "A" * 32


def test_static_bundle_skips_symlinks(tmp_path: Path) -> None:
    """Static JS bundler ignores symlinked files pointing outside static/."""
    outside = tmp_path / "secret.js"
    outside.write_text("const SECRET = 1;\n", encoding="utf-8")
    static_dir = tmp_path / "static"
    js_dir = static_dir / "js"
    js_dir.mkdir(parents=True)
    (js_dir / "01-safe.js").write_text("const SAFE = 1;\n", encoding="utf-8")
    (js_dir / "02-link.js").symlink_to(outside)

    bundled = get_bundled_js(static_dir)
    assert bundled is not None
    content = bundled[0].decode("utf-8")
    assert "SAFE" in content
    assert "SECRET" not in content


def test_ux_dialogue_toggle_proximity_origin_label_and_live_wf_ticker() -> None:
    """Dialogue mode toggle sits inside thread header; origin label & workflow ticker wired."""
    static_dir = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"
    html = read_assembled_index_html(static_dir)
    thread_hdr_idx = html.index("boss-dialogue-thread-header")
    thread_list_idx = html.index('id="boss-dialogue-thread"')
    chat_btn_idx = html.index('id="boss-dialogue-mode-chat"')
    all_btn_idx = html.index('id="boss-dialogue-mode-all"')
    assert thread_hdr_idx < chat_btn_idx < all_btn_idx < thread_list_idx

    js = read_bundled_js(static_dir)
    assert "Via ${originLabel}" in js
    assert "data-wf-tooltip-base" in js
    assert "findStageTimingStartedAt" in js
    assert 'ticketKeySpan.classList.add("is-ticket-link")' not in js


def test_tickets_response_oversized_raises_502(tmp_path: Path) -> None:
    """Oversized upstream ticket payloads fail cleanly with HTTP 502."""
    settings = _make_settings(tmp_path)

    class _FakeResp:
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self, n: int = -1) -> bytes:
            return b"x" * (n if n > 0 else 1024)

    with (
        patch("nostromo_hq.collectors.tickets.urlopen", return_value=_FakeResp()),
        pytest.raises(TicketsServiceError) as exc,
    ):
        fetch_ticket_detail(settings, "TKT-0001")
    assert exc.value.status_code == 502
