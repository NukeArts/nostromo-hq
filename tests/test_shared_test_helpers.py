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


def test_make_settings_opt_in_filesystem_helpers_and_zero_local_wrappers(tmp_path: Path) -> None:
    """TKT-0249: opt-in workspace/project/telemetry/crew_bin setup and zero def _make_settings."""
    settings = make_settings(
        tmp_path,
        projects=("alpha-app", "beta-app"),
        ensure_crew_state=True,
        telemetry_records=[{"ts": "2026-12-14T10:00:00Z", "status": "ok"}],
        create_crew_bin=True,
    )
    assert (settings.workspace_dir / "alpha-app").is_dir()
    assert (settings.workspace_dir / "beta-app").is_dir()
    assert settings.crew_state_dir.is_dir()
    assert settings.telemetry_file.is_file()
    assert '"status": "ok"' in settings.telemetry_file.read_text(encoding="utf-8")
    assert Path(settings.crew_bin).is_file()

    # Ensure zero local def _make_settings wrappers remain across tests/*.py.
    offenders: list[str] = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("_make_settings"):
                offenders.append(f"{path.name}:{node.lineno} def {node.name}")
    assert not offenders, "Local _make_settings wrappers remain:\n" + "\n".join(offenders)


def test_fake_dom_create_el_and_simple_doc_runtime_contracts(node_binary: str) -> None:
    """TKT-0249: verify createEl, createClassList, createSimpleDoc, and child detachment."""
    elements_path = TESTS_DIR / "_fake_dom_elements.js"
    assert elements_path.is_file()
    syntax = subprocess.run(
        [node_binary, "--check", str(elements_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert syntax.returncode == 0, syntax.stderr

    result = run_node_json(
        f"""
        const {{ createEl, createSimpleDoc }} = require({json.dumps(str(FAKE_DOM_JS_PATH))});
        const doc = createSimpleDoc({{
          autoCreateOnGetById: false,
          extraNodes: [["panel-root", "section", "panel hidden"]],
        }});
        const root = doc.getElementById("panel-root");
        const missing = doc.getElementById("unknown-id");
        root.classList.remove("hidden");
        root.setAttribute("data-panel-scope", "overview");

        const child = doc.createElement("button");
        child.className = "chip active";
        child.textContent = "Go";
        child.setAttribute("data-ticket-key", "TKT-0249");
        root.appendChild(child);
        const foundBefore = root.querySelector("button.chip") === child;
        const parentBefore = child.parentNode === root;
        const rect = child.getBoundingClientRect();

        root.replaceChildren();
        const parentAfterReplace = child.parentNode;

        console.log(JSON.stringify({{
          missingIsNull: missing === null,
          rootClass: root.className,
          scopeDataset: root.dataset.panelScope,
          foundBefore,
          parentBefore,
          parentAfterReplaceIsNull: parentAfterReplace === null,
          rectWidth: rect.width,
          rectHeight: rect.height,
        }}));
        """,
        timeout=15,
    )
    assert result == {
        "missingIsNull": True,
        "rootClass": "panel",
        "scopeDataset": "overview",
        "foundBefore": True,
        "parentBefore": True,
        "parentAfterReplaceIsNull": True,
        "rectWidth": 100,
        "rectHeight": 20,
    }


def test_tkt0249_split_monoliths_retired_and_within_line_budget() -> None:
    """TKT-0249: verify all 12 >= 1,400-line monoliths stay retired and replacements <= 800L."""
    retired = [
        "test_boss_dialogue_viewport_and_modal.py",
        "test_qa_overview_active_crews_edge_cases.py",
        "test_clickable_ticket_and_artifact_jump_links.py",
        "test_research_dispatch_and_boss_ui.py",
        "test_qa_workloads_fixed_viewport_edge_cases.py",
        "test_qa_agent_currently_running_banner_edge_cases.py",
        "test_qa_project_overview_drawer_and_downloads_edge_cases.py",
        "test_boss_fix_loop_spotlight.py",
        "test_qa_boss_reopen_ticket_edge_cases.py",
        "test_design_studio_wizard.py",
        "test_qa_boss_merge_conflict_banner_edge_cases.py",
        "test_boss_dialogue_author_default_and_triage_pill.py",
    ]
    for name in retired:
        assert not (TESTS_DIR / name).exists(), f"Retired monolith {name} should not exist"

    new_modules = [
        "_fake_dom.js",
        "_fake_dom_elements.js",
        "_boss_dialogue_triage_harness.py",
        "_boss_dialogue_viewport_harness.py",
        "_boss_fix_loop_spotlight_fixtures.js",
        "_boss_fix_loop_spotlight_harness.js",
        "_clickable_jump_links_harness.py",
        "_qa_agent_running_banner_harness.py",
        "_qa_boss_reopen_harness.py",
        "_qa_project_overview_drawer_harness.py",
        "_qa_workloads_viewport_harness.py",
        "_research_dispatch_vm_harness.js",
        "test_boss_dialogue_author_default_backend.py",
        "test_boss_dialogue_author_default_frontend.py",
        "test_boss_dialogue_viewport_backend.py",
        "test_boss_dialogue_viewport_frontend.py",
        "test_boss_fix_loop_spotlight_backend.py",
        "test_boss_fix_loop_spotlight_frontend.py",
        "test_clickable_ticket_jump_links_backend.py",
        "test_clickable_ticket_jump_links_frontend.py",
        "test_design_studio_wizard_backend.py",
        "test_design_studio_wizard_frontend.py",
        "test_qa_agent_running_banner_backend.py",
        "test_qa_agent_running_banner_frontend.py",
        "test_qa_boss_merge_conflict_banner_backend.py",
        "test_qa_boss_merge_conflict_banner_fallback.py",
        "test_qa_boss_merge_conflict_banner_frontend.py",
        "test_qa_boss_reopen_ticket_backend.py",
        "test_qa_boss_reopen_ticket_frontend.py",
        "test_qa_overview_active_crews_backend.py",
        "test_qa_overview_active_crews_optimistic.py",
        "test_qa_overview_active_crews_slots.py",
        "test_qa_project_overview_drawer_backend.py",
        "test_qa_project_overview_drawer_frontend.py",
        "test_qa_workloads_fixed_viewport_playwright.py",
        "test_qa_workloads_fixed_viewport_vm.py",
        "test_research_dispatch_backend.py",
        "test_research_dispatch_frontend.py",
    ]
    for name in new_modules:
        path = TESTS_DIR / name
        assert path.is_file(), f"Missing modular file {name}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{name} exceeded 800-line budget ({line_count} lines)"

    # No Python test file >= 1,400 lines should remain.
    oversized = [
        f"{p.name} ({len(p.read_text(encoding='utf-8').splitlines())}L)"
        for p in sorted(TESTS_DIR.glob("test_*.py"))
        if len(p.read_text(encoding="utf-8").splitlines()) >= 1400
    ]
    assert not oversized, "Oversized >= 1,400-line test files remain: " + ", ".join(oversized)


def test_godel_tkt0249_no_stray_shadowed_tests_or_nested_make_settings() -> None:
    """GÖDEL Probe 1: no stray test_* in _*.py, no shadowed tests, no nested _make_settings."""
    stray_in_helpers: list[str] = []
    for path in sorted(TESTS_DIR.glob("_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "test_"
            ):
                stray_in_helpers.append(f"{path.name}:{node.lineno} {node.name}")
    assert not stray_in_helpers, "Stray test_* in support modules:\n" + "\n".join(stray_in_helpers)

    shadowed: list[str] = []
    nested_make_settings: list[str] = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if path.name.startswith("test_"):
            seen: set[str] = set()
            for node in tree.body:
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and node.name.startswith("test_"):
                    if node.name in seen:
                        shadowed.append(f"{path.name}:{node.lineno} {node.name}")
                    seen.add(node.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("_make_settings"):
                nested_make_settings.append(f"{path.name}:{node.lineno} def {node.name}")
    assert not shadowed, "Shadowed duplicate test functions:\n" + "\n".join(shadowed)
    assert not nested_make_settings, "Nested/local _make_settings found:\n" + "\n".join(
        nested_make_settings
    )


def test_godel_tkt0249_make_settings_opt_in_precedence_and_override_boundaries(
    tmp_path: Path,
) -> None:
    """GÖDEL Probe 2: telemetry precedence, empty records, custom dirs, and crew_bin override."""
    # Empty telemetry_text="" must take precedence over telemetry_records and create an empty file.
    s_text = make_settings(
        tmp_path / "case1",
        telemetry_text="",
        telemetry_records=[{"status": "should_not_be_written"}],
    )
    assert s_text.telemetry_file.is_file()
    assert s_text.telemetry_file.read_text(encoding="utf-8") == ""

    # Empty telemetry_records=[] creates an empty file at overridden telemetry_file.
    custom_tel = tmp_path / "case2" / "nested" / "custom-runs.jsonl"
    s_empty = make_settings(tmp_path / "case2", telemetry_file=custom_tel, telemetry_records=[])
    assert custom_tel.is_file()
    assert custom_tel.read_text(encoding="utf-8") == ""
    assert s_empty.telemetry_file == custom_tel

    # create_crew_bin=True must respect explicit crew_bin override without creating default stub.
    s_bin = make_settings(tmp_path / "case3", create_crew_bin=True, crew_bin="/custom/crew")
    assert s_bin.crew_bin == "/custom/crew"
    assert not (tmp_path / "case3" / "bin" / "nostromo-crew").exists()

    # Custom workspace_dir + projects creates subdirs inside overridden workspace only.
    custom_ws = tmp_path / "case4" / "custom-ws"
    s_ws = make_settings(tmp_path / "case4", workspace_dir=custom_ws, projects=("svc-a",))
    assert (custom_ws / "svc-a").is_dir()
    assert not (tmp_path / "case4" / "workspace").exists()
    assert s_ws.workspace_dir == custom_ws


def test_godel_tkt0249_fake_dom_elements_and_boss_mock_childnodes_contracts() -> None:
    """GÖDEL Probe 3: insertBefore fragment, dataset/class removal, event cancel, and childNodes."""
    result = run_node_json(
        f"""
        const {{ createEl, createSimpleDoc, matchesSelectorList }} =
          require({json.dumps(str(FAKE_DOM_JS_PATH))});
        const {{ createBossMockDom }} = require({json.dumps(str(BOSS_MOCK_DOM_JS_PATH))});

        const docA = createSimpleDoc({{ autoCreateOnGetById: false }});
        const docB = createSimpleDoc({{ autoCreateOnGetById: false }});
        const host = docA.register("host", "div", "box");
        const tail = docA.createElement("span");
        tail.textContent = "tail";
        host.appendChild(tail);

        const frag = docA.createDocumentFragment();
        const first = docA.createElement("button");
        first.className = "btn primary";
        first.setAttribute("data-ticket-id", "TKT-0249");
        first.textContent = "A";
        const second = docA.createElement("button");
        second.textContent = "B";
        frag.appendChild(first);
        frag.appendChild(second);
        host.insertBefore(frag, tail);

        const orderAfterInsert = host.children.map((c) => c.textContent);
        const fragEmptyAfterInsert = frag.children.length === 0;
        const attrSelectorMatch = matchesSelectorList(
          first,
          "span, button[data-ticket-id='TKT-0249']",
        );

        first.removeAttribute("data-ticket-id");
        first.removeAttribute("class");
        const datasetCleared = first.dataset.ticketId === undefined;
        const classCleared = first.className === "" && !first.classList.contains("btn");

        let clickFired = 0;
        first.addEventListener("click", (e) => {{ clickFired += 1; e.preventDefault(); }});
        first.disabled = true;
        first.click();
        const disabledClicks = clickFired;
        first.disabled = false;
        const notCancelled = first.dispatchEvent("click");

        const bossDom = createBossMockDom();
        const container = bossDom.documentMock.createElement("div");
        const leaf = bossDom.documentMock.createElement("span");
        container.appendChild(leaf);

        console.log(JSON.stringify({{
          docBIsolated: docB.getElementById("host") === null,
          orderAfterInsert,
          fragEmptyAfterInsert,
          attrSelectorMatch,
          datasetCleared,
          classCleared,
          disabledClicks,
          clickFired,
          notCancelled,
          bossChildNodesMatch:
            container.childNodes === container.children && container.childNodes.length === 1,
        }}));
        """,
        timeout=15,
    )
    assert result == {
        "docBIsolated": True,
        "orderAfterInsert": ["A", "B", "tail"],
        "fragEmptyAfterInsert": True,
        "attrSelectorMatch": True,
        "datasetCleared": True,
        "classCleared": True,
        "disabledClicks": 0,
        "clickFired": 1,
        "notCancelled": False,
        "bossChildNodesMatch": True,
    }
