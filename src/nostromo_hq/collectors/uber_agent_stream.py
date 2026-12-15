"""Build Uber Agent CLI input and reduce parsed stream events."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from nostromo_hq.collectors.uber_agent_io import (
    DEFAULT_PRINT_TIMEOUT,
    MAX_STEPS_PER_TURN,
    TURN_1_PREAMBLE,
    _extract_error_text,
    _extract_nested_text,
    _extract_step_from_event,
    _format_view_context_line,
)
from nostromo_hq.models import UberAgentState, UberAgentViewContext


def build_prompt(
    message: str,
    *,
    is_first_turn: bool,
    attachment_paths: list[Path],
    context: UberAgentViewContext | None,
    handoff_context: str | None = None,
) -> str:
    """Assemble the prompt sent to agy for Turn 1 or continuation turns."""
    sections: list[str] = []
    if is_first_turn:
        sections.append(TURN_1_PREAMBLE)

    if handoff_context and handoff_context.strip():
        sections.append(handoff_context.strip())

    user_body = message.strip()
    if user_body:
        sections.append(user_body)
    elif attachment_paths:
        sections.append("Please inspect the attached screenshot(s).")

    if attachment_paths:
        lines = ["Attached screenshots (inspect with read_file):"]
        for path in attachment_paths:
            lines.append(f"- {path}")
        sections.append("\n".join(lines))

    ctx_line = _format_view_context_line(context)
    if ctx_line:
        sections.append(ctx_line)

    return "\n\n".join(sections)


def build_argv(
    agy_bin: str,
    prompt: str,
    conversation_id: str | None,
    *,
    skip_permissions: bool = False,
) -> list[str]:
    """Construct the agy CLI arguments for the selected executable."""
    argv = [
        agy_bin,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
    ]
    if skip_permissions:
        argv.append("--dangerously-skip-permissions")
    argv.extend(["--print-timeout", DEFAULT_PRINT_TIMEOUT])
    if conversation_id:
        argv.extend(["--conversation", conversation_id])
    return argv


def _capture_conversation_id(
    state: UberAgentState,
    event: dict[str, Any],
    nested_step: dict[str, Any],
    nested_result: dict[str, Any],
) -> None:
    raw_conv_id = (
        event.get("conversation_id")
        or event.get("conversationId")
        or event.get("session_id")
        or event.get("sessionId")
        or nested_step.get("conversation_id")
        or nested_step.get("conversationId")
        or nested_result.get("conversation_id")
        or nested_result.get("conversationId")
    )
    if isinstance(raw_conv_id, str) and raw_conv_id.strip():
        state.conversation_id = raw_conv_id.strip()


def _append_reply_delta(state: UberAgentState, delta_text: str) -> None:
    if not delta_text:
        return
    state.partial_reply += delta_text
    if not state.activity_ticker or state.activity_ticker == "Thinking…":
        state.activity_ticker = "Writing response…"


def _handle_tool_use_event(
    state: UberAgentState,
    event: dict[str, Any],
    nested_step: dict[str, Any],
) -> None:
    step_type = str(nested_step.get("step_type") or "").strip().lower()
    step_delta = ""
    if isinstance(nested_step.get("text_delta"), str):
        step_delta = nested_step["text_delta"]
    elif isinstance(nested_step.get("delta"), str):
        step_delta = nested_step["delta"]
    elif step_type == "agent_response" and isinstance(nested_step.get("text"), str):
        step_delta = nested_step["text"]

    if step_delta:
        _append_reply_delta(state, step_delta)
        return
    if step_type == "thinking":
        if not state.activity_ticker:
            state.activity_ticker = "Thinking…"
        return

    step = _extract_step_from_event(event)
    if step is None:
        return
    state.activity_ticker = step.label
    if len(state.active_steps) < MAX_STEPS_PER_TURN and (
        not state.active_steps or state.active_steps[-1].label != step.label
    ):
        state.active_steps.append(step)


def _handle_text_delta_event(state: UberAgentState, event: dict[str, Any]) -> None:
    delta_text = ""
    if isinstance(event.get("text_delta"), str):
        delta_text = event["text_delta"]
    elif isinstance(event.get("delta"), str):
        delta_text = event["delta"]
    elif isinstance(event.get("delta"), dict):
        delta_text = _extract_nested_text(event["delta"])
    elif isinstance(event.get("text"), str):
        delta_text = event["text"]
    elif "content" in event:
        delta_text = _extract_nested_text(event.get("content"))
    elif isinstance(event.get("message"), dict):
        delta_text = _extract_nested_text(event["message"].get("content"))
    _append_reply_delta(state, delta_text)


def _handle_result_event(
    event: dict[str, Any],
    nested_result: dict[str, Any],
) -> tuple[str | None, str | None]:
    res_status = str(event.get("status") or nested_result.get("status") or "").strip().lower()
    is_err = (
        event.get("is_error") is True
        or nested_result.get("is_error") is True
        or res_status == "error"
    )
    if is_err:
        raw_err = (
            event.get("error")
            or nested_result.get("error")
            or event.get("message")
            or nested_result.get("message")
            or event.get("detail")
            or event.get("result")
        )
        return (None, _extract_error_text(raw_err, "Uber Agent returned an error."))
    for key in ("result", "response", "text", "content"):
        extracted = _extract_nested_text(event.get(key))
        if extracted:
            return (extracted, None)
    return (None, None)


def apply_ndjson_event(
    state: UberAgentState,
    event: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Apply a parsed stream-json event to state owned by the caller."""
    event_type = str(event.get("type") or event.get("event") or "").strip().lower()
    nested_step = event.get("step_update") if isinstance(event.get("step_update"), dict) else {}
    nested_result = event.get("result") if isinstance(event.get("result"), dict) else {}
    _capture_conversation_id(state, event, nested_step, nested_result)

    if event_type in {"init", "session_init", "system"}:
        return (None, None)
    if event_type in {"step_update", "tool_use", "tool_call", "tool_start"}:
        _handle_tool_use_event(state, event, nested_step)
        return (None, None)
    if event_type in {
        "agent_response",
        "assistant",
        "message",
        "content_block_delta",
        "text_delta",
    }:
        _handle_text_delta_event(state, event)
        return (None, None)
    if event_type in {"result", "turn_complete", "done"}:
        return _handle_result_event(event, nested_result)
    if event_type == "error":
        raw_err = event.get("error") or event.get("message") or event.get("detail")
        return (None, _extract_error_text(raw_err, "Uber Agent encountered an error."))
    return (None, None)
