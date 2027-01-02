"""The bodies of a sentinel's notes, and of their refusals."""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from winter_fleet.foundation.surrogates import without_lone_surrogates
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.problem import ProblemDetails


def _storable(value: object) -> object:
    """``value`` without what no store takes: NUL, and half of a surrogate pair."""
    cleaned = without_lone_surrogates(value)
    return cleaned.replace("\x00", "") if isinstance(cleaned, str) else cleaned


#: A text a sentinel writes, as it can be kept.
StorableText = Annotated[str, BeforeValidator(_storable)]


class SentinelNotesView(WireModel):
    """A seat's notes at ``revision``: empty, at revision 0, for a seat that never had any. To the sentinel itself,
    ``text`` is what it saved in the event it is working on, once it saved any."""

    text: str = ""
    revision: int = 0


class SentinelNotesRequest(BaseModel):
    """The notes as they are to be. ``revision`` is the one a person's correction is made over, 0 for a seat that has
    no notes; from the sentinel itself it is not read."""

    model_config = ConfigDict(extra="forbid")

    text: StorableText
    revision: int = Field(default=0, ge=0)


class NotesRevisionConflictProblem(ProblemDetails[Literal["urn:blizzard:problem:notes-revision-conflict"]]):
    """The notes moved past the revision the correction names. ``notes`` is as they stand, ``null`` to a caller who may
    not read them."""

    notes: SentinelNotesView | None


class NotesNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:notes-not-found"]]):
    """The seat has no notes the caller may read."""


class NotesSeatRefusedProblem(ProblemDetails[Literal["urn:blizzard:problem:notes-seat-refused"]]):
    """The sentinel keeps no notes at the seat named."""


class SentinelTextTooLongProblem(ProblemDetails[Literal["urn:blizzard:problem:sentinel-text-too-long"]]):
    """Notes or a report of ``size`` bytes, more than the ``limit``; nothing was kept."""

    size: int
    limit: int


NOTES_REVISION_CONFLICT: Final = "urn:blizzard:problem:notes-revision-conflict"


NOTES_NOT_FOUND: Final = "urn:blizzard:problem:notes-not-found"


NOTES_SEAT_REFUSED: Final = "urn:blizzard:problem:notes-seat-refused"


SENTINEL_TEXT_TOO_LONG: Final = "urn:blizzard:problem:sentinel-text-too-long"


SENTINEL_NOTES_PROBLEM_TYPES: frozenset[str] = frozenset(
    {NOTES_REVISION_CONFLICT, NOTES_NOT_FOUND, NOTES_SEAT_REFUSED, SENTINEL_TEXT_TOO_LONG}
)
