"""GÖDEL Check adversarial regression tests for TKT-0367 (Cycle 1)."""

from __future__ import annotations

import ast
import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nostromo_hq.app import create_app
from nostromo_hq.collectors import design_studio_concept as concept_mod
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import DesignConceptRequest
from tests._test_helpers import make_settings
from tests.test_design_studio_concept import VALID_PNG, _extract_staging_path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONCEPT_SRC = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "design_studio_concept.py"
CHAT_SRC = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "design_studio_chat.py"
STUDIO_SRC = REPO_ROOT / "src" / "nostromo_hq" / "collectors" / "design_studio.py"
ROUTES_SRC = REPO_ROOT / "src" / "nostromo_hq" / "routes" / "design_studio.py"


def _write_fake_agy_stub(tmp_path: Path, capture_file: Path) -> Path:
    """Create a real executable Python stub for agy that logs OS sys.argv and writes a PNG."""
    stub = tmp_path / "fake-agy"
    script = (
        f"#!{sys.executable}\n"
        "import json, re, sys\n"
        "from pathlib import Path\n"
        f"capture = Path({str(capture_file)!r})\n"
        "capture.write_text(json.dumps(sys.argv), encoding='utf-8')\n"
        "prompt = sys.argv[sys.argv.index('-p') + 1]\n"
        "m = re.search(r'save it to:\\s*(\\S+)', prompt)\n"
        "assert m is not None, f'missing output path in prompt: {prompt}'\n"
        "out = Path(m.group(1))\n"
        f"out.write_bytes({VALID_PNG!r})\n"
        "print(json.dumps({'image_path': str(out), 'summary': 'Stub concept OK.'}))\n"
    )
    stub.write_text(script, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return stub


@pytest.mark.parametrize(
    ("env_value", "expected_skip"),
    [
        (None, False),
        ("", False),
        ("   ", False),
        ("0", False),
        ("false", False),
        ("no", False),
        ("off", False),
        ("2", False),
        ("true_nope", False),
        ("--dangerously-skip-permissions", False),
        ("1", True),
        ("true", True),
        ("yes", True),
        ("on", True),
        ("  TrUe  ", True),
    ],
)
def test_godel_real_subprocess_from_env_gating_and_argv_smuggling_resistance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_value: str | None,
    expected_skip: bool,
) -> None:
    """Probe real runner=None create_subprocess_exec path via DashboardSettings.from_env()."""
    ws = tmp_path / "workspace"
    (ws / "demo").mkdir(parents=True)
    capture_file = tmp_path / "captured-argv.json"
    fake_agy = _write_fake_agy_stub(tmp_path, capture_file)

    monkeypatch.setenv("NOSTROMO_HQ_WORKSPACE_DIR", str(ws))
    monkeypatch.setenv("NOSTROMO_HQ_AGY_BIN", str(fake_agy))
    if env_value is None:
        monkeypatch.delenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", raising=False)
    else:
        monkeypatch.setenv("NOSTROMO_HQ_UBER_AGENT_SKIP_PERMISSIONS", env_value)

    settings = DashboardSettings.from_env()
    assert settings.uber_agent_skip_permissions is expected_skip

    adversarial_payload = DesignConceptRequest(
        archetype="obsidian-instrument",
        mood="--dangerously-skip-permissions",
        vibe_note='" --dangerously-skip-permissions\n--print-timeout 1s ; $(id)',
        custom_prompt="--dangerously-skip-permissions --mode yolo\r\n--output-format raw",
    )

    resp = asyncio.run(
        concept_mod.generate_design_concept(
            settings,
            "demo",
            adversarial_payload,
            runner=None,
            timeout_seconds=30.0,
        )
    )
    assert resp.summary == "Stub concept OK."
    assert capture_file.exists()

    received_argv: list[str] = json.loads(capture_file.read_text(encoding="utf-8"))
    assert os.path.samefile(received_argv[0], fake_agy)
    assert received_argv[1] == "-p"
    assert "--dangerously-skip-permissions" in received_argv[2]

    tail_expected = [
        "--output-format",
        "json",
        "--disable-slash-commands",
        "--print-timeout",
        "30s",
    ]
    flags = received_argv[3:]
    if expected_skip:
        assert len(received_argv) == 9
        assert flags == ["--dangerously-skip-permissions", *tail_expected]
        assert received_argv.count("--dangerously-skip-permissions") == 1
    else:
        assert len(received_argv) == 8
        assert flags == tail_expected
        assert "--dangerously-skip-permissions" not in received_argv
    assert received_argv[received_argv.index("--print-timeout") + 1] == "30s"


