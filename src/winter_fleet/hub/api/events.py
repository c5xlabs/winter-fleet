"""The hub live-event stream — ``GET /api/events/stream`` (SSE), excluded from the OpenAPI schema.

A subscriber registers with its tenant's :class:`~winter_fleet.hub.events.broker.EventBroker`, replays
the buffered tail newer than its ``Last-Event-ID``, then streams live until it disconnects, its
tenant's broker is dropped, what its viewer reaches in the tenant changes, or its session logs out — ids
are monotonic, so an event caught in both is emitted once.
:class:`Cursor`/:class:`Stream` are the runner-shared machinery; only the reserved open-of-stream
comment names this daemon."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from hashlib import blake2s
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.clock import Deadline, IClock
from winter_fleet.foundation.event_log import EventLogSeverity
from winter_fleet.foundation.events.stream import Cursor, CursorRefused, Stream, StreamView, WholeView
from winter_fleet.foundation.instants import as_utc, iso_utc
from winter_fleet.foundation.roles import dto
from winter_fleet.hub.agent_credentials import AgentCredentials
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.access import Access, RequestAccess, anywhere, gate, request_access
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import (
    Members,
    PresentedSession,
    RequestTenant,
    in_tenant,
    presented_key,
    tenant_bound,
)
from winter_fleet.hub.api.chunk_acts import act_views
from winter_fleet.hub.api.locators import listed_projects
from winter_fleet.hub.api.narrowed import Viewed
from winter_fleet.hub.api.narrowed_view import NarrowedView
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import QueryProject, ViewedQueryProject
from winter_fleet.hub.api.resolution import shutdown_event
from winter_fleet.hub.api.usernames import Usernames, username_or_none, usernames
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.keys import AccessKey
from winter_fleet.hub.auth.memberships import IReadMembershipRepository
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import TENANT, AllProjects
from winter_fleet.hub.auth.service import AuthService
from winter_fleet.hub.auth.sessions import IReadSessionRepository
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.config import AUTH_MODE_NONE, HubConfig
from winter_fleet.hub.domain.accountability.model import ViaKind
from winter_fleet.hub.domain.accountability.ports import ActFilter, AgentActors, KnownActor
from winter_fleet.hub.domain.chunk.model import ActivityEntry, ActivityFeed, EventFeed, EventPosition, OperationalEvent
from winter_fleet.hub.domain.kernel.pagination import DEFAULT_LIMIT, MAX_LIMIT, MalformedCursor
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, ProjectId
from winter_fleet.hub.domain.runners.registration import IReadRunnerRegistry
from winter_fleet.hub.domain.sentinels.record import ConversationReader
from winter_fleet.hub.events.broker import EventBroker
from winter_fleet.hub.events.project_lens import ProjectLens
from winter_fleet.wire.act import ActView
from winter_fleet.wire.activity import ActivityResponse, ActivityView
from winter_fleet.wire.events import ActorView, EventsResponse, EventView

router = APIRouter(prefix="/api", tags=["meta"], dependencies=[Depends(tenant_bound)])

_VIEW = Depends(gate(Permission.FLEET_VIEW, at=anywhere))

RESERVED_COMMENT = ": blizzard hub event stream\n\n"
# The activity read is bounded below the hub's general list maximum: 200 is a real ceiling here.
FEED_MAX_LIMIT = 200


@dataclass(frozen=True)
class StreamReads:
    """The tenant's broker a stream subscribes to, the registry its project lens reads served runners from, and what
    its viewer may do now — ``None`` once their session or membership has ended. Without ``access_now`` the access its
    gate resolved stands: nothing can change it."""

    events: EventBroker
    registry: IReadRunnerRegistry
    access_now: Callable[[], Access | None] | None = None
    live: Callable[[], bool] | None = None
    deadline: Deadline | None = None

    async def frames(self, stream: Stream) -> AsyncIterator[bytes]:
        """Fence replay, live delivery and idle keepalives even without broker invalidations."""
        async with aclosing(stream.frames()) as frames:
            async for frame in frames:
                if self.live is not None and not await run_in_threadpool(self.live):
                    return
                yield frame


@inject_sync
def _streaming(
    request: Request,
    tenant: RequestTenant,
    events: FromDishka[EventBroker],
    registry: FromDishka[IReadRunnerRegistry],
    projects: FromDishka[IReadProjectRepository],
    memberships: FromDishka[IReadMembershipRepository],
    grants: FromDishka[IReadTenantGrants],
    sessions: FromDishka[IReadSessionRepository | None],
    agents: FromDishka[AgentCredentials | None],
    config: FromDishka[HubConfig],
    auth: FromDishka[AuthService | None],
) -> StreamReads:
    identity = tenant.identity
    presented = PresentedSession(request)
    token = presented.step_token()
    if token is not None:

        def step_access() -> Access | None:
            agent = agents.resolve(token) if agents is not None else None
            return None if agent is None else Access(agent, projects)

        return StreamReads(events, registry, step_access, lambda: agents is not None and agents.live(token))
    id_hash = presented.id_hash
    if config.auth.mode == AUTH_MODE_NONE or not isinstance(identity, ResolvedIdentity):
        return StreamReads(events, registry)

    if isinstance(identity.via, AccessKey):
        key = identity.via
        bearer = presented_key(request, auth, config)
        assert auth is not None and auth.keys is not None and bearer is not None
        keys = auth.keys

        def key_access() -> Access | None:
            current = keys.lookup(bearer)
            if current is None or current.identity is None or current.key.key_id != key.key_id:
                return None
            return Access(current.identity, projects)

        return StreamReads(events, registry, key_access, deadline=Deadline(keys.clock, key.expires_at))

    def access_now() -> Access | None:
        if sessions is None or id_hash is None or sessions.get_by_hash(id_hash) is None:
            return None
        held = Members(memberships, grants).grants_of_member(tenant.scope.tenant, identity.user_id)
        return None if held is None else Access(in_tenant(identity, tenant.scope.tenant, held), projects)

    return StreamReads(events, registry, access_now)


@router.get("/events/stream", include_in_schema=False, dependencies=[Depends(reject_runner_principal)])
async def events_stream(
    request: Request,
    streaming: Annotated[StreamReads, Depends(_streaming)],
    shutdown: Annotated[asyncio.Event, Depends(shutdown_event)],
    viewer: Annotated[ResolvedIdentity | None, _VIEW] = None,
    access: Annotated[Access | None, Depends(request_access)] = None,
    project: QueryProject = None,
) -> StreamingResponse:
    """Subscribe to the live event stream of the request's tenant, resuming from ``Last-Event-ID`` if
    present. The stream ends when the tenant's broker is dropped, when a change to the viewer's grants or
    membership in the tenant commits, or when the session it was opened under logs out. ``?project=`` sends only the
    frames :class:`ProjectLens` selects for that project, the replay tail's included. ``?from=latest`` skips the
    replay ring and sends only events published after the subscription registered; an unknown ``from`` value,
    or ``from=latest`` with ``?last_event_id=``, is a ``422``. Without ``fleet:view`` across the tenant, the
    stream is a :class:`NarrowedView` of the projects it counts in."""
    cursor = _cursor(request)
    if access is not None:
        listed_projects(access, Permission.FLEET_VIEW, project)

    async def settle() -> StreamView | None:
        if streaming.access_now is None:
            return await _stream_view(streaming.registry, access, project)
        now = await run_in_threadpool(streaming.access_now)
        return None if now is None else await _stream_view(streaming.registry, now, project)

    owner = viewer.user_id if viewer is not None else None
    key = viewer.via if viewer is not None and isinstance(viewer.via, AccessKey) else None
    session = PresentedSession(request).id_hash if viewer is not None and key is None else None
    acting_as = viewer.identity if viewer is not None else None
    stream = Stream(
        streaming.events,
        request,
        cursor,
        RESERVED_COMMENT,
        shutdown,
        settle=settle,
        owner=owner,
        session=session,
        identity=acting_as.identity_id if acting_as else None,
        key_id=key.key_id if key else None,
        deadline=streaming.deadline,
    )
    return StreamingResponse(streaming.frames(stream), media_type="text/event-stream")


def _cursor(request: Request) -> Cursor:
    try:
        return Cursor.of(request)
    except CursorRefused as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


async def _stream_lens(registry: IReadRunnerRegistry, project: ProjectId) -> ProjectLens:
    """The stream's lens for ``project``, its served-runner set read off the event loop, now and on each refresh."""

    async def serving() -> frozenset[str]:
        return await run_in_threadpool(registry.runners_serving, project)

    return ProjectLens(project, await serving(), serving)


