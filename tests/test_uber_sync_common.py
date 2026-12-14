"""Deterministic unit tests for shared Uber Chat transcript sync and UTF-8 packing helpers."""

from __future__ import annotations

from nostromo_hq.collectors.uber_ide_sync import _mark_ide_unavailable
from nostromo_hq.collectors.uber_sync_common import (
    merge_transcript_turns_into_state,
    pack_turn_blocks_utf8,
)
from nostromo_hq.models import IdeLiveMessage, UberAgentMessage, UberAgentState


def _ide_turn(
    turn_id: str, role: str, content: str, ts: str = "2026-12-14T10:00:00Z"
) -> IdeLiveMessage:
    return IdeLiveMessage(id=turn_id, role=role, content=content, timestamp=ts)  # type: ignore[arg-type]


def _uber_msg(
    msg_id: str, role: str, content: str, *, is_handoff: bool = False
) -> UberAgentMessage:
    return UberAgentMessage(
        id=msg_id,
        role=role,  # type: ignore[arg-type]
        content=content,
        timestamp="2026-12-14T10:00:00Z",
        is_handoff=is_handoff,
    )


def test_merge_transcript_turns_watermark_and_fallback() -> None:
    """Watermark found slices strictly after it; missing watermark falls back to fallback_tail."""
    state = UberAgentState()
    turns = [
        _ide_turn("t1", "user", "First"),
        _ide_turn("t2", "assistant", "Second"),
        _ide_turn("t3", "user", "Third"),
        _ide_turn("t4", "assistant", "Fourth"),
    ]

    added, latest_id, now_iso = merge_transcript_turns_into_state(
        state,
        turns,
        conv_id="abcdef1234567890",
        watermark_id="t2",
        msg_id_prefix="ide",
        origin="ide",
        fallback_tail=2,
        initial_tail=2,
        dedupe_window=12,
    )
    assert added is True
    assert latest_id == "t4"
    assert now_iso
    assert [m.id for m in state.messages] == ["ide-abcdef12-t3", "ide-abcdef12-t4"]
    assert all(m.origin == "ide" for m in state.messages)

    # Matching watermark == latest is a fast no-op
    added_noop, latest_noop, _ = merge_transcript_turns_into_state(
        state,
        turns,
        conv_id="abcdef1234567890",
        watermark_id="t4",
        msg_id_prefix="ide",
        origin="ide",
        fallback_tail=2,
        initial_tail=2,
        dedupe_window=12,
    )
    assert added_noop is False
    assert latest_noop == "t4"

    # Missing watermark falls back to fallback_tail on a fresh state
    fresh = UberAgentState()
    added_fb, _, _ = merge_transcript_turns_into_state(
        fresh,
        turns,
        conv_id="abcdef1234567890",
        watermark_id="missing-id",
        msg_id_prefix="cli",
        origin="terminal",
        fallback_tail=2,
        initial_tail=None,
        dedupe_window=8,
    )
    assert added_fb is True
    assert [m.content for m in fresh.messages] == ["Third", "Fourth"]


def test_merge_transcript_turns_initial_tail_and_empty_input() -> None:
    """Empty visible_turns is a no-op; initial_tail=None imports all turns."""
    state = UberAgentState()
    assert merge_transcript_turns_into_state(
        state,
        [],
        conv_id="12345678",
        watermark_id=None,
        msg_id_prefix="ide",
        origin="ide",
        fallback_tail=2,
        initial_tail=2,
        dedupe_window=12,
    ) == (False, "", "")

    turns = [_ide_turn(f"t{i}", "user", f"Msg {i}") for i in range(1, 5)]
    added, latest_id, _ = merge_transcript_turns_into_state(
        state,
        turns,
        conv_id="12345678",
        watermark_id=None,
        msg_id_prefix="cli",
        origin="terminal",
        fallback_tail=2,
        initial_tail=None,
        dedupe_window=8,
    )
    assert added is True
    assert latest_id == "t4"
    assert len(state.messages) == 4


def test_merge_transcript_turns_dedupe_and_strip_view_ctx() -> None:
    """View-context suffixes are stripped when enabled and duplicate signatures are skipped."""
    state = UberAgentState(
        messages=[
            _uber_msg("web-1", "user", "Check TKT-0262\n[Current nostromo-hq view: tab=tickets]"),
            _uber_msg("ho-1", "assistant", "Handoff summary", is_handoff=True),
        ]
    )
    turns = [
        _ide_turn("t1", "user", "Check   TKT-0262  \n[Current nostromo-hq view: tab=boss]"),
        _ide_turn("t2", "user", "[Current nostromo-hq view: tab=boss]"),
        _ide_turn("t3", "user", "Ship it\n[Current nostromo-hq view: tab=boss]"),
        _ide_turn("t4", "assistant", "Done [Current nostromo-hq view: tab=boss]"),
    ]

    added, latest_id, _ = merge_transcript_turns_into_state(
        state,
        turns,
        conv_id="conv9999aaaa",
        watermark_id=None,
        msg_id_prefix="cli",
        origin="terminal",
        fallback_tail=6,
        initial_tail=None,
        dedupe_window=8,
        strip_view_ctx=True,
    )
    assert added is True
    assert latest_id == "t4"
    # t1 deduplicated against web-1; t2 became empty after stripping; t3 stripped; t4 kept intact
    new_msgs = state.messages[2:]
    assert [(m.id, m.content) for m in new_msgs] == [
        ("cli-conv9999-t3", "Ship it"),
        ("cli-conv9999-t4", "Done [Current nostromo-hq view: tab=boss]"),
    ]


def test_pack_turn_blocks_utf8_budget_and_multibyte_clipping() -> None:
    """Packs newest turns first, preserves order, and clips oversized newest turn safely."""
    turns = [
        _uber_msg("m1", "user", "Old message"),
        _uber_msg("m2", "assistant", "Middle reply"),
        _uber_msg("m3", "user", "Newest turn"),
    ]

    # Budget fits m2 + "\n\n" + m3, but not m1
    m2_block = "Assistant:\nMiddle reply"
    m3_block = "User:\nNewest turn"
    budget = len(m2_block.encode("utf-8")) + 2 + len(m3_block.encode("utf-8"))
    packed = pack_turn_blocks_utf8(turns, budget)
    assert packed == [m2_block, m3_block]

    # Oversized newest turn with multibyte UTF-8 gets clipped cleanly within budget
    emoji_turn = [_uber_msg("m4", "user", "🚀" * 20)]
    clipped = pack_turn_blocks_utf8(emoji_turn, remaining_budget=32)
    assert len(clipped) == 1
    assert clipped[0].startswith("User:\n")
    assert len(clipped[0].encode("utf-8")) <= 32

    # Tiny budget below prefix + 16 returns empty list
    assert pack_turn_blocks_utf8(emoji_turn, remaining_budget=16) == []
    assert pack_turn_blocks_utf8(turns, remaining_budget=0) == []


def test_mark_ide_unavailable_idempotent() -> None:
    """_mark_ide_unavailable resets status and ticker once, then returns False."""
    state = UberAgentState(ide_live_status="running", ide_activity_ticker="Editing file")
    assert _mark_ide_unavailable(state) is True
    assert state.ide_live_status == "unavailable"
    assert state.ide_activity_ticker is None
    assert _mark_ide_unavailable(state) is False
