"""Playwright browser QA tests for Workloads fixed-height viewport and scroll stability."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import ContainerWorkload, ProcessWorkload
from tests._qa_workloads_viewport_harness import (
    _build_payload,
    _find_free_port,
    _launch_chromium,
)


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_stress_huge_container_3digit_counter_and_keyboard(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Real Chromium GÖDEL Probe: Huge container overflow, 3-digit counters, keyboard expand."""
    sync_api = pytest.importorskip("playwright.sync_api")

    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/probe_{idx}.py --flag={'Z' * 60}",
            elapsed_seconds=10 + idx,
            cpu_percent=12.0,
            mem_percent=2.0,
        )
        for idx in range(6)
    ]
    huge_ctr = ContainerWorkload(
        id="abcdef0123456789deadbeef",
        names=["container_" + ("X" * 450)],
        image="registry.internal.example.com/org/" + ("Y" * 300) + ":latest",
        status="Up 42 minutes (" + ("S" * 200) + ")",
        state="running",
        created="2026-12-12T18:00:00Z",
    )
    payload_idle = _build_payload([])
    payload_stress = _build_payload(six_procs, [huge_ctr], dev_running=True)
    payload_stress.workloads.pytest_count = 105
    payload_stress.workloads.chromium_count = 12
    payload_stress.workloads.podman_count = 14

    state_box: dict[str, Any] = {"payload": payload_idle}
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            base_top = page.evaluate(
                "() => Math.round(document.getElementById('panel-containers')"
                ".getBoundingClientRect().top + window.scrollY)"
            )

            # Jump from 0 -> 105 pytest / 12 chromium / 14 podman + huge container
            state_box["payload"] = payload_stress
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item")

            page.locator("#workloads-list .workload-command").last.click()
            metrics = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    return {
                        docScrollW: document.documentElement.scrollWidth,
                        innerW: window.innerWidth,
                        wlScrollW: wl.scrollWidth,
                        wlClientW: wl.clientWidth,
                        wlHeight: Math.round(wl.getBoundingClientRect().height),
                        containersTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                    };
                }"""
            )
            assert metrics["wlHeight"] == 150
            assert metrics["containersTop"] == base_top
            assert metrics["docScrollW"] <= metrics["innerW"]
            assert metrics["wlScrollW"] <= metrics["wlClientW"] + 1

            # Keyboard Enter / Space toggles aria-expanded on workload command button
            first_cmd = page.locator("#workloads-list .workload-command").first
            first_cmd.focus()
            page.keyboard.press("Enter")
            assert first_cmd.get_attribute("aria-expanded") == "true"
            page.keyboard.press("Space")
            assert first_cmd.get_attribute("aria-expanded") == "false"

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_frozen_agent_dom_and_hidden_tab_scroll(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Real Chromium GÖDEL Regression for DEF-1 (Frozen Agent DOM) & DEF-2 (Hidden-tab scroll)."""
    sync_api = pytest.importorskip("playwright.sync_api")

    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/probe_{idx}.py --flag={'Z' * 60}",
            elapsed_seconds=10 + idx,
            cpu_percent=12.0,
            mem_percent=2.0,
        )
        for idx in range(6)
    ]
    other_procs = [
        ProcessWorkload(
            pid=2000 + idx,
            category="pytest",
            command=f"uv run pytest -q tests/new_{idx}.py",
            elapsed_seconds=5 + idx,
            cpu_percent=9.0,
            mem_percent=1.5,
        )
        for idx in range(4)
    ]

    state_box: dict[str, Any] = {"payload": _build_payload(six_procs, dev_running=True)}
    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.add_init_script(
                """
                window.__capturedRefreshCb = null;
                const origSetInterval = window.setInterval.bind(window);
                window.setInterval = (fn, ms, ...rest) => {
                    if (ms >= 5000) window.__capturedRefreshCb = fn;
                    return origSetInterval(fn, ms, ...rest);
                };
                """
            )
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-item")

            # DEF-2: Dev scrollTop must survive Overview-tab background refresh + return
            page.click("#tab-dev")
            page.locator("#panel-tab-dev button[data-agent-view='history']").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item")
            page.evaluate(
                """() => {
                    const el = document.querySelector('#panel-tab-dev .agent-workloads-list');
                    el.scrollTop = 72;
                    el.dispatchEvent(new Event('scroll'));
                }"""
            )
            page.click("#tab-overview")
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            page.click("#tab-dev")
            page.wait_for_timeout(100)
            dev_scroll_after = page.evaluate(
                "() => document.querySelector('#panel-tab-dev .agent-workloads-list').scrollTop"
            )
            assert dev_scroll_after == 72, (
                f"DEF-2: Dev scrollTop wiped to {dev_scroll_after} after hidden-tab refresh"
            )

            # DEF-1: Frozen Dev DOM, focus & text selection must survive auto-refresh
            page.locator("#panel-tab-dev .workload-freeze-btn").click()
            page.evaluate(
                """() => {
                    const sel = '#panel-tab-dev .agent-workloads-list .workload-command';
                    const btn = document.querySelector(sel);
                    window.__devBtn = btn;
                    btn.focus();
                    const s = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(btn.querySelector('.workload-command-text'));
                    s.removeAllRanges();
                    s.addRange(range);
                }"""
            )
            state_box["payload"] = _build_payload(other_procs, dev_running=True)
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(250)
            dev_frozen = page.evaluate(
                """() => {
                    const sel = '#panel-tab-dev .agent-workloads-list .workload-command';
                    return {
                        sameNode: document.querySelector(sel) === window.__devBtn,
                        isConnected: window.__devBtn.isConnected,
                        stillFocused: document.activeElement === window.__devBtn,
                        selLen: window.getSelection().toString().length,
                    };
                }"""
            )
            assert dev_frozen["sameNode"] is True, (
                f"DEF-1: Frozen Dev DOM replaced on auto-refresh: {dev_frozen}"
            )
            assert dev_frozen["isConnected"] is True
            assert dev_frozen["stillFocused"] is True
            assert dev_frozen["selLen"] > 0

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_qa_playwright_cycle2_main_parity_uber_sidebar_window_scroll_and_boss_graph(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """Cycle 2 GÖDEL Probe: TKT-0081 Uber Agent sidebar, TKT-0034 window+viewport scroll,
    TKT-0049 Boss workflow graph, and Clear-recent shrink-then-grow parity in real Chromium."""
    sync_api = pytest.importorskip("playwright.sync_api")

    seven_procs = [
        ProcessWorkload(
            pid=3000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/parity_{idx}.py --arg={'P' * 50}",
            elapsed_seconds=12 + idx,
            cpu_percent=11.0,
            mem_percent=2.0,
        )
        for idx in range(7)
    ]
    one_proc = [seven_procs[0]]
    state_box: dict[str, Any] = {"payload": _build_payload(seven_procs, dev_running=True)}

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page_errors: list[str] = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.add_init_script(
                """
                window.__capturedRefreshCb = null;
                const origSetInterval = window.setInterval.bind(window);
                window.setInterval = (fn, ms, ...rest) => {
                    if (ms >= 5000) window.__capturedRefreshCb = fn;
                    return origSetInterval(fn, ms, ...rest);
                };
                """
            )
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-item")

            # 1. TKT-0081: Open Uber Agent sidebar and verify 0px workload shift & 0px overflow
            page.click("#uber-agent-toggle-btn")
            page.wait_for_timeout(150)
            drawer_open = page.evaluate(
                "() => !document.getElementById('uber-agent-drawer').hidden"
            )
            assert drawer_open is True
            base_with_drawer = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    const tel = document.getElementById('panel-telemetry-title');
                    return {
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        ctrTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                        telTop: Math.round(tel.getBoundingClientRect().top + window.scrollY),
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }"""
            )
            assert base_with_drawer["wlH"] == 150
            assert base_with_drawer["overflow"] <= 0

            # Transition 7 -> 1 (6 exited) while Uber Agent sidebar is open
            state_box["payload"] = _build_payload(one_proc, dev_running=True)
            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            after_with_drawer = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    const ctr = document.getElementById('panel-containers');
                    const tel = document.getElementById('panel-telemetry-title');
                    return {
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        ctrTop: Math.round(ctr.getBoundingClientRect().top + window.scrollY),
                        telTop: Math.round(tel.getBoundingClientRect().top + window.scrollY),
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                    };
                }"""
            )
            assert after_with_drawer["wlH"] == 150
            assert after_with_drawer["ctrTop"] == base_with_drawer["ctrTop"]
            assert after_with_drawer["telTop"] == base_with_drawer["telTop"]
            assert after_with_drawer["overflow"] <= 0

            page.click("#uber-agent-close-btn")
            page.wait_for_timeout(100)

            # 2. TKT-0034: Preserve BOTH window.scrollY and #workloads-list.scrollTop across poll
            page.evaluate(
                """() => {
                    window.scrollTo(0, 140);
                    const wl = document.getElementById('workloads-list');
                    wl.scrollTop = 72;
                    wl.dispatchEvent(new Event('scroll'));
                }"""
            )
            page.wait_for_timeout(50)
            before_scroll = page.evaluate(
                """() => ({
                    winY: Math.round(window.scrollY),
                    wlTop: Math.round(document.getElementById('workloads-list').scrollTop),
                })"""
            )
            assert before_scroll["wlTop"] == 72

            page.evaluate("() => window.__capturedRefreshCb && window.__capturedRefreshCb()")
            page.wait_for_timeout(200)
            after_scroll = page.evaluate(
                """() => ({
                    winY: Math.round(window.scrollY),
                    wlTop: Math.round(document.getElementById('workloads-list').scrollTop),
                })"""
            )
            assert after_scroll["winY"] == before_scroll["winY"]
            assert after_scroll["wlTop"] == 72

            # 3. Clear recent shrinks 7 -> 1 live row cleanly, disables Clear recent, keeps 150px
            page.click("#workloads-clear-btn")
            page.wait_for_timeout(100)
            cleared = page.evaluate(
                """() => {
                    const wl = document.getElementById('workloads-list');
                    return {
                        rows: wl.querySelectorAll('.workload-item').length,
                        liveRows: wl.querySelectorAll('.workload-item.is-live').length,
                        clearDisabled: document.getElementById('workloads-clear-btn').disabled,
                        wlH: Math.round(wl.getBoundingClientRect().height),
                        wlTop: Math.round(wl.scrollTop),
                    };
                }"""
            )
            assert cleared["rows"] == 1
            assert cleared["liveRows"] == 1
            assert cleared["clearDisabled"] is True
            assert cleared["wlH"] == 150
            assert cleared["wlTop"] == 0

            # 4. TKT-0049: Boss tab and workflow graph scaffold mount cleanly with zero errors
            page.click("#tab-boss")
            page.wait_for_selector("#panel-tab-boss:not(.hidden)")
            boss_ok = page.evaluate(
                """() => ({
                    panelVisible: !document.getElementById('panel-tab-boss').hidden,
                    hasGraphNode: Boolean(document.getElementById('boss-workflow-graph')),
                })"""
            )
            assert boss_ok["panelVisible"] is True
            assert boss_ok["hasGraphNode"] is True
            assert page_errors == []

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
