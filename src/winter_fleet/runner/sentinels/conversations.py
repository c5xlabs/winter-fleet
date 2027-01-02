"""The runner's own record of each sentinel conversation it holds, and its repository seam."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.hub.sentinel_lease import Invocation

__all__ = [
    "BufferedInvocation",
    "BufferedTurns",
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
    #: How many turns were kept of it, sent or not.
    turns: int = 0


@domain_model
@dataclass(frozen=True)
class BufferedTurns:
    """The oldest turns of a conversation its hub has not taken, in order, the first at place ``from_seq``, each as the
    JSON it is sent as. ``context_tokens`` is set when they are the last ones kept."""

    lease_version: int
    from_seq: int
    turns: tuple[str, ...]
    context_tokens: int | None

    @property
    def last_seq(self) -> int:
        return self.from_seq + len(self.turns) - 1


@domain_model
@dataclass(frozen=True)
class BufferedInvocation:
    """The ``generation``-th run of a conversation's model, which its hub has not taken."""

    lease_version: int
    generation: int
    invocation: Invocation


class IReadConversationRepository(Protocol):
    """Read-only conversation queries."""

    def open_conversations(self) -> list[HeldConversation]:
        """Every conversation with no end recorded, oldest first — bounded by the seats this runner holds at once."""
        ...

    def recorded_ids(self) -> list[str]:
        """Every conversation retention still keeps, ended ones included; read once as a runner starts."""
        ...

    def counted_ids(self) -> list[str]:
        """The conversations whose session takes one of the runner's agents, until each is over on this runner."""
        ...

    def ids_to_send(self, *, after: str = "", limit: int) -> list[str]:
        """At most ``limit`` conversations with turns, or a run of the model, their hub has not taken, by id: those past
        ``after``, then the rest."""
        ...

    def invocations_to_send(self, conversation_id: str) -> list[BufferedInvocation]:
        """The runs its hub has not taken, oldest first. All are of the wake in hand, since none is taken up before
        those of the last were sent."""
        ...

    def turns_to_send(self, conversation_id: str, *, max_turns: int, max_bytes: int) -> BufferedTurns | None:
        """The oldest turns not yet taken, at most ``max_turns`` and, past the first, ``max_bytes`` in all."""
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

    def record_next_wake(self, conversation_id: str, wake_id: str, *, summary: str, queued_behind: int) -> None:
        """Record the wake handed over after the last one closed, not started yet."""
        ...

    def record_stopped(self, conversation_id: str, cause: ConversationEnd) -> None:
        """Record why a conversation is over on this runner while its hub is still to be told."""
        ...

    def keep_turns(
        self, conversation_id: str, from_seq: int, turns: Sequence[str], *, context_tokens: int | None
    ) -> None:
        """Keep an open conversation's next ``turns``, the first at place ``from_seq``, until its hub takes them, and
        count them, in one write."""
        ...

    def drop_turns(self, conversation_id: str, *, through: int | None = None) -> None:
        """Forget the turns up to place ``through``, which the hub took, or all of them."""
        ...

    def record_invocations_taken(self, conversation_id: str, *, through: int) -> None:
        """Record that the hub is owed no run up to generation ``through``. An ended conversation's are recorded too."""
        ...

    def end_conversation(self, conversation_id: str, cause: ConversationEnd, *, ended_at: datetime) -> None:
        """Settle the conversation: its hub knows, or took the seat back. An ended one keeps its first end."""
        ...

    def prune_conversations(self, *, now: datetime) -> int:
        """Delete the conversations ended longer ago than the store's own window, and the buffered turns the hub no
        longer takes. An open conversation is kept whatever its age. Returns the rows pruned."""
        ...
