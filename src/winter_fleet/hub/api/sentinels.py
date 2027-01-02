"""Sentinel routes: define, change, pause, wake, and remove the tenant's standing agents, and read them.

A read opens to whoever holds ``fleet:view`` anywhere and shows the sentinels whose identity's whole area they view; any
other answers as one that does not exist. A change needs ``sentinel:edit`` across the tenant, and defining or editing
one also needs every verb its identity holds (:mod:`~winter_fleet.hub.domain.sentinels.service` judges it)."""

from __future__ import annotations

from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from functools import partial
from typing import Annotated, Any

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Header, Request, Response, status
from starlette.concurrency import run_in_threadpool

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.sentinels import SentinelLifetime
from winter_fleet.hub.api import problems, problems_sentinels
from winter_fleet.hub.api.access import Access, RequestAccess, anywhere, gate
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.narrowed import Viewed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import body_project, project_ref
from winter_fleet.hub.api.usernames import Usernames, username_of, usernames
from winter_fleet.hub.auth.grants import VerbLacked
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.documents import JSON_CODEC, YAML_CODEC, ConfigDecodeError, codec_for_media_type
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, Project, ProjectId
from winter_fleet.hub.domain.sentinels.definition import DefinitionFault, render
from winter_fleet.hub.domain.sentinels.model import (
    DefinitionMoved,
    DefinitionRefused,
    Paused,
    Sentinel,
    SentinelListing,
    SentinelMissing,
    Standing,
    WakeMissing,
    WakeRefused,
)
from winter_fleet.hub.domain.sentinels.service import Defined, SentinelAuthoring, SentinelReader
from winter_fleet.hub.domain.sentinels.wakes import Wake
from winter_fleet.hub.scopes.narrowed import NarrowedReads
from winter_fleet.wire.act import IdentityRef, PersonRef, SubjectRef
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel import (
    SeatView,
    SentinelDefineResponse,
    SentinelView,
    SentinelWakeRequest,
    StandingView,
    WakeStepRef,
    WakeView,
)

router = APIRouter(
    prefix="/api/sentinels",
    tags=["sentinels"],
    dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)],
)
_Viewer = Annotated[ResolvedIdentity, Depends(gate(Permission.FLEET_VIEW, at=anywhere))]
_Editor = Annotated[ResolvedIdentity, Depends(gate(Permission.SENTINEL_EDIT))]

_YAML = "application/yaml"
_DEFINITION_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            media_type: {"schema": {"type": "object", "additionalProperties": True}}
            for media_type in ("application/json", _YAML)
        },
    }
}
_DEFINITION_ANSWER: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {
        "description": "The definition as YAML, its version as the ETag.",
        "content": {_YAML: {"schema": {"type": "string"}}},
    }
}


class SentinelPages:
    """Reads sentinels as one caller sees them and shows them on the wire."""

    def __init__(
        self,
        access: Access,
        reader: SentinelReader,
        reads: NarrowedReads,
        users: IReadUserRepository,
    ) -> None:
        self._access = access
        self._reader = reader
        self._reads = reads
        self._users = users
        self.seen = access.project_limit(Permission.FLEET_VIEW)

    def named(self, reference: str) -> Sentinel:
        """The sentinel ``reference`` names, or its ``404``."""
        found = self._reader.find(reference, projects=self.seen)
        if found is None:
            raise self._not_found(reference)
        return found

    def everything(self) -> list[SentinelView]:
        return self._views(self._reader.listing(projects=self.seen))

    def one(self, sentinel_id: str) -> SentinelView:
        view = self.one_or_none(sentinel_id)
        if view is None:
            raise self._not_found(sentinel_id)
        return view

    def one_or_none(self, sentinel_id: str) -> SentinelView | None:
        found = self._reader.describe(sentinel_id, projects=self.seen)
        return None if found is None else self._views([found])[0]

    def wake(self, wake: Wake) -> WakeView:
        return wake_view(wake, self._refs())

    def _refs(self) -> dict[ProjectId, ProjectRef]:
        return _project_refs(self._reads.projects.list_all())

    def _views(self, listed: Sequence[SentinelListing]) -> list[SentinelView]:
        if not listed:
            return []
        standings = [each.sentinel.standing for each in listed]
        named = [each.person for each in listed] + [
            each.by for each in standings if isinstance(each, Paused) and each.by is not None
        ]
        people = usernames(self._users, named)
        projects = self._refs()
        actor = self._access.identity.principal()
        return [_view(each, people, projects, editable=each.editable_by(actor)) for each in listed]

    def _not_found(self, reference: str) -> ProblemHTTPException:
        return self._access.refusing(
            ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, reference))
        )


@inject_sync
def _pages(
    access: RequestAccess,
    reader: FromDishka[SentinelReader],
    reads: Viewed,
    users: FromDishka[IReadUserRepository],
) -> SentinelPages:
    return SentinelPages(access, reader, reads, users)


