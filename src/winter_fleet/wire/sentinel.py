"""Sentinel wire models — the bodies of ``/api/sentinels`` and of its refusals.

A definition itself travels as a YAML or JSON document, not as a model here."""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict

from winter_fleet.foundation.sentinels import SentinelLifetime, SentinelOutcome
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.act import IdentityRef, PersonRef, SubjectRef
from winter_fleet.wire.base import ADDED, WireModel
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.vocabulary import OPEN


class StandingView(WireModel):
    """Whether the sentinel takes its wakes. While ``paused``, ``cause`` says why, ``by`` who paused it, and ``at``
    when; otherwise each is ``null``. One paused by its own ``spend-limit`` has no ``by``, and ``spent_usd`` is what it
    had spent."""

    paused: bool
    cause: str | None = None
    by: PersonRef | None = None
    at: str | None = None
    spent_usd: Annotated[float | None, ADDED] = None


class WakeStepRef(WireModel):
    """The step that caused a wake: attempt ``epoch`` of a chunk."""

    chunk_id: str
    epoch: int


class WakeView(WireModel):
    """One wake. ``kind`` is the event's name, or ``by-hand``; ``project`` is where it happened, ``subject`` what it was
    about, and ``step`` the step that caused it, each ``null`` when there is none."""

    wake_id: str
    kind: str
    project: ProjectRef | None = None
    subject: SubjectRef | None = None
    step: WakeStepRef | None = None
    queued_at: str


class SeatView(WireModel):
    """Where one conversation runs at a time: a project, or ``null`` for a tenant sentinel's only seat. ``queue`` is
    the first 20 of the ``queued`` wakes waiting there, first in first."""

    project: ProjectRef | None = None
    queue: list[WakeView] = []
    queued: int = 0


class SentinelView(WireModel):
    """One sentinel. ``person`` is who it answers to, ``wake`` what wakes it, and ``editable`` whether the caller may
    change it. ``spent_last_day_usd`` is what it spent over the last 24 hours, billed and estimated, at every seat
    together, and ``spend_limit_usd`` how much it may in a day, ``null`` without a limit. A project sentinel's ``seats``
    are the projects it has been woken in. ``removed_at`` is set once it is removed."""

    sentinel_id: str
    name: str
    lifetime_scope: Annotated[SentinelLifetime | Unrecognized, OPEN]
    acts_as: IdentityRef
    person: PersonRef
    wake: list[str]
    standing: StandingView
    spent_last_day_usd: Annotated[float, ADDED] = 0.0
    spend_limit_usd: Annotated[float | None, ADDED] = None
    editable: bool
    seats: list[SeatView] = []
    removed_at: str | None = None


class SentinelDefineResponse(WireModel):
    """What giving a definition did, or on a dry run would do. ``sentinel`` is as it stands now: ``null`` when a dry
    run would create it."""

    outcome: Annotated[SentinelOutcome | Unrecognized, OPEN]
    sentinel: SentinelView | None = None


class SentinelWakeRequest(BaseModel):
    """A wake by hand. ``project``, an id or a slug, is required for a project sentinel unless ``again`` names one of
    its earlier wakes, whose project and subject the new one takes."""

    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    again: str | None = None


class DefinitionFaultView(WireModel):
    """One thing wrong with a definition, at the key ``path``."""

    path: str
    message: str


class DefinitionFaultsProblem(ProblemDetails[Literal["urn:blizzard:problem:definition-faults"]]):
    """The document defines no sentinel; nothing was written."""

    faults: list[DefinitionFaultView]


class SentinelNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:sentinel-not-found"]]):
    """No sentinel the caller sees has the id or name."""


class WakeNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:wake-not-found"]]):
    """The sentinel has no such wake the caller sees."""


class WakeRefusedProblem(ProblemDetails[Literal["urn:blizzard:problem:wake-refused"]]):
    """The sentinel cannot be woken as asked."""


DEFINITION_FAULTS: Final = "urn:blizzard:problem:definition-faults"


SENTINEL_NOT_FOUND: Final = "urn:blizzard:problem:sentinel-not-found"


WAKE_NOT_FOUND: Final = "urn:blizzard:problem:wake-not-found"


WAKE_REFUSED: Final = "urn:blizzard:problem:wake-refused"


SENTINEL_PROBLEM_TYPES: frozenset[str] = frozenset(
    {DEFINITION_FAULTS, SENTINEL_NOT_FOUND, WAKE_NOT_FOUND, WAKE_REFUSED}
)
