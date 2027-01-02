"""Reading sentinels' conversations: who may read which, and how one is shown.

A person reads a conversation where ``transcript:read`` counts in its whole area, the area it had rather than its
identity's now. A sentinel reads its own seat's within its identity's present area, whatever its role holds. Any other
answers as one that does not exist."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Query

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.hub.api import problems, problems_sentinels
from winter_fleet.hub.api.access import Access, RequestAccess, sentinel_itself
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.chunk_acts import act_views
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.narrowed import reads_of
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import narrowed_query_project, project_ref
from winter_fleet.hub.api.sentinels import wake_view
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import ALL_PROJECTS, AllProjects, Project, Sentinel
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.record import (
    ConversationReader,
    ConversationRecord,
    ConversationSight,
    KeptTurn,
    OwnConversations,
)
from winter_fleet.hub.domain.sentinels.service import SentinelReader
from winter_fleet.hub.domain.sentinels.wakes import Seat
from winter_fleet.hub.scopes.narrowed import INarrowedReadsOpener, NarrowedReads
from winter_fleet.wire.act import ActView
from winter_fleet.wire.sentinel_conversation import (
    ConversationReadView,
    ConversationTurnView,
    ConversationView,
    ConversationWakeView,
    RunnerRef,
)
from winter_fleet.wire.transcript_segment import TurnSegmentView

#: What names the sentinel itself on its own list. No sentinel has it as a name, since a name is a slug.
ITSELF = "~"

#: The largest place a turn may have.
LAST_SEQ = 2_000_000_000

router = APIRouter(
    prefix="/api/sentinels",
    tags=["sentinels"],
    dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)],
)
_Reader = Annotated[ResolvedIdentity, Depends(sentinel_itself(else_=Permission.TRANSCRIPT_READ))]


def _own(access: Access) -> OwnConversations | None:
    """The conversations the caller reads as the sentinel they are, or ``None`` for anyone else."""
    via, identity = access.identity.via, access.identity.identity
    if not isinstance(via, Sentinel) or identity is None:
        return None
    area = identity.grant.area
    return OwnConversations(
        Seat(via.sentinel_id, via.project_id), area.project_id if isinstance(area, Project) else None
    )


def _covered(access: Access, own: OwnConversations | None) -> AllProjects | frozenset[ProjectId]:
    """Every project a conversation the caller reads may lie in."""
    held = access.where(Permission.TRANSCRIPT_READ)
    if own is None or isinstance(held, AllProjects):
        return held
    return ALL_PROJECTS if own.project_id is None else held | {own.project_id}


@inject_sync
def conversation_reads(access: RequestAccess, opener: FromDishka[INarrowedReadsOpener]) -> NarrowedReads:
    """The request's reads of the projects whose conversations it may be shown."""
    return reads_of(_covered(access, _own(access)), access, opener)


setattr(conversation_reads, "__narrows__", Permission.TRANSCRIPT_READ)  # noqa: B010 — as `narrowed` marks its own


