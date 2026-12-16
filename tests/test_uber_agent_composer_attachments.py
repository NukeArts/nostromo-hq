"""Regression coverage for the Uber Chat composer after removing screen capture."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import (
    JS_BUNDLE_ORDER,
    read_assembled_index_html,
    read_bundled_css,
    read_bundled_js,
)
from tests._qa_workloads_viewport_harness import _launch_chromium
from tests.test_mobile_uber_chat_controls_tkt0303 import _MINIMAL_PNG, _free_port, _wait_for_port

_STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def test_assembled_composer_keeps_attach_without_screen_capture() -> None:
    html = read_assembled_index_html(_STATIC_DIR)
    assert 'id="uber-agent-attach-btn"' in html
    assert "uber-agent-screen-capture.js" not in JS_BUNDLE_ORDER
    assert not (_STATIC_DIR / "js" / "uber-agent-screen-capture.js").exists()

    for asset in (html, read_bundled_js(_STATIC_DIR), read_bundled_css(_STATIC_DIR)):
        for marker in (
            "uber-agent-capture-btn",
            "Capture current screen",
            "uberAgentCaptureBtn",
            "handleUberScreenCapture",
            "captureCurrentViewportPngFile",
            "UBER_CAPTURE_",
            "uber-capture-",
            "uberCaptureSpin",
            "uberAgent.capturing",
            "is-capturing",
        ):
            assert marker not in asset


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_composer_layout_and_attachment_workflow(
    tmp_path: Path, width: int, height: int, theme: str
) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    settings = DashboardSettings(
        ide_brain_dir=tmp_path / "brain",
        uber_agent_chat_file=tmp_path / "chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        transcripts_dir=tmp_path / "transcripts",
        telemetry_file=tmp_path / "runs.jsonl",
        workspaces_root=tmp_path / "workspaces",
        allow_insecure_bind=True,
    )

    async def runner(_argv: list[str], _stop_event: asyncio.Event) -> AsyncIterator[str]:
        yield json.dumps({"type": "result", "status": "success"})

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings, uber_agent_runner=runner),
            host="127.0.0.1",
            port=port,
            log_level="error",
            timeout_graceful_shutdown=3,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_for_port(port)
        with playwright.sync_playwright() as session:
            browser = _launch_chromium(session, tmp_path)
            try:
                page = browser.new_page(viewport={"width": width, "height": height})
                page.set_default_timeout(5000)
                page.add_init_script(f"localStorage.setItem('nostromo-hq-theme', '{theme}')")
                uploads = []
                upload_path = "**/api/uber-agent/upload"
                page.on(
                    "request",
                    lambda request: (
                        uploads.append(request) if request.url.endswith("/upload") else None
                    ),
                )
                page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                page.locator("#uber-agent-toggle-btn").click()
                page.locator('[data-uber-empty="true"]').wait_for()
                assert page.locator("html").get_attribute("data-theme") == theme

                attach = page.locator("#uber-agent-attach-btn")
                context = page.locator("#uber-agent-context-btn")
                send = page.locator("#uber-agent-submit-btn")
                composer = page.locator("#uber-agent-composer-form")
                assert (
                    page.locator('#uber-agent-capture-btn, [class*="uber-capture-"]').count() == 0
                )
                assert composer.locator(".uber-composer-actions-left > *").count() == 2
                assert send.is_disabled()
                assert attach.is_visible()
                assert attach.get_attribute("data-tooltip")
                boxes = [control.bounding_box() for control in (attach, context, send)]
                assert all(boxes)
                attach_box, context_box, send_box = boxes
                assert attach_box["x"] + attach_box["width"] + 6 == pytest.approx(context_box["x"])
                assert context_box["x"] + context_box["width"] <= send_box["x"]
                assert all(box["x"] >= 0 and box["x"] + box["width"] <= width for box in boxes)
                centers = [box["y"] + box["height"] / 2 for box in boxes]
                assert max(centers) - min(centers) <= 1
                if width == 390:
                    assert all(min(box["width"], box["height"]) >= 36 for box in boxes)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                for container in (page.locator("#uber-agent-drawer"), composer):
                    assert container.evaluate("(el) => el.scrollWidth <= el.clientWidth")
                for control in (attach, context, send):
                    control.hover()
                    assert [target.bounding_box() for target in (attach, context, send)] == boxes
                context.click()
                assert context.get_attribute("aria-pressed") == "false"
                assert not uploads

                preview = composer.locator(".uber-attachment-item")
                with page.expect_file_chooser() as picker:
                    attach.click()
                assert not uploads
                with page.expect_response(upload_path) as picked:
                    picker.value.set_files(
                        {"name": "picked.png", "mimeType": "image/png", "buffer": _MINIMAL_PNG}
                    )
                assert picked.value.ok
                preview.wait_for()
                preview.locator(".uber-attachment-remove").click()
                preview.wait_for(state="hidden")

                input_field = composer.locator("#uber-agent-input")
                retained_files = []
                for method, target in (("paste", input_field), ("drop", composer)):
                    with page.expect_response(upload_path) as uploaded:
                        target.evaluate(
                            """(el, {method, png}) => {
                                const data = new DataTransfer();
                                data.items.add(new File([new Uint8Array(png)], method + ".png",
                                                        {type: "image/png"}));
                                if (method === "paste") {
                                    el.dispatchEvent(new ClipboardEvent("paste", {
                                        bubbles: true, cancelable: true, clipboardData: data,
                                    }));
                                } else {
                                    data.items.add(new File(["ignored"], "notes.txt",
                                                            {type: "text/plain"}));
                                    for (const type of ["dragover", "drop"]) {
                                        const accepted = !el.dispatchEvent(new DragEvent(type, {
                                            bubbles: true, cancelable: true, dataTransfer: data,
                                        }));
                                        if (!accepted) throw new Error(type + " was not handled");
                                    }
                                }
                            }""",
                            {"method": method, "png": list(_MINIMAL_PNG)},
                        )
                    assert uploaded.value.ok
                    retained_files.append(uploaded.value.json()["filename"])
                    preview.last.get_by_alt_text(f"{method}.png").wait_for()

                preview.last.locator(".uber-attachment-thumb-btn").click()
                lightbox = page.locator("#uber-agent-lightbox")
                lightbox.wait_for()
                page.wait_for_function(
                    'document.getElementById("uber-agent-lightbox-img").naturalWidth === 1'
                )
                page.locator("#uber-agent-lightbox-close").click()
                lightbox.wait_for(state="hidden")

                input_field.fill("Review these screenshots")
                with page.expect_response("**/api/uber-agent/message") as sent:
                    send.click()
                assert sent.value.ok
                payload = sent.value.request.post_data_json
                assert payload["message"] == "Review these screenshots"
                assert payload["attachments"] == retained_files
                assert len(uploads) == 3
                preview.first.wait_for(state="hidden")
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive()