async def _stream_view(
    registry: IReadRunnerRegistry, access: Access | None, project: ProjectId | None
) -> StreamView | None:
    """What a stream sends: every frame, or those ``?project=``'s :class:`ProjectLens` selects, when ``fleet:view``
    counts across the tenant; else a :class:`NarrowedView` of the projects it counts in, ``project`` alone when named;
    ``None`` when it counts in none of them. A stream opened with no gate resolved (no ``access``) reads the whole
    tenant."""
    where = access.where(Permission.FLEET_VIEW) if access is not None else AllProjects()
    if isinstance(where, AllProjects):
        return WholeView(None if project is None else (await _stream_lens(registry, project)).admits)
    shown = where if project is None else where & {project}
    return NarrowedView(shown) if shown else None


def _event_view(row: OperationalEvent, runner_names: Mapping[str, str]) -> EventView:
    return EventView(
        id=row.id,
        recorded_at=iso_utc(row.recorded_at),
        severity=row.severity,
        kind=row.kind,
        runner_id=row.runner_id,
        runner_name=runner_names.get(row.runner_id) if row.runner_id is not None else None,
        chunk_id=row.chunk_id,
        lease_id=row.lease_id,
        node_name=row.node_name,
        message=row.message,
        detail=row.detail,
    )


@dto
@dataclass(frozen=True)
class Events:
    rows: Sequence[OperationalEvent]
    #: The rows' runners' registered names, keyed by runner id.
    runner_names: Mapping[str, str]
    #: The cursor of the next page, ``None`` on the last one.
    next_cursor: str | None = None

    def response(self) -> EventsResponse:
        return EventsResponse(
            events=[_event_view(row, self.runner_names) for row in self.rows], next_cursor=self.next_cursor
        )