class ConversationPages:
    """Reads conversations as one caller may and shows them on the wire."""

    def __init__(
        self,
        access: Access,
        reader: ConversationReader,
        sentinels: SentinelReader,
        reads: NarrowedReads,
        users: IReadUserRepository,
    ) -> None:
        self._access = access
        self._reader = reader
        self._sentinels = sentinels
        self._reads = reads
        self._users = users
        self._sight = ConversationSight(access.project_limit(Permission.TRANSCRIPT_READ), _own(access))

    def listing(
        self, reference: str, *, project: str | None, search: str | None, cursor: str | None
    ) -> list[ConversationView]:
        sentinel_id = self._named(reference)
        project_id = narrowed_query_project(Permission.TRANSCRIPT_READ, self._access, self._reads, project)
        try:
            found = self._reader.listing(sentinel_id, self._sight, project_id=project_id, search=search, cursor=cursor)
        except MalformedCursor as exc:
            raise ProblemHTTPException(partial(problems.malformed_cursor_problem, exc)) from exc
        return self._views(found)

    def one(self, conversation_id: str, *, from_seq: int) -> ConversationReadView:
        found = self._reader.read(conversation_id, self._sight, from_seq=from_seq)
        if found is None:
            raise self._access.refusing(
                ProblemHTTPException(
                    partial(problems_sentinels.sentinel_conversation_not_found_problem, conversation_id)
                )
            )
        return ConversationReadView(
            conversation=self._views([found.record])[0],
            turns=[_turn(each) for each in found.turns],
            next_seq=found.next_seq,
        )

    def _named(self, reference: str) -> str:
        """The id of the sentinel ``reference`` names, or its ``404`` when the caller neither sees the sentinel nor
        reads any conversation of it."""
        own = self._sight.own
        if reference == ITSELF and own is not None:
            return own.seat.sentinel_id
        found = self._sentinels.find(reference, projects=None)
        if found is not None:
            itself = own is not None and own.seat.sentinel_id == found.sentinel_id
            if itself or found.seen_from(self._sight.projects):
                return found.sentinel_id
            if self._reader.reads_any(found.sentinel_id, self._sight):
                return found.sentinel_id
        raise self._access.refusing(
            ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, reference))
        )

    def _views(self, found: Sequence[ConversationRecord]) -> list[ConversationView]:
        if not found:
            return []
        projects = {each.project_id: project_ref(each) for each in self._reads.projects.list_all()}
        names = self._reads.runners.names_for(sorted({each.conversation.runner_id for each in found}))
        acts = self._acts([each.wake.wake_id for record in found for each in record.wakes])
        return [
            ConversationView(
                conversation_id=each.conversation.conversation_id,
                project=None
                if each.conversation.seat.project_id is None
                else projects.get(each.conversation.seat.project_id),
                definition_version=each.conversation.definition_version,
                opened_at=iso_utc(each.conversation.opened_at),
                ended_at=None if each.conversation.ended_at is None else iso_utc(each.conversation.ended_at),
                end_cause=each.conversation.end_cause,
                maybe_incomplete=each.conversation.end_cause is ConversationEnd.RUNNER_LOST,
                wakes=[
                    ConversationWakeView(
                        **dict(wake_view(one.wake, projects)),
                        started_at=None if one.started_at is None else iso_utc(one.started_at),
                        closed_at=None if one.closed_at is None else iso_utc(one.closed_at),
                        outcome=one.outcome,
                        acts=acts.get(one.wake.wake_id, []),
                    )
                    for one in each.wakes
                ],
                turns=each.turns,
                context_tokens=each.conversation.context_tokens,
                compacted_at=[iso_utc(at) for at in each.compacted_at],
                runner=RunnerRef(runner_id=each.conversation.runner_id, name=names.get(each.conversation.runner_id))
                if self._reads.tenant_view
                else None,
            )
            for each in found
        ]

    def _acts(self, wake_ids: Sequence[str]) -> dict[str, list[ActView]]:
        done = [act for acts in self._reads.acts.acts_of_wakes(wake_ids).values() for act in acts]
        shown: dict[str, list[ActView]] = {}
        for view in act_views(done, self._reads, self._users, self._reader):
            if view.wake_id is not None:
                shown.setdefault(view.wake_id, []).append(view)
        return shown


def _turn(kept: KeptTurn) -> ConversationTurnView:
    return ConversationTurnView(
        seq=kept.seq,
        wake_id=kept.wake_id,
        call_ids=list(kept.call_ids),
        turn=None if kept.content is None else TurnSegmentView.model_validate_json(kept.content),
        compaction=kept.compaction,
    )


@inject_sync
def _pages(
    access: RequestAccess,
    reader: FromDishka[ConversationReader],
    sentinels: FromDishka[SentinelReader],
    reads: Annotated[NarrowedReads, Depends(conversation_reads)],
    users: FromDishka[IReadUserRepository],
) -> ConversationPages:
    return ConversationPages(access, reader, sentinels, reads, users)


_Pages = Annotated[ConversationPages, Depends(_pages)]


@router.get("/{sentinel}/conversations", response_model=list[ConversationView], **flag_guard("sentinels"))
def list_sentinel_conversations(
    sentinel: str,
    _reader: _Reader,
    pages: _Pages,
    project: str | None = None,
    q: Annotated[str | None, Query(max_length=500)] = None,
    cursor: str | None = None,
) -> list[ConversationView]:
    """The sentinel's conversations the caller reads, the newest 50 first, the running one included. `q` keeps those
    with that text in some turn, in any case, and `project` those at that project's seat or woken from it. `cursor` is
    the id of the last conversation of the page before. A sentinel may name itself `~`."""
    return pages.listing(sentinel, project=project, search=q, cursor=cursor)


@router.get("/conversations/{conversation_id}", response_model=ConversationReadView, **flag_guard("sentinels"))
def get_sentinel_conversation(
    conversation_id: str,
    _reader: _Reader,
    pages: _Pages,
    from_seq: Annotated[int, Query(ge=0, le=LAST_SEQ)] = 0,
) -> ConversationReadView:
    """One conversation with its wakes, and its turns from place `from_seq` on."""
    return pages.one(conversation_id, from_seq=from_seq)
