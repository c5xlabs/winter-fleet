"""A sentinel's notes: what it carries from one event to the next, one text for each seat.

The sentinel itself reads and saves its own seat's, whatever its role holds; what it saves waits for its event to
finish. A person reads notes where ``transcript:read`` counts in the area those notes have, and corrects them with
``sentinel:edit`` and every verb the sentinel's identity holds."""

from __future__ import annotations

from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends

from winter_fleet.auth_core import Permission
from winter_fleet.hub.api import problems, problems_sentinels
from winter_fleet.hub.api.access import Access, RequestAccess, sentinel_itself
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import QueryProject
from winter_fleet.hub.api.sentinel_conversations import ITSELF
from winter_fleet.hub.auth.grants import VerbLacked
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import Sentinel as SentinelCaller
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.model import Sentinel, SentinelMissing
from winter_fleet.hub.domain.sentinels.notes import (
    Notes,
    NotesMoved,
    NoWakeInHand,
    SeatRefused,
    SentinelNotes,
    TextTooLong,
)
from winter_fleet.hub.domain.sentinels.service import SentinelAuthoring, SentinelReader
from winter_fleet.hub.domain.sentinels.wakes import Seat
from winter_fleet.wire.sentinel_notes import SentinelNotesRequest, SentinelNotesView

router = APIRouter(
    prefix="/api/sentinels",
    tags=["sentinels"],
    dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)],
)
_Reader = Annotated[ResolvedIdentity, Depends(sentinel_itself(else_=Permission.TRANSCRIPT_READ))]
_Writer = Annotated[ResolvedIdentity, Depends(sentinel_itself(else_=Permission.SENTINEL_EDIT))]


class NotesPages:
    """Finds whose notes a request names, and shows them as its caller may see them."""

    def __init__(self, access: Access, sentinels: SentinelReader, notes: SentinelNotes) -> None:
        self._access = access
        self._sentinels = sentinels
        self._notes = notes
        self._readable = access.project_limit(Permission.TRANSCRIPT_READ)

    def caller(self, reference: str, project_id: ProjectId | None) -> SentinelCaller | None:
        """The calling sentinel, when ``reference`` names it and ``project_id`` no other seat than its own."""
        via = self._access.identity.via
        if not isinstance(via, SentinelCaller) or project_id not in (None, via.project_id):
            return None
        return via if reference in (ITSELF, via.sentinel_id, via.name) else None

    def named(self, reference: str) -> Sentinel:
        found = self._sentinels.find(reference, projects=None)
        if found is None:
            raise self._missing(reference)
        return found

    def at(self, reference: str, project_id: ProjectId | None) -> SentinelNotesView:
        sentinel = self.named(reference)
        seat = Seat(sentinel.sentinel_id, project_id)
        standing = self._notes.standing(seat)
        if standing is not None and self._reads(standing):
            return SentinelNotesView(text=standing.text, revision=standing.revision)
        if not self.sees(sentinel):
            raise self._missing(reference)
        if standing is not None:
            raise self._access.refusing(
                ProblemHTTPException(partial(problems_sentinels.notes_not_found_problem, reference))
            )
        if not sentinel.sits_at(seat):
            detail = (
                "a project sentinel keeps notes for each project: name one"
                if project_id is None
                else "a tenant sentinel keeps one set of notes: name no project"
            )
            raise ProblemHTTPException(partial(problems_sentinels.notes_seat_refused_problem, detail))
        return SentinelNotesView()

    def sees(self, sentinel: Sentinel) -> bool:
        viewed = self._access.project_limit(Permission.FLEET_VIEW)
        return sentinel.seen_from(viewed) or sentinel.seen_from(self._readable)

    def readable(self, notes: Notes | None) -> SentinelNotesView | None:
        """``notes`` as a correction's refusal tells them; ``None`` when the caller may not read them."""
        if notes is None:
            return SentinelNotesView()
        return SentinelNotesView(text=notes.text, revision=notes.revision) if self._reads(notes) else None

    def _reads(self, notes: Notes) -> bool:
        return self._readable is None or notes.area_project_id in self._readable

    def _missing(self, reference: str) -> ProblemHTTPException:
        return self._access.refusing(
            ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, reference))
        )


@inject_sync
def _pages(
    access: RequestAccess, sentinels: FromDishka[SentinelReader], notes: FromDishka[SentinelNotes]
) -> NotesPages:
    return NotesPages(access, sentinels, notes)


_Pages = Annotated[NotesPages, Depends(_pages)]


@router.get("/{sentinel}/notes", response_model=SentinelNotesView, **flag_guard("sentinels"))
@inject_sync
def get_sentinel_notes(
    sentinel: str, _reader: _Reader, pages: _Pages, notes: FromDishka[SentinelNotes], project: QueryProject = None
) -> SentinelNotesView:
    """The notes of a tenant sentinel, or a project sentinel's of `project`, a seat it had before included. A sentinel
    may name itself `~`, and is given what it saved in the event it is working on once it saved any."""
    itself = pages.caller(sentinel, project)
    if itself is None:
        return pages.at(sentinel, project)
    text, revision = notes.own(itself)
    return SentinelNotesView(text=text, revision=revision)


@router.put("/{sentinel}/notes", response_model=SentinelNotesView, **flag_guard("sentinels"))
@inject_sync
def put_sentinel_notes(
    sentinel: str,
    body: SentinelNotesRequest,
    actor: _Writer,
    access: RequestAccess,
    pages: _Pages,
    notes: FromDishka[SentinelNotes],
    authoring: FromDishka[SentinelAuthoring],
    project: QueryProject = None,
) -> SentinelNotesView:
    """Replace the notes, at most 16 KiB. From the sentinel itself they are held until its event finishes, and dropped
    if it is cut short. A person's correction stands at once, while the notes are still at `revision`."""
    itself = pages.caller(sentinel, project)
    try:
        if itself is not None:
            notes.save(itself, body.text, by=actor.principal())
            text, revision = notes.own(itself)
            return SentinelNotesView(text=text, revision=revision)
        found = pages.named(sentinel)
        corrected = authoring.correct_notes(
            found.sentinel_id, body.text, project_id=project, revision=body.revision, by=actor.principal()
        )
    except TextTooLong as exc:
        raise ProblemHTTPException(partial(problems_sentinels.text_too_long_problem, exc)) from exc
    except NoWakeInHand as exc:
        raise ProblemHTTPException(problems.step_ended_problem) from exc
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except SentinelMissing as exc:
        raise ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, str(exc))) from exc
    except SeatRefused as exc:
        raise ProblemHTTPException(partial(problems_sentinels.notes_seat_refused_problem, str(exc))) from exc
    except NotesMoved as exc:
        standing = pages.readable(exc.standing)
        raise ProblemHTTPException(
            partial(problems_sentinels.notes_revision_conflict_problem, str(exc), standing)
        ) from exc
    return SentinelNotesView(text=corrected.text, revision=corrected.revision)
