"""The bodies of ``/api/fleet/sentinels``: how a runner takes a sentinel's seat, keeps it, is handed each wake once, and
gives the seat up. Every call after the first carries the lease ``version`` the take answered."""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, model_validator

from winter_fleet.foundation.sentinels import ConversationStop, RunnerCloseOutcome, RunnerEndCause, WaitingReason
from winter_fleet.foundation.surrogates import without_lone_surrogates
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.act import SubjectRef
from winter_fleet.wire.base import ADDED, WireModel
from winter_fleet.wire.graph import RotatePolicyView
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.runner import RunnerCapability
from winter_fleet.wire.sentinel_notes import SentinelNotesView
from winter_fleet.wire.transcript_segment import TurnSegmentView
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
    """The turn ended. ``outcome`` is ``finished``, or the limit that cut it short. ``notes_revision`` is the last
    revision of the seat's notes the conversation was given: what it saved takes their place, unless a person corrected
    them since. ``null`` drops what it saved and keeps them."""

    outcome: RunnerCloseOutcome
    notes_revision: int | None = Field(default=None, ge=0)


class SentinelEndRequest(LeaseVersion):
    """The runner gives the seat up."""

    cause: RunnerEndCause
    detail: str | None = Field(default=None, max_length=2000)


class SentinelTurn(TurnSegmentView):
    """One turn, of the wake ``wake_id``. ``call_ids`` are the calls it made through the hub's tool, and ``compaction``
    marks the turn holding the summary the harness put in place of a full context."""

    wake_id: str = Field(pattern=r"^wk_[0-9A-Za-z]{1,64}$")
    call_ids: list[str] = []
    compaction: bool = False

    @model_validator(mode="before")
    @classmethod
    def _storable(cls, value: object) -> object:
        """Half of a surrogate pair, which a cut can leave in a text, has no UTF-8 form and is replaced."""
        return without_lone_surrogates(value)


class SentinelTurnsRequest(LeaseVersion):
    """Turns of the conversation in order, the first at place ``from_seq``, counted from 0. ``context_tokens`` is how
    full its context is after the last. They are taken whatever the lease, so the last ones still arrive."""

    from_seq: int = Field(ge=0, le=1_000_000_000)
    turns: list[SentinelTurn]
    context_tokens: int | None = Field(default=None, ge=0, le=2_000_000_000)


class SentinelInvocationRequest(LeaseVersion):
    """One run of the model, over in the wake ``wake_id``. The runner mints ``invocation_id``, and sends the same one
    again when it got no answer. ``cost_usd`` is what the harness billed, and ``estimated_cost_usd`` an estimate of what
    it billed nothing for. It is taken whatever the lease, so that a run cut short still counts."""

    invocation_id: str = Field(pattern=r"^[0-9A-Za-z_.-]{1,128}$")
    wake_id: str = Field(pattern=r"^wk_[0-9A-Za-z]{1,64}$")
    model: str = Field(max_length=500)
    input_tokens: int = Field(ge=0, le=2_000_000_000)
    output_tokens: int = Field(ge=0, le=2_000_000_000)
    cache_read_tokens: int = Field(default=0, ge=0, le=2_000_000_000)
    cache_create_tokens: int = Field(default=0, ge=0, le=2_000_000_000)
    cost_usd: float | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)
    estimated_cost_usd: float | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)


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
    """The conversation's own hub credential. It works while a wake is started and not closed, to a minute past that
    wake's limit, and only while the runner holds the lease."""

    token: str = Field(repr=False)
    tenant_id: str
    hub_url: str


class SentinelConversation(WireModel):
    """One conversation, held by the runner that took it. A runner launches nothing while ``hub_access`` is ``null``.
    ``notes`` are the seat's, as the conversation opens."""

    conversation_id: str
    lease: SentinelLeaseView
    sentinel: SentinelSeatRef
    session: NodeSessionConfig
    instructions: str
    notes: Annotated[SentinelNotesView, ADDED] = SentinelNotesView()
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


class NotesConflictView(WireModel):
    """A person corrected the notes since the revision the close named: ``text`` at ``revision`` is theirs, and
    ``saved_text`` what the conversation saved."""

    text: str
    revision: int
    saved_text: str


class SentinelClosedResponse(WireModel):
    """The ``next`` wake of the same conversation, why to ``stop``, or a ``notes_conflict``, which leaves the wake open
    until it is closed again. Exactly one is set."""

    next: SentinelWake | None = None
    notes_conflict: Annotated[NotesConflictView | None, ADDED] = None
    stop: Annotated[ConversationStop | Unrecognized | None, OPEN] = None


class SentinelTurnsResponse(WireModel):
    """The first place the hub has no turn at: ship from there."""

    next_seq: int


class TurnsTooLateProblem(ProblemDetails[Literal["urn:blizzard:problem:turns-too-late"]]):
    """The conversation ended more than a day ago; the runner drops its turns."""


class InvocationTooLateProblem(ProblemDetails[Literal["urn:blizzard:problem:invocation-too-late"]]):
    """The conversation ended more than a day ago; the runner drops what it has left to say it spent."""


class LeaseLostProblem(ProblemDetails[Literal["urn:blizzard:problem:lease-lost"]]):
    """The calling runner no longer holds the sentinel; it stops the session."""


class ConversationNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:conversation-not-found"]]):
    """The calling runner never held a conversation of that id."""


class WakeNotInHandProblem(ProblemDetails[Literal["urn:blizzard:problem:wake-not-in-hand"]]):
    """The conversation does not have the wake, or closes one that never started."""


LEASE_LOST: Final = "urn:blizzard:problem:lease-lost"


CONVERSATION_NOT_FOUND: Final = "urn:blizzard:problem:conversation-not-found"


TURNS_TOO_LATE: Final = "urn:blizzard:problem:turns-too-late"


INVOCATION_TOO_LATE: Final = "urn:blizzard:problem:invocation-too-late"


WAKE_NOT_IN_HAND: Final = "urn:blizzard:problem:wake-not-in-hand"


SENTINEL_LEASE_PROBLEM_TYPES: frozenset[str] = frozenset(
    {LEASE_LOST, CONVERSATION_NOT_FOUND, TURNS_TOO_LATE, INVOCATION_TOO_LATE, WAKE_NOT_IN_HAND}
)
