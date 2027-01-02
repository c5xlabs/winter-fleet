"""The port a runner holds a sentinel's seat through: take a conversation, keep it, start and close its wake, and give
it up. Every call after the take carries the lease version the take answered."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd, ConversationStop, RunnerCloseOutcome, RunnerEndCause
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability
from winter_fleet.runner.harness.json_value import JsonValue
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.node_steps.envelope import RotateBounds

__all__ = [
    "CloseReply",
    "HubAccess",
    "ISentinelHub",
    "NotesConflict",
    "OfferedWake",
    "SeatLost",
    "SeatNotes",
    "SentinelSession",
    "TakenConversation",
    "TurnsRefused",
    "WakeSubject",
]


class SeatLost(HubClientError):
    """The hub says this runner no longer holds the conversation, or its wake — terminal: the session stops, and
    nothing more is closed or ended."""


class InvocationRefused(HubClientError):
    """The hub will never take what this run cost: it does not know the conversation, it ended too long ago, or the hub
    is too old to count it."""


class TurnsRefused(HubClientError):
    """The hub will never take these turns: it does not know the conversation or their wake, or it ended too long
    ago."""


@domain_model
@dataclass(frozen=True)
class SentinelSession:
    """The definition's session settings, spelled and read as a graph node's are."""

    session_model: tuple[str, ...] = ()
    session_effort: str | None = None
    session_harnesses: tuple[str, ...] = ()
    session_compaction_window: str | None = None
    session_rotate: RotateBounds | None = None


@domain_model
@dataclass(frozen=True)
class HubAccess:
    """The conversation's own hub credential, held in memory alone."""

    token: str = field(repr=False)
    tenant_id: str
    hub_url: str


@domain_model
@dataclass(frozen=True)
class WakeSubject:
    """What the event is about."""

    kind: str
    id: str
    name: str | None = None


@domain_model
@dataclass(frozen=True)
class OfferedWake:
    """One wake handed over, with how many wait behind it at the seat."""

    wake_id: str
    kind: str
    summary: str
    queued_at: str
    queued_behind: int
    project_slug: str | None = None
    subject: WakeSubject | None = None


@domain_model
@dataclass(frozen=True)
class SeatNotes:
    """What the sentinel carried here from its earlier events: empty, at revision 0, when it kept nothing yet."""

    text: str = ""
    revision: int = 0


@domain_model
@dataclass(frozen=True)
class TakenConversation:
    """One conversation this runner now holds, with its seat's notes and its first wake. ``access`` is ``None``
    when the hub gave none."""

    conversation_id: str
    lease_version: int
    sentinel_name: str
    #: The seat's own project; ``None`` for a tenant sentinel's.
    project_id: str | None
    project_slug: str | None
    session: SentinelSession
    instructions: str
    wake: OfferedWake
    event_time_limit: timedelta
    access: HubAccess | None
    notes: SeatNotes = SeatNotes()


_STOPS: dict[ConversationStop, RunnerEndCause] = {
    ConversationStop.QUEUE_EMPTY: ConversationEnd.QUEUE_EMPTY,
    ConversationStop.PAUSED: ConversationEnd.PAUSED,
    ConversationStop.PERSON_LEFT: ConversationEnd.PERSON_LEFT,
    ConversationStop.SCOPE_CHANGED: ConversationEnd.SCOPE_CHANGED,
    ConversationStop.REMOVED: ConversationEnd.REMOVED,
}


@domain_model
@dataclass(frozen=True)
class NotesConflict:
    """A person corrected the seat's notes since the revision a close named: ``text`` at ``revision`` is theirs, and
    ``saved_text`` what the sentinel saved."""

    text: str
    revision: int
    saved_text: str


@domain_model
@dataclass(frozen=True)
class CloseReply:
    """What follows a closed wake: the conversation's ``next`` one, or why to ``stop``. With a ``notes_conflict`` the
    wake is still open, and is to be closed again."""

    next: OfferedWake | None = None
    stop: ConversationStop | Unrecognized | None = None
    notes_conflict: NotesConflict | None = None

    def ends_as(self) -> RunnerEndCause:
        """The cause a conversation ends with when the hub hands it nothing further: the hub's own reason to stop, or
        ``rotated`` for one this build does not know."""
        if isinstance(self.stop, ConversationStop):
            return _STOPS[self.stop]
        return ConversationEnd.ROTATED


@domain_model
@dataclass(frozen=True)
class Invocation:
    """What one run of a conversation's model used. ``cost_usd`` is what its harness billed and ``estimated_cost_usd``
    an estimate of the rest, each ``None`` when there is none."""

    invocation_id: str
    wake_id: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_create_tokens: int
    cost_usd: float | None
    estimated_cost_usd: float | None


class ISentinelHub(Protocol):
    """The seat's calls. Each raises :class:`SeatLost` once the seat is not this runner's, and
    :class:`~winter_fleet.runner.hub.client.HubClientError` when it got no answer. ``timeout`` bounds, in seconds, each
    phase of the one request. Sending a start, a close or an end again gets the first one's answer."""

    def take_sentinel(
        self, harnesses: Sequence[HarnessCapability], *, counted_free: bool
    ) -> TakenConversation | None: ...

    def renew_seat(self, conversation_id: str, version: int, *, timeout: float) -> datetime:
        """Keep the seat; answers when its lease now ends, by the hub's clock."""
        ...

    def start_wake(
        self, conversation_id: str, wake_id: str, version: int, *, session_id: str, at: datetime, timeout: float
    ) -> datetime:
        """The model first replied; answers when the wake must close, by the hub's clock."""
        ...

    def close_wake(
        self,
        conversation_id: str,
        wake_id: str,
        version: int,
        outcome: RunnerCloseOutcome,
        *,
        notes_revision: int | None,
        timeout: float,
    ) -> CloseReply:
        """Close the wake. What the sentinel saved in a finished one becomes the seat's notes, over ``notes_revision``,
        the last it was given; ``None`` drops what it saved."""
        ...

    def end_conversation(
        self, conversation_id: str, version: int, cause: RunnerEndCause, detail: str | None, *, timeout: float
    ) -> None: ...

    def ship_turns(
        self,
        conversation_id: str,
        version: int,
        from_seq: int,
        turns: Sequence[JsonValue],
        *,
        context_tokens: int | None,
        timeout: float,
    ) -> None:
        """Keep ``turns``, the first at place ``from_seq``. They are taken whatever the lease, and one sent again is
        kept once. Raises :class:`TurnsRefused` when sending them again is no use."""
        ...

    def record_invocation(self, conversation_id: str, version: int, invocation: Invocation, *, timeout: float) -> None:
        """Count ``invocation``. It is taken whatever the lease, and one sent again counts once. Raises
        :class:`InvocationRefused` when sending it again is no use."""
        ...
