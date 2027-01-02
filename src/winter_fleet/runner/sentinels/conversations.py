"""The runner's own record of each sentinel conversation it holds, and its repository seam."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd

__all__ = [
    "HeldConversation",
    "IReadConversationRepository",
    "IWriteConversationRepository",
    "OpenedConversation",
    "SessionProcess",
]


@domain_model
@dataclass(frozen=True)
class SessionProcess:
    """A launched session's process identity, as a worker's is recorded."""

    pid: int
    pgid: int
    start_time: str


@domain_model
@dataclass(frozen=True)
class OpenedConversation:
    """A conversation as it is about to be launched."""

    conversation_id: str
    sentinel_name: str
    project_slug: str | None
    lease_version: int
    counts: bool
    harness_id: str
    session_id: str
    #: The tool server's secret, hashed; the secret itself is never stored.
    secret_hash: str
    wake_id: str
    wake_summary: str
    queued_behind: int


@domain_model
@dataclass(frozen=True)
class HeldConversation:
    """A conversation not yet settled with the hub. ``end_cause`` is set once it is over on this runner."""

    conversation_id: str
    lease_version: int
    harness_id: str
    session_id: str | None
    process: SessionProcess | None
    wake_id: str | None
    wake_started_at: datetime | None
    opened_at: datetime
    end_cause: ConversationEnd | None


class IReadConversationRepository(Protocol):
    """Read-only conversation queries."""

    def open_conversations(self) -> list[HeldConversation]:
        """Every conversation with no end recorded, oldest first — bounded by the seats this runner holds at once."""
        ...

    def recorded_ids(self) -> list[str]:
        """Every conversation retention still keeps, ended ones included; read once as a runner starts."""
        ...


class IWriteConversationRepository(IReadConversationRepository, Protocol):
    """Read-write conversation record — held by the driver, the restart recovery and retention."""

    def open_conversation(self, conversation: OpenedConversation, *, opened_at: datetime) -> None:
        """Record a conversation before anything of it exists on this host."""
        ...

    def record_process(self, conversation_id: str, process: SessionProcess) -> None:
        """Record the launched session's process, before its parent-death kill is disarmed."""
        ...

    def record_wake_started(self, conversation_id: str, *, started_at: datetime) -> None:
        """Record that the hub acknowledged the model's first reply to the wake in hand."""
        ...

    def record_stopped(self, conversation_id: str, cause: ConversationEnd) -> None:
        """Record why a conversation is over on this runner while its hub is still to be told."""
        ...

    def end_conversation(self, conversation_id: str, cause: ConversationEnd, *, ended_at: datetime) -> None:
        """Settle the conversation: its hub knows, or took the seat back. An ended one keeps its first end."""
        ...

    def prune_conversations(self, *, now: datetime) -> int:
        """Delete the conversations ended longer ago than the store's own window, and the buffered turns the hub no
        longer takes. An open conversation is kept whatever its age. Returns the rows pruned."""
        ...