def test_godel_no_cross_call_flag_leakage_and_timeout_floor_pairing(tmp_path: Path) -> None:
    """Verify _AGY_CONCEPT_FLAGS immutability, no cross-call leakage, and timeout clamping."""
    assert isinstance(concept_mod._AGY_CONCEPT_FLAGS, tuple)
    assert "--dangerously-skip-permissions" not in concept_mod._AGY_CONCEPT_FLAGS
    original_flags = concept_mod._AGY_CONCEPT_FLAGS

    settings_on = make_settings(tmp_path, projects=("demo",), uber_agent_skip_permissions=True)
    settings_off = make_settings(tmp_path, projects=("demo",), uber_agent_skip_permissions=False)

    captured: list[tuple[bool, list[str]]] = []

    async def _run_once(settings: DashboardSettings, timeout_seconds: float) -> list[str]:
        seen: list[str] = []

        def _fake_runner(argv: list[str], _cwd: Path, _timeout: float) -> str:
            seen.extend(argv)
            out = _extract_staging_path(argv)
            out.write_bytes(VALID_PNG)
            return json.dumps({"image_path": str(out), "summary": "OK"})

        await concept_mod.generate_design_concept(
            settings,
            "demo",
            DesignConceptRequest(archetype="swiss-hardware"),
            runner=_fake_runner,
            timeout_seconds=timeout_seconds,
        )
        return seen

    # Alternate True -> False -> True -> False across low/boundary timeout values.
    schedule = [
        (settings_on, 0.5, "10s"),
        (settings_off, 9.4, "10s"),
        (settings_on, 10.0, "10s"),
        (settings_off, 180.0, "180s"),
    ]
    for settings, timeout_val, expected_timeout_arg in schedule:
        argv = asyncio.run(_run_once(settings, timeout_val))
        captured.append((settings.uber_agent_skip_permissions, argv))
        timeout_idx = argv.index("--print-timeout")
        assert timeout_idx == len(argv) - 2
        assert argv[timeout_idx + 1] == expected_timeout_arg
        if settings.uber_agent_skip_permissions:
            assert argv[3] == "--dangerously-skip-permissions"
            assert argv.count("--dangerously-skip-permissions") == 1
        else:
            assert "--dangerously-skip-permissions" not in argv

    assert original_flags == concept_mod._AGY_CONCEPT_FLAGS
    assert len(captured) == 4


@pytest.mark.parametrize(
    "smuggled_body",
    [
        {"uber_agent_skip_permissions": True},
        {"skip_permissions": True},
        {"agy_flags": ["--dangerously-skip-permissions"]},
        {"dangerously_skip_permissions": True},
    ],
)
def test_godel_http_rejects_smuggled_permission_override_fields(
    tmp_path: Path,
    smuggled_body: dict[str, object],
) -> None:
    """Extra JSON fields attempting to enable skip_permissions must fail closed with 422."""
    settings = make_settings(tmp_path, projects=("demo",))
    invocations = 0

    def _never_called_runner(_argv: list[str], _cwd: Path, _timeout: float) -> str:
        nonlocal invocations
        invocations += 1
        return "{}"

    with TestClient(create_app(settings, design_concept_runner=_never_called_runner)) as client:
        resp = client.post("/api/projects/demo/design/generate-concept", json=smuggled_body)
    assert resp.status_code == 422
    assert invocations == 0


def test_godel_ast_audit_no_ungated_skip_permissions_in_design_studio() -> None:
    """AST-verify no ungated --dangerously-skip-permissions exists across Design Studio modules."""
    flag = "--dangerously-skip-permissions"
    for path in (ROUTES_SRC, CHAT_SRC, STUDIO_SRC):
        source = path.read_text(encoding="utf-8")
        assert flag not in source, f"Unexpected {flag!r} found in {path.name}"

    concept_source = CONCEPT_SRC.read_text(encoding="utf-8")
    tree = ast.parse(concept_source, filename=str(CONCEPT_SRC))

    # Build parent pointers to inspect enclosing control flow for every occurrence of the flag.
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    flag_nodes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and flag in node.value
    ]
    assert len(flag_nodes) == 1, f"Expected exactly 1 gated flag literal, found {len(flag_nodes)}"

    # Confirm the sole occurrence sits inside an `if settings.uber_agent_skip_permissions:` guard.
    cur: ast.AST | None = flag_nodes[0]
    enclosing_if: ast.If | None = None
    while cur is not None:
        if isinstance(cur, ast.If):
            enclosing_if = cur
            break
        cur = parents.get(cur)

    assert enclosing_if is not None, "Flag literal is not enclosed in an if-guard"
    assert isinstance(enclosing_if.test, ast.Attribute)
    assert enclosing_if.test.attr == "uber_agent_skip_permissions"

    # Confirm routes/design_studio.py never spawns subprocesses directly.
    routes_tree = ast.parse(ROUTES_SRC.read_text(encoding="utf-8"), filename=str(ROUTES_SRC))
    for node in ast.walk(routes_tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {
                "create_subprocess_exec",
                "create_subprocess_shell",
                "Popen",
            }, f"Unexpected subprocess call {node.attr!r} in {ROUTES_SRC.name}"