@inject_sync
def _authoring(service: FromDishka[SentinelAuthoring]) -> SentinelAuthoring:
    return service


_Pages = Annotated[SentinelPages, Depends(_pages)]
_Authoring = Annotated[SentinelAuthoring, Depends(_authoring)]


def _project_refs(projects: Iterable[Project]) -> dict[ProjectId, ProjectRef]:
    return {project.project_id: project_ref(project) for project in projects}


def _person(people: Usernames, user_id: str) -> PersonRef:
    return PersonRef(user_id=user_id, name=username_of(people, user_id))


def _standing(standing: Standing, people: Usernames) -> StandingView:
    if not isinstance(standing, Paused):
        return StandingView(paused=False)
    return StandingView(
        paused=True,
        cause=str(standing.cause),
        by=None if standing.by is None else _person(people, standing.by),
        at=iso_utc(standing.at),
        spent_usd=standing.spent_usd,
    )


def wake_view(wake: Wake, projects: Mapping[ProjectId, ProjectRef]) -> WakeView:
    subject, step = wake.subject, wake.step
    return WakeView(
        wake_id=wake.wake_id,
        kind=str(wake.kind),
        project=None if wake.project_id is None else projects.get(wake.project_id),
        subject=None if subject is None else SubjectRef(kind=subject.kind, id=subject.id, name=subject.name),
        step=None if step is None else WakeStepRef(chunk_id=step.chunk_id, epoch=step.epoch),
        queued_at=iso_utc(wake.queued_at),
    )


def _view(
    listed: SentinelListing, people: Usernames, projects: Mapping[ProjectId, ProjectRef], *, editable: bool
) -> SentinelView:
    sentinel = listed.sentinel
    definition = sentinel.definition
    return SentinelView(
        sentinel_id=sentinel.sentinel_id,
        name=definition.name,
        lifetime_scope=SentinelLifetime(definition.lifetime_scope),
        acts_as=IdentityRef(identity_id=sentinel.acts_as.identity_id, name=sentinel.acts_as.name),
        person=_person(people, listed.person),
        wake=[item if isinstance(item, str) else f"every {item.minutes}m" for item in definition.wake],
        standing=_standing(sentinel.standing, people),
        spent_last_day_usd=listed.spent_last_day_usd,
        spend_limit_usd=definition.spend_limit_usd_per_day,
        editable=editable,
        seats=[
            SeatView(
                project=None if each.seat.project_id is None else projects.get(each.seat.project_id),
                queue=[wake_view(wake, projects) for wake in each.waiting],
                queued=each.queued,
            )
            for each in listed.seats
        ],
        removed_at=None if sentinel.removed_at is None else iso_utc(sentinel.removed_at),
    )


@contextmanager
def _answering(access: Access) -> Generator[None]:
    """Turn each reason a change is refused into its problem."""
    try:
        yield
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except SentinelMissing as exc:
        raise ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, str(exc))) from exc
    except WakeMissing as exc:
        raise ProblemHTTPException(partial(problems_sentinels.wake_not_found_problem, str(exc))) from exc
    except WakeRefused as exc:
        raise ProblemHTTPException(partial(problems_sentinels.wake_refused_problem, str(exc))) from exc
    except DefinitionMoved as exc:
        raise ProblemHTTPException(partial(problems.revision_conflict_problem, str(exc))) from exc
    except DefinitionRefused as exc:
        raise ProblemHTTPException(partial(problems_sentinels.definition_faults_problem, exc.faults)) from exc


async def _definition(request: Request) -> Mapping[str, object]:
    """The body's document; ``415`` for anything but YAML or JSON, and ``422`` for one that does not parse."""
    content_type = request.headers.get("content-type")
    codec = codec_for_media_type(content_type or "")
    if codec not in (YAML_CODEC, JSON_CODEC):
        detail = f"unsupported content type {content_type!r}; send a YAML or JSON definition"
        raise ProblemHTTPException(partial(problems.config_media_type_unsupported_problem, detail))
    assert codec is not None
    try:
        return codec.decode(await request.body())
    except ConfigDecodeError as exc:
        fault = DefinitionFault("", str(exc))
        raise ProblemHTTPException(partial(problems_sentinels.definition_faults_problem, [fault])) from exc


def _defined(defined: Defined, pages: SentinelPages) -> SentinelDefineResponse:
    view = None if defined.sentinel_id is None else pages.one_or_none(defined.sentinel_id)
    return SentinelDefineResponse(outcome=defined.outcome, sentinel=view)


@router.get("", response_model=list[SentinelView], **flag_guard("sentinels"))
def list_sentinels(_viewer: _Viewer, pages: _Pages) -> list[SentinelView]:
    """The live sentinels the caller sees, by name."""
    return pages.everything()


