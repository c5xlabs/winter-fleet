"""Conversation rows as a launch writes them."""

from __future__ import annotations

from datetime import datetime

from winter_fleet.runner.sentinels.conversations import (
    IWriteConversationRepository,
    OpenedConversation,
    SessionProcess,
)


def open_conversation(
    conversations: IWriteConversationRepository,
    conversation_id: str,
    *,
    at: datetime,
    harness_id: str = "claude-code",
    session_id: str = "sess-conversation",
    process: SessionProcess | None = None,
    counts: bool = False,
) -> None:
    """Record one conversation opened at ``at``, and its session's process when there is one."""
    conversations.open_conversation(
        OpenedConversation(
            conversation_id=conversation_id,
            sentinel_name="watcher",
            project_slug="alpha",
            lease_version=1,
            counts=counts,
            harness_id=harness_id,
            session_id=session_id,
            secret_hash="0" * 64,
            wake_id="wk_1",
            wake_summary="Chunk ch_9 escalated",
            queued_behind=0,
        ),
        opened_at=at,
    )
    if process is not None:
        conversations.record_process(conversation_id, process)


def kept_turn(text: str, *, wake_id: str = "wk_1") -> str:
    """A turn as the runner keeps it to send."""
    return (
        f'{{"index": 0, "kind": "asst", "timestamp": null, "text": "{text}", "tool": null, "thinking_redacted": false,'
        ' "sidechain": null, "truncated": false,'
        f' "wake_id": "{wake_id}", "call_ids": []}}'
    )
