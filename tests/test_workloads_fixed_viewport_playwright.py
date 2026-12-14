"""Playwright Chromium E2E tests for TKT-0020 fixed-height workloads viewport."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import (
    AgentProgress,
    AgentsPayload,
    AutopilotStatus,
    ContainersSnapshot,
    ContainerWorkload,
    CpuMetrics,
    CrewRunsPayload,
    DashboardPayload,
    DiskMetrics,
    MemoryMetrics,
    MetricsPayload,
    ProcessWorkload,
    TelemetryPayload,
    TelemetryRun,
    TicketsOverviewPayload,
    WorkloadsPayload,
    WorkspacesPayload,
)


def _build_demo_dashboard_payload(
    procs: list[ProcessWorkload],
    containers: list[ContainerWorkload] | None = None,
    *,
    dev_procs: list[ProcessWorkload] | None = None,
    dev_running: bool = False,
) -> DashboardPayload:
    ctr_list = containers or []
    dev_proc_list = dev_procs if dev_procs is not None else procs
    run = TelemetryRun(
        ts="2026-12-12T18:00:00Z",
        project="nostromo-hq",
        role="dev",
        status="ok",
        notes="TKT-0020 fixed-height workloads verification",
    )
    agents = [
        AgentProgress(
            role="boss",
            label="Boss",
            description="Orchestrator",
            artifact_filename="SPEC.md",
            total_runs=1,
            ok_count=1,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="ui-designer",
            label="UI-Designer",
            description="Designer",
            artifact_filename="DESIGN.md",
            total_runs=1,
            ok_count=1,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="dev",
            label="Dev",
            description="Developer",
            artifact_filename="DEV_HANDOFF.md",
            total_runs=2,
            ok_count=2,
            success_rate_percent=100.0,
            latest_status="ok",
            latest_run=run,
            runs=[run],
            is_running=dev_running,
            active_stage="DEV" if dev_running else None,
            active_ticket_key="TKT-0020" if dev_running else None,
            workload_categories=["pytest", "chromium", "podman"],
            active_processes=dev_proc_list,
            active_containers=ctr_list,
        ),
        AgentProgress(
            role="qa",
            label="QA",
            description="QA",
            artifact_filename="QA_REPORT.md",
            total_runs=1,
            pass_count=1,
            success_rate_percent=100.0,
            latest_status="pass",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
        AgentProgress(
            role="ui-grader",
            label="UI-Grader",
            description="UI Grader",
            artifact_filename="UI_GRADE.md",
            total_runs=1,
            pass_count=1,
            success_rate_percent=100.0,
            latest_status="pass",
            latest_run=run,
            runs=[run],
            is_running=False,
        ),
    ]
    return DashboardPayload(
        generated_at="2026-12-12T18:15:00Z",
        git_commit="e385925",
        metrics=MetricsPayload(
            status="ok",
            uptime_seconds=3600,
            cpu=CpuMetrics(
                load_1m=0.5,
                load_5m=0.4,
                load_15m=0.3,
                running_tasks=1,
                total_tasks=120,
                cpu_count=8,
            ),
            memory=MemoryMetrics(
                total_bytes=16_000_000_000,
                used_bytes=4_000_000_000,
                available_bytes=12_000_000_000,
                free_bytes=10_000_000_000,
                used_percent=25.0,
            ),
            disk=DiskMetrics(
                mount="/",
                total_bytes=100_000_000_000,
                used_bytes=20_000_000_000,
                free_bytes=80_000_000_000,
                used_percent=20.0,
            ),
        ),
        workspaces=WorkspacesPayload(status="ok", workspace_dir="/tmp", projects=[]),
        telemetry=TelemetryPayload(
            status="ok",
            telemetry_file="/tmp/runs.jsonl",
            total_runs=1,
            filtered_runs=1,
            runs=[run],
            available_projects=["nostromo-hq"],
            available_roles=["dev"],
            available_statuses=["ok"],
        ),
        workloads=WorkloadsPayload(
            status="ok",
            user="agent",
            pytest_count=sum(1 for p in procs if p.category == "pytest"),
            chromium_count=sum(1 for p in procs if p.category == "chromium"),
            podman_count=len(ctr_list),
            processes=procs,
            containers=ctr_list,
        ),
        containers=ContainersSnapshot(status="ok", available=True, containers=[]),
        agents=AgentsPayload(status="ok", agents=agents),
        tickets=TicketsOverviewPayload(
            status="ok",
            source="http://127.0.0.1:8081",
            total=0,
            tickets=[],
        ),
        crew=CrewRunsPayload(status="ok", runs=[]),
        autopilot=AutopilotStatus(
            status="ok",
            enabled=False,
            paused=True,
            timer_active=False,
            sweep_running=False,
            pause_file="/tmp/paused",
        ),
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch_chromium(playwright_obj: Any, tmp_path: Path) -> Any:
    """Launch headless Chromium, providing a minimal Fontconfig file if none exists."""
    import os

    launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    launch_env: dict[str, str] | None = None
    if not Path("/etc/fonts/fonts.conf").is_file() and not os.environ.get("FONTCONFIG_FILE"):
        font_dir: Path | None = None
        cache_uv = Path.home() / ".cache" / "uv"
        if cache_uv.is_dir():
            for ttf in cache_uv.glob("**/playwright/**/*.ttf"):
                if ttf.is_file():
                    font_dir = ttf.parent
                    break
        fc_path = tmp_path / "fonts.conf"
        fc_cache = tmp_path / "fc-cache"
        dir_entry = f"  <dir>{font_dir}</dir>\n" if font_dir else ""
        fc_path.write_text(
            '<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n"
            f"{dir_entry}"
            f"  <cachedir>{fc_cache}</cachedir>\n"
            "</fontconfig>\n",
            encoding="utf-8",
        )
        launch_env = {**os.environ, "FONTCONFIG_FILE": str(fc_path)}

    try:
        return playwright_obj.chromium.launch(args=launch_args, env=launch_env)
    except Exception:
        cache_root = Path.home() / ".cache" / "ms-playwright"
        if cache_root.is_dir():
            for pattern in (
                "chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell",
                "chromium-*/chrome-linux*/chrome",
            ):
                for candidate in sorted(cache_root.glob(pattern), reverse=True):
                    if candidate.is_file():
                        return playwright_obj.chromium.launch(
                            executable_path=str(candidate),
                            headless=True,
                            args=launch_args,
                            env=launch_env,
                        )
        raise


@pytest.mark.parametrize(
    "viewport",
    [{"width": 1440, "height": 900}, {"width": 390, "height": 844}],
)
def test_playwright_zero_layout_shift_scroll_freeze_clear_and_expand(
    tmp_path: Path,
    viewport: dict[str, int],
) -> None:
    """AC-1..AC-6 Playwright proof: 0px CLS on Overview & Agent tabs, expand, Freeze & mobile."""
    sync_api = pytest.importorskip("playwright.sync_api")

    long_token = "uv run pytest tests/test_workloads.py --arg=" + ("A" * 420)
    xss_cmd = '<img src=x onerror="window.__xss=1"> uv run pytest tests/test_xss.py'
    xss_ctr = ContainerWorkload(
        id="deadbeef12345678",
        names=["<script>window.__xss=2</script>"],
        image="localhost/xss-probe:latest",
        status="Up 1m",
        state="running",
        created="2026-12-12T18:00:00Z",
    )
    one_proc = [
        ProcessWorkload(
            pid=999,
            category="pytest",
            command=xss_cmd,
            elapsed_seconds=4,
            cpu_percent=5.0,
            mem_percent=1.0,
        )
    ]
    six_procs = [
        ProcessWorkload(
            pid=1000 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=long_token if idx == 0 else f"uv run pytest -q tests/suite_{idx}.py",
            elapsed_seconds=12 + idx,
            cpu_percent=14.2,
            mem_percent=2.1,
        )
        for idx in range(6)
    ]
    eight_procs = [
        ProcessWorkload(
            pid=1500 + idx,
            category="pytest" if idx % 2 == 0 else "chromium",
            command=f"uv run pytest -q tests/rapid_{idx}.py",
            elapsed_seconds=8 + idx,
            cpu_percent=9.5,
            mem_percent=1.5,
        )
        for idx in range(8)
    ]
    burst_25 = [
        ProcessWorkload(
            pid=2000 + idx,
            category="pytest",
            command=f"uv run pytest -q tests/burst_{idx}.py",
            elapsed_seconds=5 + idx,
            cpu_percent=8.0,
            mem_percent=1.1,
        )
        for idx in range(25)
    ]

    state_box: dict[str, Any] = {
        "payload": _build_demo_dashboard_payload([]),
    }

    app = create_app(
        DashboardSettings(
            workspace_dir=tmp_path,
            telemetry_file=tmp_path / "runs.jsonl",
            crew_state_dir=tmp_path / "crew-state",
            autopilot_state_dir=tmp_path / "autopilot-state",
        )
    )

    @app.middleware("http")
    async def _intercept_dashboard(request: Any, call_next: Any) -> Any:
        if request.url.path == "/api/dashboard":
            from fastapi.responses import JSONResponse

            return JSONResponse(state_box["payload"].model_dump(mode="json"))
        return await call_next(request)

    port = _find_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "Ephemeral test server failed to start"

    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []

    try:
        with sync_api.sync_playwright() as p:
            browser = _launch_chromium(p, tmp_path)
            page = browser.new_page(viewport=viewport)
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on(
                "requestfailed",
                lambda req: failed_requests.append(f"{req.url}: {req.failure}"),
            )

            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            def measure_overview() -> dict[str, float]:
                return page.evaluate(
                    """() => {
                        const wlEl = document.getElementById('workloads-list');
                        const wl = wlEl.getBoundingClientRect();
                        const wlHdrEl = document.querySelector('.panel-workloads .panel-header');
                        const wlHdr = wlHdrEl.getBoundingClientRect();
                        const ctr = document.getElementById('panel-containers')
                            .getBoundingClientRect();
                        const tel = document.getElementById('panel-telemetry-title')
                            .getBoundingClientRect();
                        const freeze = document.getElementById('workloads-freeze-btn')
                            .getBoundingClientRect();
                        const clear = document.getElementById('workloads-clear-btn')
                            .getBoundingClientRect();
                        return {
                            wlHeight: Math.round(wl.height),
                            wlHeaderHeight: Math.round(wlHdr.height),
                            containersTop: Math.round(ctr.top + window.scrollY),
                            telemetryTop: Math.round(tel.top + window.scrollY),
                            freezeHeight: Math.round(freeze.height),
                            clearHeight: Math.round(clear.height),
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                            wlScrollWidth: wlEl.scrollWidth,
                            wlClientWidth: wlEl.clientWidth,
                        };
                    }"""
                )

            base_ov = measure_overview()
            assert base_ov["wlHeight"] == 150
            assert base_ov["scrollWidth"] <= base_ov["innerWidth"]
            if viewport["width"] <= 640:
                assert base_ov["freezeHeight"] >= 34
                assert base_ov["clearHeight"] >= 34

            # Transition 0 -> 1 -> 8 -> 0 rapid transitions + XSS safety -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(one_proc, [xss_ctr])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-live")
            m1 = measure_overview()
            assert m1["wlHeight"] == 150
            assert m1["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m1["containersTop"] == base_ov["containersTop"]
            assert m1["telemetryTop"] == base_ov["telemetryTop"]
            assert page.evaluate("() => typeof window.__xss === 'undefined'") is True
            assert page.locator("#workloads-list img, #workloads-list script").count() == 0

            state_box["payload"] = _build_demo_dashboard_payload(eight_procs)
            page.click("#refresh-btn")
            page.wait_for_timeout(150)
            m8 = measure_overview()
            assert m8["wlHeight"] == 150
            assert m8["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m8["containersTop"] == base_ov["containersTop"]
            assert m8["telemetryTop"] == base_ov["telemetryTop"]

            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-exited")
            m8_0 = measure_overview()
            assert m8_0["wlHeight"] == 150
            assert m8_0["containersTop"] == base_ov["containersTop"]
            assert m8_0["telemetryTop"] == base_ov["telemetryTop"]

            page.click("#workloads-clear-btn")
            page.wait_for_selector("#workloads-list .workload-idle-strip")

            # Transition 0 -> 6 workloads -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(six_procs)
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-live")
            m6 = measure_overview()
            assert m6["wlHeight"] == 150
            assert m6["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m6["containersTop"] == base_ov["containersTop"]
            assert m6["telemetryTop"] == base_ov["telemetryTop"]
            assert m6["scrollWidth"] <= m6["innerWidth"]

            # Expand 420+ char unbroken token in-viewport -> 0px outer height growth & 0px overflow
            page.locator("#workloads-list .workload-command").first.click()
            assert (
                page.locator("#workloads-list .workload-command").first.get_attribute(
                    "aria-expanded"
                )
                == "true"
            )
            m_exp = measure_overview()
            assert m_exp["wlHeight"] == 150
            assert m_exp["containersTop"] == base_ov["containersTop"]
            assert m_exp["telemetryTop"] == base_ov["telemetryTop"]
            assert m_exp["scrollWidth"] <= m_exp["innerWidth"]
            assert m_exp["wlScrollWidth"] <= m_exp["wlClientWidth"] + 1

            # Scroll preservation across refresh
            page.evaluate("() => { document.getElementById('workloads-list').scrollTop = 64; }")
            page.click("#refresh-btn")
            page.wait_for_timeout(200)
            preserved_scroll = page.evaluate(
                "() => document.getElementById('workloads-list').scrollTop"
            )
            assert preserved_scroll == 64

            # Freeze -> burst 25 -> Resume -> 0px shift & header invariance
            page.click("#workloads-freeze-btn")
            assert page.locator("#workloads-freeze-btn").text_content() == "Resume"
            assert page.locator("#workloads-freeze-btn").get_attribute("aria-pressed") == "true"
            m_frozen = measure_overview()
            assert m_frozen["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m_frozen["containersTop"] == base_ov["containersTop"]
            assert m_frozen["telemetryTop"] == base_ov["telemetryTop"]

            state_box["payload"] = _build_demo_dashboard_payload(burst_25)
            page.click("#refresh-btn")
            page.wait_for_timeout(200)
            # Still frozen at 6 items, while Overview live counter & background polling stay active
            assert page.locator("#workloads-list .workload-item").count() == 6
            assert page.locator("#count-pytest").text_content() == "25"

            # TKT-0034 window scroll preservation across background refresh poll
            page.evaluate("() => { window.scrollTo(0, 120); }")
            win_y_before = page.evaluate("() => Math.round(window.scrollY)")
            assert win_y_before > 0
            page.evaluate("() => { document.getElementById('refresh-btn').click(); }")
            page.wait_for_timeout(150)
            win_y_after = page.evaluate("() => Math.round(window.scrollY)")
            assert abs(win_y_after - win_y_before) <= 2
            page.evaluate("() => { window.scrollTo(0, 0); }")

            # Resume catches up immediately to 20 capped live items
            page.click("#workloads-freeze-btn")
            assert page.locator("#workloads-list .workload-item").count() == 20
            m_resumed = measure_overview()
            assert m_resumed["containersTop"] == base_ov["containersTop"]
            assert m_resumed["telemetryTop"] == base_ov["telemetryTop"]

            # Drop to 0 -> 20 exited retained -> Clear recent -> back to idle, 0px shift throughout
            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#workloads-list .workload-item.is-exited")
            assert page.locator("#workloads-list .workload-item.is-exited").count() == 20
            assert not page.locator("#workloads-clear-btn").is_disabled()
            m_exited = measure_overview()
            assert m_exited["containersTop"] == base_ov["containersTop"]
            assert m_exited["telemetryTop"] == base_ov["telemetryTop"]

            page.click("#workloads-clear-btn")
            page.wait_for_selector("#workloads-list .workload-idle-strip")
            assert page.locator("#workloads-clear-btn").is_disabled()
            m_cleared = measure_overview()
            assert m_cleared["wlHeight"] == 150
            assert m_cleared["wlHeaderHeight"] == base_ov["wlHeaderHeight"]
            assert m_cleared["containersTop"] == base_ov["containersTop"]
            assert m_cleared["telemetryTop"] == base_ov["telemetryTop"]

            # Agent tab (Dev -> Run History): Dev retains its own independent 20 exited items.
            # Clear Dev first to verify scope isolation, then test 0 -> 6 -> 0 -> Clear.
            page.click("#tab-dev")
            page.locator("#panel-tab-dev button[data-agent-view='history']").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-exited")
            page.locator("#panel-tab-dev .workload-clear-btn").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-idle-strip")

            def measure_agent() -> dict[str, float]:
                return page.evaluate(
                    """() => {
                        const root = document.getElementById('panel-tab-dev');
                        const wl = root.querySelector('.agent-workloads-list')
                            .getBoundingClientRect();
                        const wlHdr = root.querySelector('.agent-workloads-header')
                            .getBoundingClientRect();
                        const headings = Array.from(
                            root.querySelectorAll('h4.agent-subsection-title')
                        );
                        const runHistH4 = headings.find(
                            (h) => h.textContent.trim() === 'Run History'
                        );
                        const runHistRect = runHistH4.getBoundingClientRect();
                        const table = root.querySelector('table.data-table')
                            .getBoundingClientRect();
                        const freeze = root.querySelector('.workload-freeze-btn')
                            .getBoundingClientRect();
                        const clear = root.querySelector('.workload-clear-btn')
                            .getBoundingClientRect();
                        return {
                            wlHeight: Math.round(wl.height),
                            wlHeaderHeight: Math.round(wlHdr.height),
                            runHistoryTop: Math.round(runHistRect.top + window.scrollY),
                            tableTop: Math.round(table.top + window.scrollY),
                            freezeHeight: Math.round(freeze.height),
                            clearHeight: Math.round(clear.height),
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                        };
                    }"""
                )

            base_ag = measure_agent()
            assert base_ag["wlHeight"] == 120
            assert base_ag["scrollWidth"] <= base_ag["innerWidth"]
            if viewport["width"] <= 640:
                assert base_ag["freezeHeight"] >= 34
                assert base_ag["clearHeight"] >= 34

            # Transition 0 -> 1 -> 8 -> 0 with is_running toggling on Agent tab -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload(one_proc, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-live")
            ag1 = measure_agent()
            assert ag1["wlHeight"] == 120
            assert ag1["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag1["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag1["tableTop"] == base_ag["tableTop"]

            state_box["payload"] = _build_demo_dashboard_payload(eight_procs, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_timeout(150)
            ag8 = measure_agent()
            assert ag8["wlHeight"] == 120
            assert ag8["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag8["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag8["tableTop"] == base_ag["tableTop"]

            # Agent Freeze / Resume header height invariance
            page.locator("#panel-tab-dev .workload-freeze-btn").click()
            ag_frozen = measure_agent()
            assert ag_frozen["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag_frozen["runHistoryTop"] == base_ag["runHistoryTop"]
            page.locator("#panel-tab-dev .workload-freeze-btn").click()

            state_box["payload"] = _build_demo_dashboard_payload(six_procs, dev_running=True)
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-live")
            ag6 = measure_agent()
            assert ag6["wlHeight"] == 120
            assert ag6["wlHeaderHeight"] == base_ag["wlHeaderHeight"]
            assert ag6["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag6["tableTop"] == base_ag["tableTop"]
            assert ag6["scrollWidth"] <= ag6["innerWidth"]

            # Expand 420+ char command inside Agent tab -> 0px shift & 0px overflow
            page.locator("#panel-tab-dev .agent-workloads-list .workload-command").first.click()
            ag_exp = measure_agent()
            assert ag_exp["wlHeight"] == 120
            assert ag_exp["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag_exp["tableTop"] == base_ag["tableTop"]
            assert ag_exp["scrollWidth"] <= ag_exp["innerWidth"]

            # Drop to 0 -> exited -> Clear recent -> 0px shift
            state_box["payload"] = _build_demo_dashboard_payload([])
            page.click("#refresh-btn")
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-item.is-exited")
            ag0 = measure_agent()
            assert ag0["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag0["tableTop"] == base_ag["tableTop"]

            page.locator("#panel-tab-dev .workload-clear-btn").click()
            page.wait_for_selector("#panel-tab-dev .agent-workloads-list .workload-idle-strip")
            ag_cleared = measure_agent()
            assert ag_cleared["runHistoryTop"] == base_ag["runHistoryTop"]
            assert ag_cleared["tableTop"] == base_ag["tableTop"]

            # Main-branch parity: TKT-0081 Uber Agent sidebar toggle works cleanly
            page.click("#uber-agent-toggle-btn")
            page.wait_for_selector("#uber-agent-drawer:not(.hidden)")
            assert page.locator("#uber-agent-drawer").is_visible()
            page.click("#uber-agent-close-btn")

            # Global DOM hygiene check: zero [title], all [data-tooltip] <= 160 chars
            dom_audit = page.evaluate(
                """() => {
                    const titles = document.querySelectorAll('[title]').length;
                    const tips = Array.from(document.querySelectorAll('[data-tooltip]'))
                        .map((el) => (el.getAttribute('data-tooltip') || '').length);
                    return { titles, maxTip: tips.length ? Math.max(...tips) : 0 };
                }"""
            )
            assert dom_audit["titles"] == 0
            assert dom_audit["maxTip"] <= 160

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

    assert console_errors == []
    assert page_errors == []
    assert failed_requests == []
