"""Deterministic unit tests for shared test helpers, conftest fixtures, and _fake_dom.js."""

from __future__ import annotations

import ast
import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from nostromo_hq.config import DashboardSettings
from tests._test_helpers import (
    BOSS_MOCK_DOM_JS_PATH,
    FAKE_DOM_JS_PATH,
    TESTS_DIR,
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


def test_boss_mock_dom_js_syntax_and_runtime_contracts(node_binary: str) -> None:
    assert BOSS_MOCK_DOM_JS_PATH.is_file()
    syntax = subprocess.run(
        [node_binary, "--check", str(BOSS_MOCK_DOM_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert syntax.returncode == 0, syntax.stderr

    result = run_node_json(
        f"""
        const {{ createBossMockDom }} = require({json.dumps(str(BOSS_MOCK_DOM_JS_PATH))});
        const dom = createBossMockDom({{ autoCreateOnGetById: true }});
        const btn = dom.documentMock.getElementById("boss-reopen-ticket-btn");
        btn.classList.remove("hidden");
        btn.focus();
        const dynamicEl = dom.documentMock.getElementById("custom-dynamic-node");
        let escPressed = false;
        dom.documentMock.addEventListener("keydown", (e) => {{
          if (e.key === "Escape") {{ escPressed = true; e.preventDefault(); }}
        }});
        const evt = dom.documentMock.dispatchKeydown("Escape");
        console.log(JSON.stringify({{
          btnHidden: btn.classList.contains("hidden"),
          activeId: dom.documentMock.activeElement.id,
          dynamicCreated: dynamicEl !== null && dynamicEl.id === "custom-dynamic-node",
          escPressed,
          defaultPrevented: evt.defaultPrevented,
          tabCount: dom.tabButtons.length,
        }}));
        """,
        timeout=15,
    )
    assert result == {
        "btnHidden": False,
        "activeId": "boss-reopen-ticket-btn",
        "dynamicCreated": True,
        "escPressed": True,
        "defaultPrevented": True,
        "tabCount": 6,
    }


def test_no_reintroduced_duplicate_test_helpers() -> None:
    """Prevent re-copying shared helpers across tests/test_*.py (TKT-0227)."""
    forbidden = {"_find_node_binary", "_contrast_ratio", "_hex_to_rgb", "_relative_luminance"}
    offenders: list[str] = []
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in forbidden:
                offenders.append(f"{path.name}:{node.lineno} def {node.name}")
    assert not offenders, "Duplicate local helpers found:\n" + "\n".join(offenders)


def test_split_monolith_modules_stay_within_line_budget() -> None:
    """Verify the 5 split TKT-0227 test monoliths remain modular (<= 800 lines each)."""
    retired = [
        "test_qa_autopilot_controls_edge_cases.py",
        "test_qa_design_studio_edge_cases.py",
        "test_workloads_fixed_viewport.py",
        "test_boss_reopen_ticket.py",
        "test_boss_rerun_crew.py",
    ]
    for name in retired:
        assert not (TESTS_DIR / name).exists(), f"Retired monolith {name} should not exist"

    replacement_modules = [
        "test_qa_autopilot_controls_backend.py",
        "test_qa_autopilot_controls_frontend_races.py",
        "test_qa_autopilot_controls_frontend_errors.py",
        "test_qa_design_studio_backend_security.py",
        "test_qa_design_studio_frontend_modals.py",
        "test_qa_design_studio_frontend_normalization.py",
        "test_workloads_fixed_viewport_vm.py",
        "test_workloads_fixed_viewport_playwright.py",
        "test_boss_reopen_ticket_backend.py",
        "test_boss_reopen_ticket_frontend.py",
        "test_boss_rerun_crew_backend.py",
        "test_boss_rerun_crew_frontend.py",
    ]
    for name in replacement_modules:
        path = TESTS_DIR / name
        assert path.is_file(), f"Missing split module {name}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{name} exceeded 800-line budget ({line_count} lines)"


def test_godel_boss_mock_dom_isolation_and_boundary_contracts() -> None:
    """GÖDEL Probe 1: isolation, default autoCreate=false, disabled click, and fragments."""
    result = run_node_json(
        f"""
        const {{ createBossMockDom }} = require({json.dumps(str(BOSS_MOCK_DOM_JS_PATH))});

        const domA = createBossMockDom({{
          extraNodes: [["custom-extra", "section", "extra-cls"]],
        }});
        const domB = createBossMockDom();

        // Default autoCreateOnGetById=false must return null for unknown IDs.
        const missingA = domA.documentMock.getElementById("does-not-exist");
        const extraA = domA.documentMock.getElementById("custom-extra");
        const extraInB = domB.documentMock.getElementById("custom-extra");

        // Mutating domA must not leak into domB.
        const btnA = domA.documentMock.getElementById("boss-reopen-ticket-btn");
        const btnB = domB.documentMock.getElementById("boss-reopen-ticket-btn");
        btnA.classList.remove("hidden");
        btnA.focus();

        // Disabled button click must be suppressed; enabled click must fire.
        let clickCount = 0;
        btnA.addEventListener("click", () => {{ clickCount += 1; }});
        btnA.disabled = true;
        btnA.click();
        const clicksWhileDisabled = clickCount;
        btnA.disabled = false;
        btnA.click();
        const clicksAfterEnable = clickCount;

        // DocumentFragment transfers children and empties itself; textContent aggregates & clears.
        const host = domA.documentMock.createElement("div");
        const frag = domA.documentMock.createDocumentFragment();
        const span1 = domA.documentMock.createElement("span");
        span1.className = "chip";
        span1.textContent = "Alpha";
        const subBtn = domA.documentMock.createElement("button");
        subBtn.textContent = "Go";
        frag.appendChild(span1);
        frag.appendChild(subBtn);
        host.appendChild(frag);
        const fragRemaining = frag.children.length;
        const aggregatedText = host.textContent;
        const foundButtons = host.querySelectorAll("button").length;
        const foundChips = host.querySelectorAll(".chip").length;
        host.textContent = "Replaced";
        const childrenAfterTextReset = host.children.length;

        // Keydown without activeElement targets body; listeners share defaultPrevented in order.
        const keyOrder = [];
        let seenTargetTag = null;
        domB.documentMock.addEventListener("keydown", (e) => {{
          seenTargetTag = e.target.tagName;
          keyOrder.push("first");
          e.preventDefault();
        }});
        domB.documentMock.addEventListener("keydown", (e) => {{
          keyOrder.push(e.defaultPrevented ? "second-prevented" : "second-open");
        }});
        const keyEvt = domB.documentMock.dispatchKeydown("Escape");

        console.log(JSON.stringify({{
          missingIsNull: missingA === null,
          extraTag: extraA ? extraA.tagName : null,
          extraInBIsNull: extraInB === null,
          btnBStillHidden: btnB.classList.contains("hidden"),
          domBActiveIsNull: domB.documentMock.activeElement === null,
          clicksWhileDisabled,
          clicksAfterEnable,
          fragRemaining,
          aggregatedText,
          foundButtons,
          foundChips,
          childrenAfterTextReset,
          seenTargetTag,
          keyOrder,
          keyDefaultPrevented: keyEvt.defaultPrevented,
        }}));
        """,
        timeout=15,
    )
    assert result == {
        "missingIsNull": True,
        "extraTag": "SECTION",
        "extraInBIsNull": True,
        "btnBStillHidden": True,
        "domBActiveIsNull": True,
        "clicksWhileDisabled": 0,
        "clicksAfterEnable": 1,
        "fragRemaining": 0,
        "aggregatedText": "AlphaGo",
        "foundButtons": 1,
        "foundChips": 1,
        "childrenAfterTextReset": 0,
        "seenTargetTag": "BODY",
        "keyOrder": ["first", "second-prevented"],
        "keyDefaultPrevented": True,
    }


def test_godel_no_duplicate_helpers_in_support_modules_or_nested_scopes() -> None:
    """GÖDEL Probe 2: catch duplicated helpers in _*.py, nested defs, _luminance, _make_settings."""
    forbidden = {
        "_find_node_binary",
        "_contrast_ratio",
        "_hex_to_rgb",
        "_relative_luminance",
        "_luminance",
    }
    offenders: list[str] = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        if path.name == "_test_helpers.py":
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in forbidden:
                offenders.append(f"{path.name}:{node.lineno} def {node.name}")
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "_make_settings":
                segment = ast.get_source_segment(source, node) or ""
                if "DashboardSettings(" in segment:
                    offenders.append(
                        f"{path.name}:{node.lineno} _make_settings bypasses make_settings"
                    )
    assert not offenders, "Helper duplication/bypass offenders:\n" + "\n".join(offenders)

    support_modules = [
        "_boss_mock_dom.js",
        "_qa_autopilot_helpers.py",
        "_qa_design_studio_helpers.py",
        "_workloads_viewport_helpers.py",
    ]
    for name in support_modules:
        path = TESTS_DIR / name
        assert path.is_file(), f"Missing support module {name}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{name} exceeded 800-line budget ({line_count} lines)"


def test_godel_color_and_settings_helper_boundaries(tmp_path: Path) -> None:
    """GÖDEL Probe 3: invalid hex inputs, float-RGB contrast parity, and make_settings purity."""
    for bad in ("", "   ", "#", "#12", "#1234", "#12345678", "#gggggg"):
        with pytest.raises(ValueError):
            hex_to_rgb(bad)

    assert hex_to_rgb("  #AbC  ") == (0xAA, 0xBB, 0xCC)

    # Float RGB tuples (e.g., from alpha blending on 0-255 scale) must match hex equivalents
    # and remain strictly symmetric and monotonic across the sRGB linearize knee (10/255 vs 11/255).
    assert relative_luminance((10.0, 10.0, 10.0)) < relative_luminance((11.0, 11.0, 11.0))
    assert contrast_ratio((255.0, 255.0, 255.0), (14.0, 21.0, 31.0)) == pytest.approx(
        contrast_ratio("#ffffff", "#0e151f"), rel=1e-9
    )
    assert contrast_ratio("#5cb8ff", "#0e151f") == pytest.approx(
        contrast_ratio("#0e151f", "#5cb8ff"), rel=1e-9
    )

    # make_settings must not mutate shared defaults across calls or create directories on disk.
    first = make_settings(tmp_path / "a", port=9001, workload_user="alice")
    second = make_settings(tmp_path / "b")
    assert first.port == 9001
    assert first.workload_user == "alice"
    assert second.port != 9001
    assert second.workspace_dir == tmp_path / "b" / "workspace"
    assert not (tmp_path / "a").exists()
    assert not (tmp_path / "b").exists()
