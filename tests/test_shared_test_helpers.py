"""Deterministic unit tests for shared test helpers, conftest fixtures, and _fake_dom.js."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from nostromo_hq.config import DashboardSettings
from tests._test_helpers import (
    FAKE_DOM_JS_PATH,
    contrast_ratio,
    find_node_binary,
    hex_to_rgb,
    make_settings,
    read_fake_dom_js,
    relative_luminance,
    run_node_js,
    run_node_json,
)


def test_make_settings_isolates_paths_and_applies_overrides(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, workload_user="ci-bot", port=9090)
    assert isinstance(settings, DashboardSettings)
    assert settings.workspace_dir == tmp_path / "workspace"
    assert settings.telemetry_file == tmp_path / "runs.jsonl"
    assert settings.crew_state_dir == tmp_path / "crew-state"
    assert settings.metrics_history_db == tmp_path / "metrics.db"
    assert settings.metrics_sample_interval_sec == 0.0
    assert settings.security_loops_dir == tmp_path / "security-loops"
    assert settings.refactor_loops_dir == tmp_path / "refactor-loops"
    assert settings.workload_user == "ci-bot"
    assert settings.port == 9090


def test_conftest_fixtures_provide_isolated_settings_and_paths(
    dashboard_settings: DashboardSettings,
    make_settings_factory: Callable[..., DashboardSettings],
    fake_dom_js_path: Path,
    tmp_path: Path,
) -> None:
    assert dashboard_settings.workspace_dir.parent == tmp_path
    custom = make_settings_factory(tmp_path, host="0.0.0.0")
    assert custom.host == "0.0.0.0"
    assert fake_dom_js_path == FAKE_DOM_JS_PATH
    assert fake_dom_js_path.is_file()


def test_hex_to_rgb_luminance_and_wcag_contrast_ratio() -> None:
    assert hex_to_rgb("#ffffff") == (255, 255, 255)
    assert hex_to_rgb("000") == (0, 0, 0)
    assert hex_to_rgb("#0f80ff") == (15, 128, 255)
    with pytest.raises(ValueError, match="hex color"):
        hex_to_rgb("#12345")

    assert relative_luminance("#000000") == pytest.approx(0.0)
    assert relative_luminance("#ffffff") == pytest.approx(1.0)
    assert contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0, rel=1e-3)
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, rel=1e-3)
    assert contrast_ratio("#777777", "#777777") == pytest.approx(1.0, rel=1e-3)
    assert contrast_ratio((255, 255, 255), (0, 0, 0)) == pytest.approx(21.0, rel=1e-3)


def test_find_node_binary_prefers_path_and_handles_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("tests._test_helpers.shutil.which", lambda _name: "/usr/bin/node")
    assert find_node_binary() == "/usr/bin/node"

    monkeypatch.setattr("tests._test_helpers.shutil.which", lambda _name: None)
    monkeypatch.setattr("tests._test_helpers.Path.home", lambda: tmp_path)
    fake_driver = (
        tmp_path
        / ".cache"
        / "uv"
        / "archive-v0"
        / "abc123"
        / "lib"
        / "python3.13"
        / "site-packages"
        / "playwright"
        / "driver"
        / "node"
    )
    fake_driver.parent.mkdir(parents=True)
    fake_driver.write_text("#!/bin/sh\n", encoding="utf-8")
    assert find_node_binary() == str(fake_driver)


def test_run_node_js_and_run_node_json_execute_and_check_errors() -> None:
    proc = run_node_js("console.log('hello:' + process.argv[1]);", args=["world"], timeout=15)
    assert proc.stdout.strip() == "hello:world"

    data = run_node_json("console.log(JSON.stringify({sum: 2 + 3, ok: true}));", timeout=15)
    assert data == {"sum": 5, "ok": True}

    with pytest.raises(AssertionError, match=r"Node\.js harness failed"):
        run_node_js("console.error('boom'); process.exit(2);", timeout=15)


def test_fake_dom_js_syntax_and_runtime_contracts(node_binary: str) -> None:
    assert "createBrowserEnv" in read_fake_dom_js()
    syntax = subprocess.run(
        [node_binary, "--check", str(FAKE_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert syntax.returncode == 0, syntax.stderr

    result = run_node_json(
        f"""
        const {{ createBrowserEnv, createSimpleNode, flushMicrotasks }} =
          require({json.dumps(str(FAKE_DOM_JS_PATH))});

        (async () => {{
          const env = createBrowserEnv({{ viewportWidth: 390, viewportHeight: 844 }});
          const host = env.documentMock.getElementById("panel-tab-dev");
          const child = env.documentMock.createElement("div");
          child.className = "artifact-preview";
          host.appendChild(child);
          child.scrollTop = 140;
          env.setSelectionOn(child);

          const connectedBefore = child.isConnected;
          const selectionBefore = env.getSelectionState().intact;
          host.removeChild(child);
          const connectedAfterDetach = child.isConnected;
          const scrollAfterDetach = child.scrollTop;
          const selectionAfterDetach = env.getSelectionState().intact;

          let htmlWrites = 0;
          let hidden = false;
          const simple = createSimpleNode("div", "timeline-scroller", {{
            clientWidth: 640,
            isHidden: () => hidden,
            onInnerHtmlWrite: () => {{ htmlWrites += 1; }},
          }});
          simple.innerHTML = "<b>x</b>";
          simple.scrollLeft = 50;
          const visibleWidth = simple.clientWidth;
          const visibleScroll = simple.scrollLeft;
          hidden = true;
          const hiddenWidth = simple.clientWidth;
          const hiddenScroll = simple.scrollLeft;

          await flushMicrotasks(2);
          console.log(JSON.stringify({{
            mobileMatch: env.windowMock.matchMedia("(max-width: 767px)").matches,
            connectedBefore,
            selectionBefore,
            connectedAfterDetach,
            scrollAfterDetach,
            selectionAfterDetach,
            htmlWrites,
            visibleWidth,
            visibleScroll,
            hiddenWidth,
            hiddenScroll,
          }}));
        }})();
        """,
        timeout=15,
    )
    assert result == {
        "mobileMatch": True,
        "connectedBefore": True,
        "selectionBefore": True,
        "connectedAfterDetach": False,
        "scrollAfterDetach": 0,
        "selectionAfterDetach": False,
        "htmlWrites": 1,
        "visibleWidth": 640,
        "visibleScroll": 50,
        "hiddenWidth": 0,
        "hiddenScroll": 0,
    }
