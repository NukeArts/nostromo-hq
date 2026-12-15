"""GÖDEL Check adversarial regression tests for TKT-0261 Uber Agent refactor."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path

from nostromo_hq import app as app_module
from nostromo_hq.collectors.uber_agent import UberAgentManager
from nostromo_hq.collectors.uber_agent_io import (
    DEFAULT_PRINT_TIMEOUT,
    MAX_STEPS_PER_TURN,
    TURN_1_PREAMBLE,
)
from nostromo_hq.collectors.uber_agent_stream import (
    apply_ndjson_event,
    build_argv,
    build_prompt,
)
from nostromo_hq.config import DashboardSettings
from nostromo_hq.models import UberAgentState, UberAgentViewContext
from nostromo_hq.static_assets import CSS_BUNDLE_ORDER


def _strip_css_comments(source: str) -> str:
    return re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)


def _assert_balanced_css_braces(source: str, label: str) -> None:
    depth = 0
    for ch in _strip_css_comments(source):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0, f"{label} has an unmatched closing brace"
    assert depth == 0, f"{label} has {depth} unclosed opening brace(s)"


def test_godel_build_prompt_and_argv_boundaries(tmp_path: Path) -> None:
    """Probe empty/whitespace sections, attachment fallback, and flag-like prompt argv."""
    assert (
        build_prompt(
            "   \n\t  ",
            is_first_turn=False,
            attachment_paths=[],
            context=None,
            handoff_context="   ",
        )
        == ""
    )

    shot = tmp_path / "screen.png"
    attachment_only = build_prompt(
        "  ",
        is_first_turn=False,
        attachment_paths=[shot],
        context=None,
        handoff_context=None,
    )
    assert attachment_only.startswith("Please inspect the attached screenshot(s).\n\n")
    assert f"- {shot}" in attachment_only

    full_prompt = build_prompt(
        "Check status",
        is_first_turn=True,
        attachment_paths=[shot],
        context=UberAgentViewContext(tab="boss", ticket_key="TKT-0261", project="nostromo-hq"),
        handoff_context="  [IDE sync] prior context  ",
    )
    sections = full_prompt.split("\n\n")
    assert sections[0] == TURN_1_PREAMBLE
    assert sections[1] == "[IDE sync] prior context"
    assert sections[2] == "Check status"
    assert sections[3].startswith("Attached screenshots (inspect with read_file):")
    assert "TKT-0261" in sections[4]

    argv_no_conv = build_argv("agy", "--help", None)
    assert argv_no_conv == [
        "agy",
        "-p",
        "--help",
        "--output-format",
        "stream-json",
        "--print-timeout",
        DEFAULT_PRINT_TIMEOUT,
    ]
    assert "--dangerously-skip-permissions" not in argv_no_conv
    argv_skip = build_argv("agy", "--help", None, skip_permissions=True)
    assert argv_skip == [
        "agy",
        "-p",
        "--help",
        "--output-format",
        "stream-json",
        "--dangerously-skip-permissions",
        "--print-timeout",
        DEFAULT_PRINT_TIMEOUT,
    ]
    assert "--conversation" not in build_argv("agy", "hi", "")
    assert build_argv("agy", "hi", "conv-42")[-2:] == ["--conversation", "conv-42"]

    async def _noop_runner(_argv: list[str], _stop: object) -> AsyncIterator[str]:
        if False:
            yield ""

    settings = DashboardSettings(
        uber_agent_chat_file=tmp_path / "chat.json",
        uber_agent_uploads_dir=tmp_path / "uploads",
        ide_brain_dir=tmp_path / "ide-brain",
        agy_bin="/custom/agy",
    )
    mgr = UberAgentManager(settings, runner=_noop_runner)
    assert mgr._build_argv("hello", "conv-7")[0] == "/custom/agy"
    assert mgr._build_argv("hello", "conv-7")[-2:] == ["--conversation", "conv-7"]


def test_godel_apply_ndjson_event_malformed_and_cap_invariants() -> None:
    """Probe malformed payloads, conversation_id preservation, ticker transitions, and step cap."""
    state = UberAgentState(conversation_id="conv-keep")

    for bad_event in (
        {"type": None, "step_update": "not-a-dict", "result": ["not", "a", "dict"]},
        {"event": 12345, "conversation_id": 99999},
        {"type": "init", "conversation_id": "   "},
        {"type": "unknown_future_event", "payload": {"nested": True}},
    ):
        assert apply_ndjson_event(state, bad_event) == (None, None)
        assert state.conversation_id == "conv-keep"

    # Tool step sets ticker; subsequent thinking step and text delta must not clobber it.
    assert apply_ndjson_event(
        state,
        {"type": "tool_use", "name": "run_command", "toolSummary": "Running git status"},
    ) == (None, None)
    tool_ticker = state.activity_ticker
    assert tool_ticker == "Running git status"

    assert apply_ndjson_event(
        state,
        {"type": "step_update", "step_update": {"step_type": "thinking"}},
    ) == (None, None)
    assert state.activity_ticker == tool_ticker

    assert apply_ndjson_event(
        state,
        {"type": "text_delta", "text_delta": "Streamed chunk"},
    ) == (None, None)
    assert state.partial_reply == "Streamed chunk"
    assert state.activity_ticker == tool_ticker

    # Deduplicate consecutive labels, keep non-consecutive repeats, cap at MAX_STEPS_PER_TURN.
    cap_state = UberAgentState()
    for label_cmd in ("cmd-a", "cmd-a", "cmd-b", "cmd-a"):
        apply_ndjson_event(
            cap_state,
            {"type": "tool_use", "name": "run_command", "toolSummary": f"Running {label_cmd}"},
        )
    assert [step.label for step in cap_state.active_steps] == [
        "Running cmd-a",
        "Running cmd-b",
        "Running cmd-a",
    ]

    for idx in range(MAX_STEPS_PER_TURN + 15):
        apply_ndjson_event(
            cap_state,
            {"type": "tool_use", "name": "run_command", "toolSummary": f"Running step-{idx}"},
        )
    assert len(cap_state.active_steps) == MAX_STEPS_PER_TURN
    assert cap_state.activity_ticker == f"Running step-{MAX_STEPS_PER_TURN + 14}"

    # Error fallback and strict boolean is_error handling.
    assert apply_ndjson_event(
        state,
        {"type": "result", "status": "error", "error": None, "message": "", "result": ""},
    ) == (None, "Uber Agent returned an error.")
    assert apply_ndjson_event(
        state,
        {"type": "result", "status": "ok", "is_error": "true", "result": "Still ok"},
    ) == ("Still ok", None)


def test_godel_uber_agent_css_split_and_modularity_invariants() -> None:
    """Verify CSS brace balance, selector separation, bundle adjacency, and <=800L ceiling."""
    repo_root = Path(__file__).resolve().parents[1]
    css_dir = app_module.STATIC_DIR / "css"
    drawer_path = css_dir / "uber-agent-drawer.css"
    composer_path = css_dir / "uber-agent-composer.css"
    uber_agent_path = repo_root / "src" / "nostromo_hq" / "collectors" / "uber_agent.py"
    uber_stream_path = repo_root / "src" / "nostromo_hq" / "collectors" / "uber_agent_stream.py"

    drawer_text = drawer_path.read_text(encoding="utf-8")
    composer_text = composer_path.read_text(encoding="utf-8")

    _assert_balanced_css_braces(drawer_text, "uber-agent-drawer.css")
    _assert_balanced_css_braces(composer_text, "uber-agent-composer.css")

    assert ".uber-composer-dock" not in drawer_text
    assert ".uber-composer-shell" not in drawer_text
    assert ".uber-attachments-preview" not in drawer_text
    assert ".uber-attachment-item" not in drawer_text
    assert ".uber-composer-dock" in composer_text
    assert ".uber-attachments-preview" in composer_text
    assert ".uber-attachment-item" in composer_text

    drawer_idx = CSS_BUNDLE_ORDER.index("uber-agent-drawer.css")
    composer_idx = CSS_BUNDLE_ORDER.index("uber-agent-composer.css")
    assert composer_idx == drawer_idx + 1

    for path in (uber_agent_path, uber_stream_path, drawer_path, composer_path):
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 800, f"{path.name} exceeded 800-line ceiling ({line_count} lines)"
