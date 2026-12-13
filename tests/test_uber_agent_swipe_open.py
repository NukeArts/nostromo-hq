"""Deterministic tests for TKT-0141: Mobile Swipe-Left Gesture to Open Uber Agent Drawer."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.config import DashboardSettings
from tests._static_bundle import (
    materialized_app_js_path,
    read_app_js,
    read_app_js_bytes,
    read_index_html,
)

_HARNESS_PATH = Path(__file__).resolve().parent / "_uber_swipe_open_harness.js"


def _find_node_binary() -> str | None:
    """Locate a local Node.js runtime (system or playwright bundled driver)."""
    found = shutil.which("node")
    if found:
        return found
    cache_root = Path.home() / ".cache" / "uv"
    if cache_root.exists():
        for candidate in sorted(
            cache_root.glob("archive-v0/*/lib/python*/site-packages/playwright/driver/node")
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _make_settings(tmp_path: Path) -> DashboardSettings:
    return DashboardSettings(
        workspace_dir=tmp_path / "ws",
        telemetry_file=tmp_path / "runs.jsonl",
        crew_log_dir=tmp_path / "crew-logs",
        crew_state_dir=tmp_path / "crew-state",
        autopilot_state_dir=tmp_path / "autopilot",
        uber_agent_chat_file=tmp_path / "uber-agent-chat.json",
        uber_agent_uploads_dir=tmp_path / "uber-uploads",
    )


def _run_swipe_scenario(tmp_path: Path, scenario: str) -> dict[str, object]:
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")
    app_js = tmp_path / "app.js"
    app_js.write_bytes(read_app_js_bytes())
    proc = subprocess.run(
        [node_bin, str(_HARNESS_PATH), str(app_js), scenario],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout.strip())


def test_swipe_open_module_bundled_and_within_line_budget(tmp_path: Path) -> None:
    """Verify modular file structure, cache-busting serving, and zero extra mobile chrome."""
    repo_root = Path(__file__).resolve().parent.parent
    swipe_mod = repo_root / "src/nostromo_hq/static/js/34b-uber-agent-swipe-open.js"
    assert swipe_mod.is_file()
    assert len(swipe_mod.read_text(encoding="utf-8").splitlines()) <= 500

    for rel in (
        "src/nostromo_hq/static/js/33-build-uber-message-node.js",
        "src/nostromo_hq/static/js/34-close-uber-agent-drawer.js",
    ):
        assert len((repo_root / rel).read_text(encoding="utf-8").splitlines()) <= 800

    bundled_js = read_app_js()
    assert "function bindUberAgentSwipeOpenGesture()" in bundled_js
    assert "function isInsideHorizontalUberScroller(" in bundled_js

    html = read_index_html()
    assert "uber-agent-drawer" in html
    assert "swipe-edge-handle" not in html
    assert "uber-mobile-fab" not in html

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert re.search(r"/static/app\.js\?v=[0-9a-f]{8}", index_resp.text)

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        assert "no-cache" in js_resp.headers.get("cache-control", "").lower()
        assert "bindUberAgentSwipeOpenGesture" in js_resp.text


def test_mobile_swipe_left_opens_drawer_without_autofocus_and_drag_preview(tmp_path: Path) -> None:
    """AC-1 & AC-2: Swipe-left from safe right half previews & opens without focusing input."""
    res = _run_swipe_scenario(tmp_path, "ac1_ac2_activation_and_preview")
    assert res["previewVisible"] is True
    assert res["previewDragging"] is True
    assert res["previewTransform"] == "translateX(360px)"
    assert res["openedMobile"] is True
    assert res["ariaHiddenOpen"] == "false"
    assert res["toggleIsOpen"] is True
    assert res["toggleExpanded"] == "true"
    assert res["draggingClearedOnOpen"] is True
    assert res["transformClearedOnOpen"] is True
    assert res["focusCountAfterMobileSwipe"] == 0
    assert res["openedTablet"] is True
    assert res["focusCountAfterTabletSwipe"] == 0
    assert res["openedCoarseWide"] is True
    assert res["focusCountAfterCoarseWide"] == 0


def test_horizontal_scrollers_timeline_charts_and_controls_suppress_swipe(tmp_path: Path) -> None:
    """AC-3 & GÖDEL: Scrollers, timeline, charts, form controls & Text targets suppress swipe."""
    res = _run_swipe_scenario(tmp_path, "ac3_scrollers_charts_controls_and_text_nodes")
    expected_suppressed = (
        "timelineScrollerZoom1",
        "timelineScrollerTextNode",
        "timelineViewport",
        "overflowTabBar",
        "tableScrollTdTextNode",
        "mdTableWrap",
        "workflowGraphRail",
        "widePreCodeTextNode",
        "wideStandaloneCodeTextNode",
        "customOverflowXAuto",
        "metricsChartSvgChild",
        "inputControl",
        "textareaControl",
        "selectControl",
        "rangeButtonControl",
        "sliderRoleControl",
        "contentEditableTextNode",
    )
    for key in expected_suppressed:
        assert res[key] is True, f"Expected swipe-left to be suppressed on {key}"
    assert res["openedOnEllipsizedHiddenOverflow"] is True


def test_modals_unflagged_lightboxes_and_multitouch_suppress_swipe(tmp_path: Path) -> None:
    """AC-4 & GÖDEL: Modal classes, unflagged lightboxes/backdrops & multi-touch block swipe."""
    res = _run_swipe_scenario(tmp_path, "ac4_modals_lightboxes_and_multitouch")
    assert res["blockedByHtmlModalOpen"] is True
    assert res["blockedByBodyHasOpenModal"] is True
    assert res["blockedByUnflaggedBoardLightbox"] is True
    assert res["blockedByUnflaggedUberLightbox"] is True
    assert res["blockedByProjectBackdrop"] is True
    assert res["blockedByBossDialogueBackdrop"] is True
    assert res["blockedByDesignStudioBackdrop"] is True
    assert res["blockedByMultiTouchStart"] is True
    assert res["wasDraggingBeforeSecondFinger"] is True
    assert res["cleanAfterSecondFinger"] is True


def test_desktop_guard_vertical_scroll_short_swipe_and_cancel_cleanup(tmp_path: Path) -> None:
    """AC-5 & GÖDEL: Desktop guard, vertical/diagonal lockouts, threshold & cancel cleanup."""
    res = _run_swipe_scenario(tmp_path, "ac5_desktop_vertical_short_and_cancel")
    assert res["blockedOnDesktop"] is True
    assert res["blockedOnVerticalThenHorizontal"] is True
    assert res["blockedAtExactSlopeBoundary"] is True
    assert res["blockedAtMinus55"] is True
    assert res["cleanAfterReversal"] is True
    assert res["cleanAfterTouchCancel"] is True
    assert res["openedAtMinus56"] is True


def test_repeated_open_close_cycles_and_history_hygiene(tmp_path: Path) -> None:
    """AC-6 & GÖDEL: Repeated swipe/Back cycles keep history & ignoringPopstate clean."""
    res = _run_swipe_scenario(tmp_path, "ac6_repeated_cycles_and_history_hygiene")
    assert res["c1Open"] is True
    assert res["c1HistIdxOpen"] == 1
    assert res["c1Closed"] is True
    assert res["c1ScrollRestored"] == 320
    assert res["c1HistIdxClosed"] == 0
    assert res["c2Open"] is True
    assert res["c2HistIdxOpen"] == 1
    assert res["c2Closed"] is True
    assert res["c2ScrollRestored"] == 510
    assert res["c2HistIdxClosed"] == 0
    assert res["c4Open"] is True
    assert res["drawerStateCountInStack"] == 1
    assert res["c4ClosedByBackAfterSilentClose"] is True
    assert res["finalTransform"] == ""
    assert res["finalDragging"] is False
    assert res["finalHistoryIndex"] == 0


def test_rapid_async_popstate_close_reopen_close_does_not_double_pop(tmp_path: Path) -> None:
    """Verify rapid close -> re-open -> close before async popstate calls history.back() once."""
    node_bin = _find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js runtime not found")
    app_js = tmp_path / "app.js"
    app_js.write_bytes(read_app_js_bytes())
    godel_harness = Path(__file__).resolve().parent / "_qa_uber_swipe_open_godel_harness.js"
    # Run an inline driver that loads the harness's async-back scenario semantics cleanly:
    # open -> close (async back #1 queued) -> re-open -> close again -> wait for async popstate.
    driver = tmp_path / "async_double_pop_probe.js"
    driver.write_text(
        godel_harness.read_text(encoding="utf-8").replace(
            'if (scenario === "godel_async_popstate_and_tab_nav_cycles") {',
            """if (scenario === "rapid_close_reopen_close_once") {
    backMode = "async";
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    const backBefore = historyLog.filter((e) => e[0] === "back").length;
    swipeRightDrawer(30, 160);
    swipeLeftDoc(card, 310, 400, 210, 402);
    await flush();
    const openMidRace = !drawer.classList.contains("hidden");
    swipeRightDrawer(30, 160);
    await waitMs(25);
    const backAfter = historyLog.filter((e) => e[0] === "back").length;
    console.log(JSON.stringify({
      openMidRace,
      backCallsDuringRace: backAfter - backBefore,
      closedAfterSettle: isCleanHidden(drawer),
      finalHistoryIndex: historyIndex,
    }));
    if (pendingAsyncBackTimer) clearTimeout(pendingAsyncBackTimer);
    return;
  }
  if (scenario === "godel_async_popstate_and_tab_nav_cycles") {""",
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [node_bin, str(driver), str(app_js), "rapid_close_reopen_close_once"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    res = json.loads(proc.stdout.strip())
    assert res["openMidRace"] is True
    assert res["backCallsDuringRace"] == 1
    assert res["closedAfterSettle"] is True
    assert res["finalHistoryIndex"] == 0


def test_static_bundle_materialization_isolates_distinct_worktrees(tmp_path: Path) -> None:
    """Verify materialized_app_js_path namespaces bundles by static_dir to avoid worktree races."""
    wt_a = tmp_path / "wt-a"
    wt_b = tmp_path / "wt-b"
    (wt_a / "js").mkdir(parents=True)
    (wt_b / "js").mkdir(parents=True)
    (wt_a / "js" / "01-a.js").write_text("const WT = 'A';\n", encoding="utf-8")
    (wt_b / "js" / "01-a.js").write_text("const WT = 'B';\n", encoding="utf-8")

    path_a = materialized_app_js_path(wt_a)
    path_b = materialized_app_js_path(wt_b)
    assert path_a != path_b
    assert path_a.parent != path_b.parent
    assert "const WT = 'A';" in path_a.read_text(encoding="utf-8")
    assert "const WT = 'B';" in path_b.read_text(encoding="utf-8")