_ACTOR_SELECTORS = "agents, identity:<id>, key:<id>, sentinel:<id>"


def _actor_filter(
    actor: str, project: ProjectId | None, chunk_id: str | None, since: datetime | None, until: datetime | None
) -> ActFilter:
    window = ActFilter(project=project, chunk_id=chunk_id, since=since, until=until)
    match actor.split(":"):
        case ["agents"]:
            return replace(window, via=(ViaKind.AGENT, ViaKind.SENTINEL))
        case ["identity", identity_id] if identity_id:
            return replace(window, identity_id=identity_id)
        case ["key", key_id] if key_id:
            return replace(window, via=(ViaKind.KEY,), via_id=key_id)
        case ["sentinel", sentinel_id] if sentinel_id:
            return replace(window, sentinel_id=sentinel_id)
        case _:
            raise ProblemHTTPException(partial(problems.invalid_actor_selector_problem, _ACTOR_SELECTORS))


def _actor_view(actor: KnownActor) -> ActorView:
    if isinstance(actor, AgentActors):
        return ActorView(actor="agents", kind=ViaKind.AGENT, name="Agents")
    return ActorView(actor=f"{actor.kind}:{actor.actor_id}", kind=actor.kind, name=actor.name or actor.actor_id)


def _act_event(view: ActView, linked_chunk: str | None) -> EventView:
    # The feed's numeric id must fit a JavaScript integer. Pagination uses the full act id.
    event_id = int.from_bytes(blake2s(view.act_id.encode(), digest_size=7).digest()) >> 3
    return EventView(
        id=event_id,
        recorded_at=view.at,
        severity=EventLogSeverity.INFO,
        kind="act",
        chunk_id=linked_chunk,
        message=view.kind,
        act=view,
    )


