"""QA GÖDEL adversarial regression tests for TKT-0305 1-tap Uber Chat screen capture."""

from __future__ import annotations

import json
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
from tests._qa_workloads_viewport_harness import _launch_chromium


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


def test_godel_csp_headers_overlay_exclusions_and_tainted_media_resilience(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 1: CSP headers, zero CSP violations, exclusions, and tainted/broken media."""
    pw = pytest.importorskip("playwright.sync_api")
    server, thread, base_url, _uploads_dir = _start_live_server(tmp_path)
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

                nav_resp = page.goto(base_url, wait_until="domcontentloaded", timeout=15000)
                assert nav_resp is not None
                csp = nav_resp.headers.get("content-security-policy", "")
                perms = nav_resp.headers.get("permissions-policy", "")
                assert "default-src 'self'" in csp
                assert "img-src 'self' data: blob:" in csp
                assert "camera=()" in perms

                page.wait_for_selector("#uber-agent-toggle-btn", timeout=10000)
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)", timeout=5000)

                # Attach live CSP violation collector + inject adversarial DOM nodes:
                # 1. Broken <img> (naturalWidth == 0)
                # 2. Zero-sized <canvas>
                # 3. Tainted <canvas> whose toDataURL() throws SecurityError
                # 4. Excluded [data-capture-exclude="true"] cyan box
                # 5. Active .nostromo-tooltip yellow box
                page.evaluate(
                    """() => {
                      window.__godelCspViolations = [];
                      document.addEventListener("securitypolicyviolation", (ev) => {
                        window.__godelCspViolations.push({
                          directive: ev.violatedDirective,
                          blockedURI: ev.blockedURI,
                        });
                      });

                      const brokenImg = document.createElement("img");
                      brokenImg.id = "godel-broken-img";
                      brokenImg.alt = "broken";
                      brokenImg.setAttribute("src", "/static/does-not-exist-godel.png");
                      document.body.appendChild(brokenImg);

                      const zeroCanvas = document.createElement("canvas");
                      zeroCanvas.id = "godel-zero-canvas";
                      zeroCanvas.width = 0;
                      zeroCanvas.height = 0;
                      document.body.appendChild(zeroCanvas);

                      const taintedCanvas = document.createElement("canvas");
                      taintedCanvas.id = "godel-tainted-canvas";
                      taintedCanvas.width = 60;
                      taintedCanvas.height = 40;
                      taintedCanvas.toDataURL = () => {
                        throw new DOMException("Tainted canvas", "SecurityError");
                      };
                      document.body.appendChild(taintedCanvas);

                      const excludedBox = document.createElement("div");
                      excludedBox.id = "godel-excluded-box";
                      excludedBox.setAttribute("data-capture-exclude", "true");
                      excludedBox.style.cssText =
                        "position:fixed;top:60px;left:60px;width:160px;height:80px;" +
                        "background:#00ffff;z-index:9999;";
                      document.body.appendChild(excludedBox);

                      const tooltipBox = document.createElement("div");
                      tooltipBox.className = "nostromo-tooltip";
                      tooltipBox.style.cssText =
                        "position:fixed;top:160px;left:60px;width:160px;height:80px;" +
                        "background:#ffff00;z-index:9999;";
                      document.body.appendChild(tooltipBox);
                    }"""
                )

                with page.expect_response(
                    lambda resp: (
                        resp.url.endswith("/api/uber-agent/upload")
                        and resp.request.method == "POST"
                    ),
                    timeout=15000,
                ) as upload_info:
                    page.click("#uber-agent-capture-btn")

                assert upload_info.value.status == 201
                payload = upload_info.value.json()

                audit = page.evaluate(
                    """async (url) => {
                      const img = new Image();
                      await new Promise((res, rej) => {
                        img.onload = res;
                        img.onerror = rej;
                        img.src = url;
                      });
                      const c = document.createElement("canvas");
                      c.width = img.naturalWidth;
                      c.height = img.naturalHeight;
                      const ctx = c.getContext("2d");
                      ctx.drawImage(img, 0, 0);
                      const data = ctx.getImageData(0, 0, c.width, c.height).data;
                      let cyanCount = 0;
                      let yellowCount = 0;
                      for (let i = 0; i < data.length; i += 16) {
                        const r = data[i], g = data[i + 1], b = data[i + 2];
                        if (r < 40 && g > 220 && b > 220) cyanCount += 1;
                        if (r > 220 && g > 220 && b < 40) yellowCount += 1;
                      }
                      return {
                        cyanCount,
                        yellowCount,
                        cspViolations: window.__godelCspViolations,
                      };
                    }""",
                    payload["url"],
                )
                assert audit["cyanCount"] == 0
                assert audit["yellowCount"] == 0
                assert audit["cspViolations"] == []
                assert page_errors == []
                # Filter out the intentional 404 for the broken <img> probe
                unexpected_console = [
                    e for e in console_errors if "does-not-exist-godel" not in e and "404" not in e
                ]
                assert unexpected_console == []
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_godel_blank_viewport_rejected_without_uploading(tmp_path: Path) -> None:
    """GÖDEL Probe 2: Blank/uniform viewport triggers blank-canvas guard and skips upload."""
    pw = pytest.importorskip("playwright.sync_api")
    server, thread, base_url, _uploads_dir = _start_live_server(tmp_path)
    try:
        with pw.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.goto(base_url, wait_until="domcontentloaded", timeout=15000)
                page.wait_for_selector("#uber-agent-toggle-btn", timeout=10000)
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)", timeout=5000)

                upload_attempts: list[str] = []
                page.on(
                    "request",
                    lambda req: (
                        upload_attempts.append(req.url)
                        if req.url.endswith("/api/uber-agent/upload") and req.method == "POST"
                        else None
                    ),
                )

                page.fill("#uber-agent-input", "Draft must remain on blank capture")
                # Hide every non-excluded direct child of body so the rasterized viewport is blank
                page.evaluate(
                    """() => {
                      const keep = new Set([
                        "uber-agent-drawer",
                        "uber-agent-backdrop",
                        "uber-agent-fab",
                        "uber-agent-lightbox",
                      ]);
                      for (const child of Array.from(document.body.children)) {
                        if (!keep.has(child.id)) {
                          child.style.display = "none";
                        }
                      }
                    }"""
                )

                page.click("#uber-agent-capture-btn")
                page.wait_for_selector("#uber-agent-error:not(.hidden)", timeout=5000)
                err_text = page.text_content("#uber-agent-error-text") or ""
                assert "blank" in err_text.lower()
                assert upload_attempts == []
                assert page.input_value("#uber-agent-input") == "Draft must remain on blank capture"
                capture_disabled = page.evaluate(
                    "() => document.getElementById('uber-agent-capture-btn').disabled"
                )
                assert capture_disabled is False
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_godel_mobile_high_dpr_cap_long_context_pill_500_recovery_and_send(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 3: DPR=3 capped at 2x, long context label on 390px, 500 recovery, and send."""
    pw = pytest.importorskip("playwright.sync_api")
    server, thread, base_url, uploads_dir = _start_live_server(tmp_path)
    try:
        with pw.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            try:
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=3,
                )
                page = context.new_page()
                page.goto(base_url, wait_until="domcontentloaded", timeout=15000)
                page.wait_for_selector("#uber-agent-toggle-btn", timeout=10000)
                page.click("#uber-agent-toggle-btn")
                page.wait_for_selector("#uber-agent-drawer:not(.hidden)", timeout=5000)

                # Stress-test long context label on 390px mobile viewport
                geom = page.evaluate(
                    """() => {
                      const label = document.getElementById("uber-agent-context-label");
                      if (label) {
                        label.textContent =
                          "Context: Agent Progress · TKT-0305 Long Context Pill Overflow Probe";
                      }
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
                assert geom["captureWidth"] >= 36
                assert geom["captureHeight"] >= 36
                assert geom["sameRow"] is True
                assert geom["noOverlap"] is True
                assert geom["drawerOverflow"] <= 0

                # Simulate backend HTTP 500 upload failure and verify recovery + draft preservation
                page.fill("#uber-agent-input", "Retry after 500 error")
                page.route(
                    "**/api/uber-agent/upload",
                    lambda route: route.fulfill(
                        status=500,
                        content_type="application/json",
                        body='{"detail":"Simulated disk full"}',
                    ),
                )
                page.click("#uber-agent-capture-btn")
                page.wait_for_selector("#uber-agent-error:not(.hidden)", timeout=5000)
                assert "Simulated disk full" in (page.text_content("#uber-agent-error-text") or "")
                assert page.input_value("#uber-agent-input") == "Retry after 500 error"
                page.wait_for_selector("#uber-agent-capture-btn:not(.is-capturing)", timeout=5000)
                capture_disabled = page.evaluate(
                    "() => document.getElementById('uber-agent-capture-btn').disabled"
                )
                assert capture_disabled is False

                # Unroute 500 and retry capture -> must succeed and cap DPR=3 to 2x (780x1688)
                page.unroute("**/api/uber-agent/upload")
                with page.expect_response(
                    lambda resp: (
                        resp.url.endswith("/api/uber-agent/upload")
                        and resp.request.method == "POST"
                    ),
                    timeout=15000,
                ) as retry_upload:
                    page.click("#uber-agent-capture-btn")

                assert retry_upload.value.status == 201
                upload_payload = retry_upload.value.json()
                assert re.match(
                    r"^screen-[a-z0-9-]+-\d{6}\.png$",
                    upload_payload["original_name"],
                )
                saved_path = uploads_dir / upload_payload["filename"]
                w, h = _png_dimensions(saved_path.read_bytes())
                assert (w, h) == (780, 1688)

                # Submit draft + captured screenshot and verify POST /api/uber-agent/message payload
                sent_bodies: list[dict[str, Any]] = []

                def _capture_send(route: Any) -> None:
                    raw = route.request.post_data or "{}"
                    sent_bodies.append(json.loads(raw))
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body='{"status":"started","conversation_id":"c-godel"}',
                    )

                page.route("**/api/uber-agent/message", _capture_send)
                page.wait_for_selector(
                    "#uber-agent-attachments-preview .uber-attachment-thumb",
                    timeout=5000,
                )
                page.click("#uber-agent-submit-btn")
                page.wait_for_timeout(300)
                assert len(sent_bodies) == 1
                assert sent_bodies[0]["message"] == "Retry after 500 error"
                assert sent_bodies[0]["attachments"] == [upload_payload["filename"]]
                page.unroute("**/api/uber-agent/message")
            finally:
                browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
