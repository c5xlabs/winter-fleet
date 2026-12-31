"""The bodies of ``/api/fleet/sentinels``: how a runner takes a sentinel's seat, keeps it, is handed each wake once, and
gives the seat up. Every call after the first carries the lease ``version`` the take answered."""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field

from winter_fleet.foundation.sentinels import ConversationEnd, ConversationStop, WaitingReason, WakeOutcome
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.act import SubjectRef
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.graph import RotatePolicyView
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.runner import RunnerCapability
from winter_fleet.wire.vocabulary import OPEN


class SentinelTakeRequest(BaseModel):
    """Ask for one conversation. ``harnesses`` are the ones the runner can hold to a sentinel's tools, and
    ``counted_free`` is whether it has an agent free for an entry that counts."""

    harnesses: list[RunnerCapability] = []
    counted_free: bool = False


class LeaseVersion(BaseModel):
    """The lease the caller holds."""

    version: int


class SentinelStartedRequest(LeaseVersion):
    """The model first replied to the wake, in the harness's ``session_id``, ``at`` this instant on the runner."""

    session_id: str | None = None
    at: str | None = None


class SentinelClosedRequest(LeaseVersion):
    """The turn ended. ``outcome`` is ``finished``, or the limit that cut it short."""

    outcome: Literal[WakeOutcome.FINISHED, WakeOutcome.TIME_LIMIT, WakeOutcome.USAGE_LIMIT]


class SentinelEndRequest(LeaseVersion):
    """The runner gives the seat up. ``runner-lost`` is the hub's alone to say."""

    cause: Literal[
        ConversationEnd.QUEUE_EMPTY,
        ConversationEnd.ROTATED,
        ConversationEnd.HELD_BACK,
        ConversationEnd.PAUSED,
        ConversationEnd.PERSON_LEFT,
        ConversationEnd.TIME_LIMIT,
        ConversationEnd.USAGE_LIMIT,
        ConversationEnd.START_FAILED,
        ConversationEnd.RUNNER_STOPPED,
        ConversationEnd.SCOPE_CHANGED,
        ConversationEnd.REMOVED,
    ]
    detail: str | None = Field(default=None, max_length=2000)


class SentinelLeaseView(WireModel):
    """The seat's lease: the ``version`` each later call carries, and when it ends unless renewed."""

    version: int
    expires_at: str


class SentinelSeatRef(WireModel):
    """The sentinel a conversation is of, and its ``project``: ``null`` for a tenant sentinel's only seat."""

    id: str
    name: str
    project: ProjectRef | None = None


class NodeSessionConfig(WireModel):
    """The session's settings, spelled as a graph node's are."""

    session_name: str | None = None
    session_model: list[str] = []
    session_effort: str | None = None
    session_harnesses: list[str] = []
    session_rotate: RotatePolicyView | None = None
    session_compaction_window: str | None = None


class SentinelWake(WireModel):
    """The wake handed over. ``summary`` says what happened in one line, and ``queued_behind`` counts the wakes waiting
    after it at the seat."""

    wake_id: str
    kind: str
    project: ProjectRef | None = None
    subject: SubjectRef | None = None
    summary: str
    queued_at: str
    queued_behind: int


class SentinelHubAccess(WireModel):
    """The conversation's own hub credential."""

    token: str = Field(repr=False)
    tenant_id: str
    hub_url: str


class SentinelConversation(WireModel):
    """One conversation, held by the runner that took it. A runner launches nothing while ``hub_access`` is ``null``."""

    conversation_id: str
    lease: SentinelLeaseView
    sentinel: SentinelSeatRef
    session: NodeSessionConfig
    instructions: str
    wake: SentinelWake
    event_time_limit_seconds: int
    hub_access: SentinelHubAccess | None = None


class SentinelWaiting(WireModel):
    """A seat with a wake queued that the answer did not offer. ``sentinel`` is its name, and ``serves`` whether the
    calling runner serves it."""

    sentinel: str
    project: ProjectRef | None = None
    serves: bool
    reason: Annotated[WaitingReason | Unrecognized, OPEN]


class SentinelTakeResponse(WireModel):
    """The conversation taken, if any, and why every other seat with a wake queued is waiting."""

    conversation: SentinelConversation | None = None
    waiting: list[SentinelWaiting] = []


class SentinelRenewalResponse(WireModel):
    """When the lease now ends."""

    expires_at: str


class SentinelStartedResponse(WireModel):
    """The hub's instant by which the wake must close."""

    limit_at: str


class SentinelClosedResponse(WireModel):
    """The ``next`` wake of the same conversation, or why to ``stop``. Exactly one is set."""

    next: SentinelWake | None = None
    stop: Annotated[ConversationStop | Unrecognized | None, OPEN] = None


class LeaseLostProblem(ProblemDetails[Literal["urn:blizzard:problem:lease-lost"]]):
    """The calling runner no longer holds the sentinel; it stops the session."""


class ConversationNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:conversation-not-found"]]):
    """The calling runner never held a conversation of that id."""


class WakeNotInHandProblem(ProblemDetails[Literal["urn:blizzard:problem:wake-not-in-hand"]]):
    """The conversation does not hold the wake, or closes one that never started."""


LEASE_LOST: Final = "urn:blizzard:problem:lease-lost"


CONVERSATION_NOT_FOUND: Final = "urn:blizzard:problem:conversation-not-found"


WAKE_NOT_IN_HAND: Final = "urn:blizzard:problem:wake-not-in-hand"


SENTINEL_LEASE_PROBLEM_TYPES: frozenset[str] = frozenset({LEASE_LOST, CONVERSATION_NOT_FOUND, WAKE_NOT_IN_HAND})
