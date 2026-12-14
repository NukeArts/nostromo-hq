"""Caller-level regression probes for the shared Uber Chat sync refactor."""

import json
from pathlib import Path

from nostromo_hq.collectors.uber_cli_sync import sync_cli_transcript_into_state
from nostromo_hq.collectors.uber_handoff import build_uber_to_ide_handoff
from nostromo_hq.collectors.uber_ide_sync import sync_ide_transcript_into_state
from nostromo_hq.models import UberAgentAttachment, UberAgentMessage, UberAgentState

CONVERSATION = "11111111-2222-3333-4444-555555555555"
OTHER_CONVERSATION = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
TIMESTAMP = "2000-01-01T00:00:00Z"


def _write_transcript(brain: Path, conversation: str, *contents: str) -> None:
    logs = brain / conversation / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    events = [
        {
            "step_index": index,
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "created_at": TIMESTAMP,
            "content": content,
        }
        for index, content in enumerate(contents)
    ]
    (logs / "transcript.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
    )


def test_cli_filtered_turn_advances_watermark_without_touching_chat(tmp_path: Path) -> None:
    _write_transcript(tmp_path, CONVERSATION, "Terminal history")
    web_turn = UberAgentMessage(id="web-1", role="user", content="Web turn", timestamp=TIMESTAMP)
    state = UberAgentState(conversation_id=CONVERSATION, messages=[web_turn], updated_at=TIMESTAMP)

    changed, baseline_stat = sync_cli_transcript_into_state(
        state, transcripts_dir=tmp_path, last_stat=None
    )
    assert changed and baseline_stat is not None
    assert state.last_cli_transcript_msg_id == "step-0"
    assert state.messages == [web_turn]

    _write_transcript(
        tmp_path, CONVERSATION, "Terminal history", "[Current nostromo-hq view: tab=tickets]"
    )
    changed, filtered_stat = sync_cli_transcript_into_state(
        state, transcripts_dir=tmp_path, last_stat=baseline_stat
    )
    assert changed and filtered_stat != baseline_stat
    assert state.last_cli_transcript_msg_id == "step-1"
    assert state.messages == [web_turn]
    assert state.updated_at == TIMESTAMP

    assert sync_cli_transcript_into_state(state, transcripts_dir=tmp_path, last_stat=None) == (
        False,
        filtered_stat,
    )

    _write_transcript(
        tmp_path,
        CONVERSATION,
        "Terminal history",
        "[Current nostromo-hq view: tab=tickets]",
        "A real follow-up",
    )
    changed, _ = sync_cli_transcript_into_state(
        state, transcripts_dir=tmp_path, last_stat=filtered_stat
    )
    assert changed
    assert state.last_cli_transcript_msg_id == "step-2"
    assert [(msg.id, msg.origin) for msg in state.messages] == [
        ("web-1", "web"),
        ("cli-11111111-step-2", "terminal"),
    ]


def test_ide_switch_imports_turn_with_same_raw_id_as_previous_watermark(tmp_path: Path) -> None:
    _write_transcript(tmp_path, CONVERSATION, "First session")
    _write_transcript(tmp_path, OTHER_CONVERSATION, "Second session")
    state = UberAgentState()

    changed, first_stat = sync_ide_transcript_into_state(
        state, brain_dir=tmp_path, last_stat=None, preferred_conv_id=CONVERSATION
    )
    assert changed and first_stat is not None
    assert state.last_ide_synced_msg_id == "step-0"

    changed, second_stat = sync_ide_transcript_into_state(
        state, brain_dir=tmp_path, last_stat=first_stat, preferred_conv_id=OTHER_CONVERSATION
    )
    assert changed and second_stat is not None
    assert state.ide_linked_conversation_id == OTHER_CONVERSATION
    assert state.last_ide_synced_msg_id == "step-0"
    assert [(msg.id, msg.content) for msg in state.messages] == [
        ("ide-11111111-step-0", "First session"),
        ("ide-aaaaaaaa-step-0", "Second session"),
    ]
    assert sync_ide_transcript_into_state(
        state, brain_dir=tmp_path, last_stat=second_stat, preferred_conv_id=OTHER_CONVERSATION
    ) == (False, second_stat)


def test_handoff_attachment_only_turn_at_exact_utf8_separator_budget(tmp_path: Path) -> None:
    older = UberAgentMessage(id="old", role="assistant", content="Earlier", timestamp=TIMESTAMP)
    newest = UberAgentMessage(
        id="new",
        role="user",
        content=" \n",
        timestamp=TIMESTAMP,
        attachments=[
            UberAgentAttachment(
                filename="fixture.png",
                url="/fixture.png",
                original_name="画面🚀.png",
                media_type="image/png",
                size_bytes=1,
            )
        ],
    )
    state = UberAgentState(messages=[older, newest])
    older_block = "Assistant:\nEarlier"
    newest_block = "User:\n[Attachments: 画面🚀.png]"
    expected_body = f"{older_block}\n\n{newest_block}"
    full = build_uber_to_ide_handoff(state, uploads_dir=tmp_path)
    assert full.handoff_markdown.endswith(expected_body)
    header = full.handoff_markdown.removesuffix(expected_body)
    exact_budget = len(full.handoff_markdown.encode("utf-8"))

    exact = build_uber_to_ide_handoff(state, uploads_dir=tmp_path, max_bytes=exact_budget)
    assert exact.handoff_markdown == header + expected_body

    short = build_uber_to_ide_handoff(state, uploads_dir=tmp_path, max_bytes=exact_budget - 1)
    assert short.handoff_markdown == header + newest_block
    assert short.last_message_id == newest.id
