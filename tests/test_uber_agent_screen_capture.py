"""Static & Playwright E2E tests for TKT-0305 1-tap Uber Chat screen capture."""

from __future__ import annotations

import re
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.static_assets import read_assembled_index_html, read_bundled_js
from tests._qa_workloads_viewport_harness import _launch_chromium

_STATIC_DIR = Path(__file__).resolve().parents[1] / "src" / "nostromo_hq" / "static"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Test server on 127.0.0.1:{port} did not start within {timeout}s")


def _start_live_server(tmp_path: Path) -> tuple[uvicorn.Server, threading.Thread, str, Path]:
    uploads_dir = tmp_path / "uploads"
    settings = DashboardSettings(
        ide_brain_dir=tmp_path / "brain",
        uber_agent_chat_file=tmp_path / "uber_chat.json",
        uber_agent_uploads_dir=uploads_dir,
        transcripts_dir=tmp_path / "cli_transcripts",
    )
    app = create_app(settings)
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_port(port)
    return server, thread, f"http://127.0.0.1:{port}", uploads_dir


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png_bytes[16:24])
    return width, height


def test_capture_button_markup_and_csp_safe_bundle() -> None:
    """Static check: capture button markup, no native title, and CSP-safe JS bundle."""
    html = read_assembled_index_html(_STATIC_DIR)
    assert 'id="uber-agent-capture-btn"' in html
    assert 'data-tooltip="Capture current screen"' in html

    btn_match = re.search(
        r'<button[^>]*id="uber-agent-capture-btn"[^>]*>',
        html,
        flags=re.DOTALL,
    )
    assert btn_match is not None
    assert "title=" not in btn_match.group(0)

    bundle = read_bundled_js(_STATIC_DIR)
    assert "handleUberScreenCapture" in bundle
    assert "captureCurrentViewportPngFile" in bundle
    assert "getDisplayMedia" not in bundle
    assert "new Function(" not in bundle


