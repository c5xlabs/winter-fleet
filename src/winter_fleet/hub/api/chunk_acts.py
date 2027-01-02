"""The acts on a chunk — who did what to it, newest first."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Query

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.access import gate
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.locators import of_chunk
from winter_fleet.hub.api.narrowed import Viewed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.usernames import Usernames, username_of, usernames
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.model import DEPENDENCY, Act, ViaKind
from winter_fleet.hub.domain.kernel.pagination import DEFAULT_LIMIT, MAX_LIMIT, MalformedCursor
from winter_fleet.hub.domain.sentinels.record import ConversationReader
from winter_fleet.hub.scopes.narrowed import NarrowedReads
from winter_fleet.hub.tenancy import AllProjects
from winter_fleet.wire.act import ActPageView, ActView, IdentityRef, PersonRef, SubjectRef
from winter_fleet.wire.chunk import CHUNK_IN_ANOTHER_PROJECT

router = APIRouter(
    prefix="/api", tags=["chunks"], dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)]
)


@router.get(
    "/chunks/{chunk_id}/acts",
    response_model=ActPageView,
    dependencies=[Depends(gate(Permission.FLEET_VIEW, at=of_chunk))],
)
@inject_sync
def list_chunk_acts(
    chunk_id: str,
    reads: Viewed,
    users: FromDishka[IReadUserRepository],
    conversations: FromDishka[ConversationReader],
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> ActPageView:
    """Who did what to CHUNK, newest first, each person by their current username. ``cursor`` is a prior page's
    ``next_cursor``; 422 for one that names no act on CHUNK. 404 for an unknown chunk or one the caller cannot see. An
    act on something of a project the caller cannot see is left out, and a dependency on a chunk of one is named
    ``a chunk in another project``. A runner's name is shown only to a caller
    holding ``fleet:view`` across the tenant."""
    try:
        page = reads.acts.chunk_acts(chunk_id, cursor=cursor, limit=limit)
    except MalformedCursor as exc:
        raise ProblemHTTPException(partial(problems.malformed_cursor_problem, exc)) from exc
    return ActPageView(entries=act_views(page.acts, reads, users, conversations), next_cursor=page.next_cursor)


def act_views(
    acts: Sequence[Act], reads: NarrowedReads, users: IReadUserRepository, conversations: ConversationReader
) -> list[ActView]:
    """``acts`` as ``reads``' caller is shown them, a sentinel's with the turn of its conversation that did it. A
    dependency's name is its prerequisite's id, so one on a chunk they do not view is named
    :data:`~winter_fleet.wire.chunk.CHUNK_IN_ANOTHER_PROJECT` instead."""
    turns = conversations.turns_of(acts)
    people = usernames(users, [act.user_id for act in acts])
    names = {act.subject.name for act in acts if act.subject.kind == DEPENDENCY}
    if isinstance(reads.scope.projects, AllProjects):
        hidden: set[str] = set()
    else:
        # Not the chunks' records: a deleted chunk has none, and one of the caller's own keeps its id.
        hidden = names - reads.chunks.projects_of(sorted(names)).keys()
    return [
        _act_view(
            act,
            people,
            subject_name=CHUNK_IN_ANOTHER_PROJECT
            if act.subject.kind == DEPENDENCY and act.subject.name in hidden
            else act.subject.name,
            names_runners=reads.tenant_view,
            turn_seq=turns.get(act.act_id),
        )
        for act in acts
    ]


def _act_view(act: Act, people: Usernames, *, subject_name: str, names_runners: bool, turn_seq: int | None) -> ActView:
    return ActView(
        act_id=act.act_id,
        at=iso_utc(act.at),
        kind=act.kind,
        verb=act.verb,
        subject=SubjectRef(kind=act.subject.kind, id=act.subject.id, name=subject_name),
        person=None if act.user_id is None else PersonRef(user_id=act.user_id, name=username_of(people, act.user_id)),
        identity=None if act.identity is None else IdentityRef(identity_id=act.identity[0], name=act.identity[1]),
        via=str(act.via),
        via_name=act.via_name if act.via is not ViaKind.RUNNER or names_runners else None,
        key_id=act.via_id if act.via is ViaKind.KEY else None,
        wake_id=act.via_id if act.via is ViaKind.SENTINEL else None,
        conversation_id=None if act.sentinel is None else act.sentinel.conversation_id,
        call_id=None if act.sentinel is None else act.sentinel.call_id,
        turn_seq=turn_seq,
    )