@router.get("/events/actors", dependencies=[Depends(reject_runner_principal), _VIEW])
@inject_sync
def list_event_actors(reads: Viewed, project: ViewedQueryProject = None) -> list[ActorView]:
    """Actor filters with at least one act visible to this viewer."""
    return sorted(map(_actor_view, reads.acts.actors(project)), key=lambda choice: choice.actor)


@router.get(
    "/events",
    response_model=EventsResponse,
    dependencies=[Depends(reject_runner_principal), _VIEW],
)
@inject_sync
def list_events(
    reads: Viewed,
    access: RequestAccess,
    users: FromDishka[IReadUserRepository],
    conversations: FromDishka[ConversationReader],
    actor: Annotated[str | None, Query()] = None,
    severity: Annotated[EventLogSeverity | None, Query()] = None,
    runner_id: Annotated[str | None, Query()] = None,
    chunk_id: Annotated[str | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    project: ViewedQueryProject = None,
) -> EventsResponse:
    """One page of events, newest first. ``since`` is inclusive, ``until`` exclusive, and naive times mean UTC.
    Pass ``next_cursor`` as ``cursor`` for the next, older page. A ``runner_id`` requires tenant-wide ``fleet:view``.

    Without ``actor``, the event log and open escalations share the severity, runner, chunk, time, kind and project
    filters. ``kind`` matches exactly (``needs-human`` selects open escalations). A project includes its chunks,
    runners serving it for runner-only rows, and rows naming neither. Project-only viewers see only events naming
    chunks in their projects, without runner or detail, and with messages withheld when a runner wrote them or they
    could name a host, forge or credential.

    With ``actor=agents``, ``actor=identity:<id>``, ``actor=key:<id>`` or ``actor=sentinel:<id>``, the feed instead
    lists acts in the viewer's scope. ``agents`` takes the sentinels' acts with the agents'. An act done with a key is
    found under that key, never under ``agents``. Project filtering uses the act's
    project, even when the act names no chunk. ``chunk_id`` matches the changed chunk or, for other work, the agent's
    visible acting chunk. Acts have kind ``act``, severity ``info`` and no runner; incompatible filters return an empty
    page."""
    since_utc = as_utc(since) if since is not None else None
    until_utc = as_utc(until) if until is not None else None
    try:
        before = EventPosition.decode(cursor) if actor is None and cursor is not None else None
        if runner_id is not None:
            access.require(Permission.FLEET_VIEW, TENANT)
        if actor is not None:
            selection = _actor_filter(actor, project, chunk_id, since_utc, until_utc)
            incompatible = (
                runner_id is not None or kind not in (None, "act") or severity not in (None, EventLogSeverity.INFO)
            )
            if incompatible:
                if cursor is not None:
                    reads.acts.matching_acts(selection, cursor=cursor, limit=0)
                return EventsResponse()
            page = reads.acts.matching_acts(selection, cursor=cursor, limit=limit)
            return EventsResponse(
                events=[
                    _act_event(view, page.linked_chunks.get(view.act_id))
                    for view in act_views(page.acts, reads, users, conversations)
                ],
                next_cursor=page.next_cursor,
            )
    except MalformedCursor as exc:
        raise ProblemHTTPException(partial(problems.malformed_cursor_problem, exc)) from exc
    events = reads.feeds.list_events(
        severity=severity,
        runner_id=runner_id,
        chunk_id=chunk_id,
        since=since_utc,
        until=until_utc,
        kind=kind,
        before=before,
        limit=EventFeed.over_read(limit),
        lens=reads.feeds.lens(project),
    )
    # Escalations project as critical, runner-less events. Without a chunk filter, their
    # candidate scan is intentional: open-ness is derived by ChunkFacts and volume is low.
    escalations = (
        [
            e
            for e in reads.feeds.open_escalations(project=project, chunk_id=chunk_id)
            if e.matches(
                severity=severity,
                runner_id=runner_id,
                chunk_id=chunk_id,
                since=since_utc,
                until=until_utc,
                kind=kind,
                before=before,
            )
        ]
        if (severity is None or severity is EventLogSeverity.CRITICAL) and runner_id is None
        else []
    )
    feed = EventFeed.page(events, escalations, limit=limit)
    runner_names = reads.feeds.runner_names(row.runner_id for row in feed.rows)
    return Events(feed.rows, runner_names, feed.next_cursor).response()


def _activity_view(row: ActivityEntry, runner_names: Mapping[str, str], people: Usernames) -> ActivityView:
    return ActivityView(
        type=row.type,
        key=row.key,
        at=iso_utc(row.at),
        chunk_id=row.chunk_id,
        status=row.status,
        prev_status=row.prev_status,
        node=row.node,
        prev_node=row.prev_node,
        transition_from=row.transition_from,
        transition_to=row.transition_to,
        runner_id=row.runner_id,
        runner_name=runner_names.get(row.runner_id) if row.runner_id is not None else None,
        cause=row.cause,
        graph_id=row.graph_id,
        severity=row.severity,
        kind=row.kind,
        by=username_or_none(people, row.by),
        reason=row.reason,
    )


@dto
@dataclass(frozen=True)
class Activity:
    rows: Sequence[ActivityEntry]
    #: The rows' runners' registered names, keyed by runner id.
    runner_names: Mapping[str, str]
    #: Whoever the rows name as acting, by current username, keyed by user id.
    people: Usernames

    def response(self) -> ActivityResponse:
        return ActivityResponse(activity=[_activity_view(row, self.runner_names, self.people) for row in self.rows])


@router.get(
    "/activity",
    response_model=ActivityResponse,
    dependencies=[Depends(reject_runner_principal), _VIEW],
)
@inject_sync
def list_activity(
    reads: Viewed,
    clock: FromDishka[IClock],
    users: FromDishka[IReadUserRepository],
    since: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=FEED_MAX_LIMIT)] = DEFAULT_LIMIT,
    project: ViewedQueryProject = None,
) -> ActivityResponse:
    """The activity backfill — the three already-bounded per-source activity reads merged,
    sorted newest-first, and capped. ``project`` narrows each source as ``GET /api/events`` does: chunk facts
    to the project's chunks, a runner's pause facts to the runners serving it.

    ``since`` defaults to 24h before the server's current time. A tz-naive ``since`` is coerced to
    UTC so it never raises against the store's aware timestamps. Without ``fleet:view`` across the tenant, the
    feed holds only rows naming a chunk of a project it counts in, each without its runner."""
    since_utc = as_utc(since) if since is not None else clock.now() - timedelta(hours=24)
    lens = reads.feeds.lens(project)
    chunk_changed = reads.feeds.activity_facts_since(since_utc, limit=limit, project=project)
    activity = reads.feeds.activity_events_since(since_utc, limit=limit, lens=lens)
    runner_changed = reads.feeds.pauses_since(since_utc, limit=limit, lens=lens)
    rows = ActivityFeed.of(chunk_changed, activity, runner_changed, limit=limit).rows
    runner_names = reads.feeds.runner_names(row.runner_id for row in rows)
    return Activity(rows, runner_names, usernames(users, (row.by for row in rows))).response()