def test_desktop_capture_dark_light_canvas_exclusion_and_scroll(tmp_path: Path) -> None:
    """AC-1..5 & GÖDEL: Desktop Dark/Light capture, canvas, drawer exclusion, and scroll."""
    pw = pytest.importorskip("playwright.sync_api")
    server, thread, base_url, uploads_dir = _start_live_server(tmp_path)
    try:
        with pw.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                console_errors: list[str] = []
                page_errors: list[str] = []
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
                )
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                page.goto(base_url, wait_until="domcontentloaded", timeout=15000)
                page.wait_for_selector("#uber-agent-toggle-btn", timeout=10000)
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)", timeout=5000)

                # Verify single-row geometry and 0px hover CLS on desktop
                geom = page.evaluate(
                    """() => {
                      const attach = document.getElementById("uber-agent-attach-btn");
                      const capture = document.getElementById("uber-agent-capture-btn");
                      const ctx = document.getElementById("uber-agent-context-btn");
                      const submit = document.getElementById("uber-agent-submit-btn");
                      const drawer = document.getElementById("uber-agent-drawer");
                      const ar = attach.getBoundingClientRect();
                      const cr = capture.getBoundingClientRect();
                      const ctxr = ctx.getBoundingClientRect();
                      const sr = submit.getBoundingClientRect();
                      return {
                        attachRight: ar.right,
                        captureLeft: cr.left,
                        captureWidth: cr.width,
                        captureHeight: cr.height,
                        sameRow: Math.abs(ar.top - cr.top) <= 4 && Math.abs(cr.top - sr.top) <= 4,
                        noOverlap: cr.right <= ctxr.left + 1 && ctxr.right <= sr.left + 1,
                        drawerOverflow: drawer.scrollWidth - drawer.clientWidth,
                        hasTitle: capture.hasAttribute("title"),
                        tooltip: capture.getAttribute("data-tooltip"),
                      };
                    }"""
                )
                assert geom["captureLeft"] >= geom["attachRight"]
                assert geom["sameRow"] is True
                assert geom["noOverlap"] is True
                assert geom["drawerOverflow"] <= 0
                assert geom["hasTitle"] is False
                assert geom["tooltip"] == "Capture current screen"

                before_hover = page.locator("#uber-agent-capture-btn").bounding_box()
                page.hover("#uber-agent-capture-btn")
                after_hover = page.locator("#uber-agent-capture-btn").bounding_box()
                assert before_hover == after_hover

                # Inject a visible <canvas> beacon (pure green) behind the drawer
                # AND a pure magenta marker INSIDE the drawer that MUST be excluded.
                page.evaluate(
                    """() => {
                      const c = document.createElement("canvas");
                      c.id = "tkt0305-canvas-beacon";
                      c.width = 160;
                      c.height = 80;
                      c.style.cssText =
                        "position:fixed;top:90px;left:40px;width:160px;height:80px;z-index:5;";
                      const ctx = c.getContext("2d");
                      ctx.fillStyle = "#00ff00";
                      ctx.fillRect(0, 0, 160, 80);
                      document.body.appendChild(c);

                      const marker = document.createElement("div");
                      marker.id = "tkt0305-drawer-marker";
                      marker.style.cssText =
                        "width:120px;height:40px;background:#ff00ff;";
                      document.getElementById("uber-agent-drawer").prepend(marker);
                    }"""
                )

                # Type draft text to ensure it is preserved
                page.fill("#uber-agent-input", "Keep this draft safe")

                # Trigger 1-tap capture
                with page.expect_response(
                    lambda resp: (
                        resp.url.endswith("/api/uber-agent/upload")
                        and resp.request.method == "POST"
                    ),
                    timeout=15000,
                ) as upload_info:
                    page.click("#uber-agent-capture-btn")

                upload_resp = upload_info.value
                assert upload_resp.status == 201
                upload_payload = upload_resp.json()
                assert re.match(
                    r"^screen-[a-z0-9-]+-\d{6}\.png$",
                    upload_payload["original_name"],
                )

                # Verify uploaded PNG on disk
                saved_path = uploads_dir / upload_payload["filename"]
                assert saved_path.is_file()
                png_bytes = saved_path.read_bytes()
                w, h = _png_dimensions(png_bytes)
                assert w == 1280
                assert h == 800

                # Wait for thumbnail, inspect decoded pixels inside browser
                page.wait_for_selector(
                    "#uber-agent-attachments-preview .uber-attachment-thumb",
                    timeout=5000,
                )
                assert page.input_value("#uber-agent-input") == "Keep this draft safe"

                pixel_audit = page.evaluate(
                    """async (url) => {
                      const img = new Image();
                      await new Promise((res, rej) => {
                        img.onload = res;
                        img.onerror = rej;
                        img.src = url;
                      });
                      const canvas = document.createElement("canvas");
                      canvas.width = img.naturalWidth;
                      canvas.height = img.naturalHeight;
                      const ctx = canvas.getContext("2d");
                      ctx.drawImage(img, 0, 0);
                      const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                      let greenCount = 0;
                      let magentaCount = 0;
                      let sumLum = 0;
                      let samples = 0;
                      const uniqueColors = new Set();
                      for (let i = 0; i < data.length; i += 16) {
                        const r = data[i], g = data[i + 1], b = data[i + 2];
                        if (g > 220 && r < 40 && b < 40) greenCount += 1;
                        if (r > 220 && b > 220 && g < 40) magentaCount += 1;
                        sumLum += 0.2126 * r + 0.7152 * g + 0.0722 * b;
                        samples += 1;
                        if (uniqueColors.size < 64) {
                          uniqueColors.add(`${r >> 4},${g >> 4},${b >> 4}`);
                        }
                      }
                      return {
                        width: img.naturalWidth,
                        height: img.naturalHeight,
                        greenCount,
                        magentaCount,
                        avgLum: sumLum / Math.max(1, samples),
                        uniqueColorBuckets: uniqueColors.size,
                      };
                    }""",
                    upload_payload["url"],
                )
                assert pixel_audit["greenCount"] > 100  # Live <canvas> preserved!
                assert pixel_audit["magentaCount"] == 0  # Drawer excluded!
                assert pixel_audit["uniqueColorBuckets"] >= 3  # Non-blank variance!
                assert pixel_audit["avgLum"] < 120  # Dark theme!

                # Lightbox preview + close + 1-click removal
                page.click("#uber-agent-attachments-preview .uber-attachment-thumb-btn")
                page.wait_for_selector("#uber-agent-lightbox:not(.hidden)", timeout=5000)
                lightbox_w = page.evaluate(
                    "() => document.getElementById('uber-agent-lightbox-img').naturalWidth"
                )
                assert lightbox_w == 1280
                page.click("#uber-agent-lightbox-close")
                page.wait_for_selector("#uber-agent-lightbox.hidden", state="hidden", timeout=5000)

                page.click("#uber-agent-attachments-preview .uber-attachment-remove")
                page.wait_for_selector(
                    "#uber-agent-attachments-preview.hidden", state="hidden", timeout=5000
                )

                # Inject an element with XML-illegal ANSI control char in attribute & text
                # to guarantee XML 1.0 sanitization never breaks SVG rasterization.
                page.evaluate(
                    """() => {
                      const ansi = document.createElement("span");
                      ansi.id = "tkt0305-ansi-test";
                      ansi.setAttribute("data-tooltip", "log\\u001b[31mred\\u001b[0m");
                      ansi.textContent = "ansi\\u0007ok";
                      document.body.appendChild(ansi);
                    }"""
                )

                # Switch to Light theme and test scroll-offset fidelity
                scroll_y = page.evaluate(
                    """() => {
                      document.documentElement.setAttribute("data-theme", "light");
                      const canvasBeacon = document.getElementById("tkt0305-canvas-beacon");
                      if (canvasBeacon) canvasBeacon.remove();

                      const spacer = document.createElement("div");
                      spacer.id = "tkt0305-scroll-spacer";
                      spacer.style.cssText = "height:1800px;position:relative;";
                      const band = document.createElement("div");
                      band.id = "tkt0305-scroll-band";
                      band.style.cssText =
                        "position:absolute;top:650px;left:40px;width:240px;height:120px;background:#ff8800;";
                      spacer.appendChild(band);
                      document.body.appendChild(spacer);
                      const bandTop = band.getBoundingClientRect().top + window.scrollY;
                      window.scrollTo(0, Math.max(0, Math.round(bandTop - 160)));
                      return window.scrollY;
                    }"""
                )
                assert scroll_y >= 400

                with page.expect_response(
                    lambda resp: (
                        resp.url.endswith("/api/uber-agent/upload")
                        and resp.request.method == "POST"
                    ),
                    timeout=15000,
                ) as light_upload_info:
                    page.click("#uber-agent-capture-btn")

                light_payload = light_upload_info.value.json()
                light_audit = page.evaluate(
                    """async (url) => {
                      const img = new Image();
                      await new Promise((res, rej) => {
                        img.onload = res;
                        img.onerror = rej;
                        img.src = url;
                      });
                      const canvas = document.createElement("canvas");
                      canvas.width = img.naturalWidth;
                      canvas.height = img.naturalHeight;
                      const ctx = canvas.getContext("2d");
                      ctx.drawImage(img, 0, 0);
                      const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                      let orangeCount = 0;
                      let sumLum = 0;
                      let samples = 0;
                      for (let i = 0; i < data.length; i += 16) {
                        const r = data[i], g = data[i + 1], b = data[i + 2];
                        if (r > 220 && g > 110 && g < 165 && b < 40) orangeCount += 1;
                        sumLum += 0.2126 * r + 0.7152 * g + 0.0722 * b;
                        samples += 1;
                      }
                      return {
                        orangeCount,
                        avgLum: sumLum / Math.max(1, samples),
                      };
                    }""",
                    light_payload["url"],
                )
                assert light_audit["avgLum"] > 170  # Light theme background!
                assert light_audit["orangeCount"] > 100  # Scrolled band visible at scrollY=600!

                assert console_errors == []
                assert page_errors == []
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_mobile_390px_layout_double_tap_guard_and_failure_preserves_draft(tmp_path: Path) -> None:
    """AC-1, AC-3, AC-4 & GÖDEL: Mobile 390x844 tap target, double-tap block, error handling."""
    pw = pytest.importorskip("playwright.sync_api")
    server, thread, base_url, _uploads_dir = _start_live_server(tmp_path)
    try:
        with pw.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                console_errors: list[str] = []
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
                )

                page.goto(base_url, wait_until="domcontentloaded", timeout=15000)
                page.wait_for_selector("#uber-agent-toggle-btn", timeout=10000)
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)", timeout=5000)

                # Mobile 390x844 geometry & >= 36x36px tap target
                mobile_geom = page.evaluate(
                    """() => {
                      const attach = document.getElementById("uber-agent-attach-btn");
                      const capture = document.getElementById("uber-agent-capture-btn");
                      const ctx = document.getElementById("uber-agent-context-btn");
                      const submit = document.getElementById("uber-agent-submit-btn");
                      const drawer = document.getElementById("uber-agent-drawer");
                      const ar = attach.getBoundingClientRect();
                      const cr = capture.getBoundingClientRect();
                      const ctxr = ctx.getBoundingClientRect();
                      const sr = submit.getBoundingClientRect();
                      return {
                        captureWidth: cr.width,
                        captureHeight: cr.height,
                        sameRow: Math.abs(ar.top - cr.top) <= 4 && Math.abs(cr.top - sr.top) <= 4,
                        noOverlap:
                          ar.right <= cr.left + 1 &&
                          cr.right <= ctxr.left + 1 &&
                          ctxr.right <= sr.left + 1,
                        drawerOverflow: drawer.scrollWidth - drawer.clientWidth,
                      };
                    }"""
                )
                assert mobile_geom["captureWidth"] >= 36
                assert mobile_geom["captureHeight"] >= 36
                assert mobile_geom["sameRow"] is True
                assert mobile_geom["noOverlap"] is True
                assert mobile_geom["drawerOverflow"] <= 0

                # Concurrent double-tap guard with delayed upload
                upload_calls: list[dict[str, Any]] = []

                def _delayed_upload(route: Any) -> None:
                    upload_calls.append({"url": route.request.url})
                    time.sleep(0.35)
                    route.continue_()

                page.route("**/api/uber-agent/upload", _delayed_upload)

                box_before = page.locator("#uber-agent-capture-btn").bounding_box()
                page.evaluate(
                    """() => {
                      const btn = document.getElementById("uber-agent-capture-btn");
                      btn.click();
                      btn.click();
                    }"""
                )
                page.wait_for_selector("#uber-agent-capture-btn.is-capturing", timeout=3000)
                busy_state = page.evaluate(
                    """() => {
                      const btn = document.getElementById("uber-agent-capture-btn");
                      return {
                        disabled: btn.disabled,
                        ariaBusy: btn.getAttribute("aria-busy"),
                        hasClass: btn.classList.contains("is-capturing"),
                      };
                    }"""
                )
                assert busy_state == {"disabled": True, "ariaBusy": "true", "hasClass": True}
                box_during = page.locator("#uber-agent-capture-btn").bounding_box()
                assert box_before == box_during  # 0px CLS while capturing!

                # Wait for capture+upload to complete
                page.wait_for_selector("#uber-agent-capture-btn:not(.is-capturing)", timeout=10000)
                assert len(upload_calls) == 1
                page.unroute("**/api/uber-agent/upload")

                # Failure path preserves typed draft text & displays dismissible error
                page.fill("#uber-agent-input", "Draft must survive capture error")
                page.evaluate(
                    """() => {
                      HTMLCanvasElement.prototype.toBlob = function (cb) {
                        cb(null);
                      };
                    }"""
                )
                page.click("#uber-agent-capture-btn")
                page.wait_for_selector("#uber-agent-error:not(.hidden)", timeout=5000)
                error_text = page.text_content("#uber-agent-error-text") or ""
                assert "Screen capture failed" in error_text
                assert page.input_value("#uber-agent-input") == "Draft must survive capture error"

                # Dismiss error cleanly
                page.click("#uber-agent-error-dismiss")
                page.wait_for_selector("#uber-agent-error.hidden", state="hidden", timeout=5000)

                # Capture button stays enabled while an assistant turn is streaming
                page.route(
                    "**/api/uber-agent/state",
                    lambda route: route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=(
                            '{"conversation_id":"c1","status":"running","activity_ticker":"Thinking",'
                            '"started_at":"2026-12-15T00:00:00Z","partial_reply":"Working...",'
                            '"active_steps":[],"messages":[],"error":null,'
                            '"ide_auto_sync":true,"ide_linked_conversation_id":null,'
                            '"last_ide_synced_msg_id":null}'
                        ),
                    ),
                )
                page.wait_for_selector("#uber-agent-submit-btn.is-stop", timeout=5000)
                capture_disabled_while_streaming = page.evaluate(
                    "() => document.getElementById('uber-agent-capture-btn').disabled"
                )
                assert capture_disabled_while_streaming is False
                page.unroute("**/api/uber-agent/state")

                assert console_errors == []
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
