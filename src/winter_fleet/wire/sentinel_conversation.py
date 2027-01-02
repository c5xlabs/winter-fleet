"""The bodies of the reads of sentinels' conversations."""

from __future__ import annotations

from typing import Annotated, Final, Literal

from winter_fleet.foundation.sentinels import ConversationEnd, WakeOutcome
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.act import ActView
from winter_fleet.wire.base import ADDED, WireModel
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel import WakeView
from winter_fleet.wire.transcript_segment import TurnSegmentView
from winter_fleet.wire.vocabulary import OPEN


class RunnerRef(WireModel):
    """A runner. ``name`` is ``null`` when the hub has none for it."""

    runner_id: str
    name: str | None = None


class ConversationWakeView(WakeView):
    """A wake a conversation was handed. ``outcome`` is how it closed, ``null`` until then, and ``acts`` what the
    sentinel did in it, oldest first."""

    started_at: str | None = None
    closed_at: str | None = None
    outcome: Annotated[WakeOutcome | Unrecognized | None, OPEN] = None
    acts: list[ActView] = []


class ConversationView(WireModel):
    """One conversation. ``project`` is its seat's, ``null`` for a tenant sentinel's only one. ``ended_at`` is ``null``
    while it runs. ``maybe_incomplete`` says its runner was lost, so its last turns may be missing. ``turns`` counts
    those kept, and ``context_tokens`` is how full its context was last said to be. ``compacted_at`` is when each turn
    that holds a compaction's summary was said. ``runner`` is ``null`` to a caller
    without ``fleet:view`` across the tenant."""

    conversation_id: str
    project: ProjectRef | None = None
    definition_version: int
    opened_at: str
    ended_at: str | None = None
    end_cause: Annotated[ConversationEnd | Unrecognized | None, OPEN] = None
    maybe_incomplete: bool = False
    wakes: list[ConversationWakeView] = []
    turns: int = 0
    context_tokens: int | None = None
    compacted_at: Annotated[list[str], ADDED] = []
    runner: RunnerRef | None = None


class ConversationTurnView(WireModel):
    """The turn at place ``seq``, in the wake ``wake_id``. ``call_ids`` are the calls it made through the hub's tool.
    ``turn`` is ``null`` when it was too large to keep. ``compaction`` marks the one holding a compaction's
    summary."""

    seq: int
    wake_id: str
    call_ids: list[str] = []
    turn: TurnSegmentView | None = None
    compaction: Annotated[bool, ADDED] = False


class ConversationReadView(WireModel):
    """A conversation, and its turns in order from the place asked for. ``next_seq`` is where the next read goes on
    from, ``null`` when no later turn is kept."""

    conversation: ConversationView
    turns: list[ConversationTurnView] = []
    next_seq: int | None = None


class SentinelConversationNotFoundProblem(
    ProblemDetails[Literal["urn:blizzard:problem:sentinel-conversation-not-found"]]
):
    """No conversation the caller reads has the id."""


SENTINEL_CONVERSATION_NOT_FOUND: Final = "urn:blizzard:problem:sentinel-conversation-not-found"


SENTINEL_CONVERSATION_PROBLEM_TYPES: frozenset[str] = frozenset({SENTINEL_CONVERSATION_NOT_FOUND})