@router.put("", response_model=SentinelDefineResponse, openapi_extra=_DEFINITION_BODY, **flag_guard("sentinels"))
async def define_sentinel(
    request: Request,
    actor: _Editor,
    access: RequestAccess,
    pages: _Pages,
    service: _Authoring,
    dry_run: bool = False,
) -> SentinelDefineResponse:
    """Create the sentinel a YAML or JSON definition names, its instructions inline, or update the live one of that
    name. A dry run judges the same and writes nothing."""
    document = await _definition(request)

    def define() -> SentinelDefineResponse:
        with _answering(access):
            return _defined(service.define(document, by=actor.principal(), dry_run=dry_run), pages)

    return await run_in_threadpool(define)


@router.get("/{sentinel}", response_model=SentinelView, **flag_guard("sentinels"))
def get_sentinel(sentinel: str, _viewer: _Viewer, pages: _Pages) -> SentinelView:
    """One sentinel, by id or name; a removed one by its id alone."""
    return pages.one(pages.named(sentinel).sentinel_id)


@router.get("/{sentinel}/definition", response_class=Response, **flag_guard("sentinels", responses=_DEFINITION_ANSWER))
def get_sentinel_definition(sentinel: str, _viewer: _Viewer, pages: _Pages) -> Response:
    """The definition as a YAML file that applies back unchanged, its version as the entity tag."""
    found = pages.named(sentinel)
    return Response(render(found.definition), media_type=_YAML, headers={"ETag": f'"{found.version}"'})


@router.put(
    "/{sentinel}/definition",
    response_model=SentinelDefineResponse,
    openapi_extra=_DEFINITION_BODY,
    **flag_guard("sentinels"),
)
async def save_sentinel_definition(
    sentinel: str,
    request: Request,
    if_match: Annotated[str, Header(alias="If-Match", pattern=r'^([0-9]+|"[0-9]+")$', max_length=20)],
    actor: _Editor,
    access: RequestAccess,
    pages: _Pages,
    service: _Authoring,
) -> SentinelDefineResponse:
    """Replace this sentinel's definition, its name included, while it is still at the version `If-Match` gives."""
    document = await _definition(request)

    def save() -> SentinelDefineResponse:
        sentinel_id = pages.named(sentinel).sentinel_id
        with _answering(access):
            version = int(if_match.strip('"'))
            return _defined(service.save(sentinel_id, document, version=version, by=actor.principal()), pages)

    return await run_in_threadpool(save)


@router.delete("/{sentinel}", status_code=status.HTTP_204_NO_CONTENT, response_model=None, **flag_guard("sentinels"))
def delete_sentinel(
    sentinel: str, actor: _Editor, access: RequestAccess, pages: _Pages, service: _Authoring
) -> Response:
    """Remove the sentinel and its queue, freeing its name and its identity."""
    sentinel_id = pages.named(sentinel).sentinel_id
    with _answering(access):
        service.remove(sentinel_id, by=actor.principal())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{sentinel}/pause", response_model=SentinelView, **flag_guard("sentinels"))
def pause_sentinel(
    sentinel: str, actor: _Editor, access: RequestAccess, pages: _Pages, service: _Authoring
) -> SentinelView:
    """Stop the sentinel taking wakes; they still queue."""
    sentinel_id = pages.named(sentinel).sentinel_id
    with _answering(access):
        service.pause(sentinel_id, by=actor.principal())
    return pages.one(sentinel_id)


@router.post("/{sentinel}/resume", response_model=SentinelView, **flag_guard("sentinels"))
def resume_sentinel(
    sentinel: str, actor: _Editor, access: RequestAccess, pages: _Pages, service: _Authoring
) -> SentinelView:
    """Let a paused sentinel take its wakes again."""
    sentinel_id = pages.named(sentinel).sentinel_id
    with _answering(access):
        service.resume(sentinel_id, by=actor.principal())
    return pages.one(sentinel_id)


@router.post("/{sentinel}/wakes", response_model=WakeView, **flag_guard("sentinels"))
@inject_sync
def wake_sentinel(
    sentinel: str,
    body: SentinelWakeRequest,
    actor: _Editor,
    access: RequestAccess,
    pages: _Pages,
    service: _Authoring,
    projects: FromDishka[IReadProjectRepository],
) -> WakeView:
    """Queue a wake by hand, behind those already waiting. `again` looks again at an earlier wake's subject."""
    sentinel_id = pages.named(sentinel).sentinel_id
    project_id = None if body.project is None else body_project(body.project, projects, access=access).project_id
    with _answering(access):
        wake = service.wake(sentinel_id, project_id=project_id, again=body.again, seen=pages.seen, by=actor.principal())
    return pages.wake(wake)
