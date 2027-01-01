"""``/api/fleet/sentinels``: a runner takes a sentinel's seat, keeps it, is handed each wake once, and gives it up.

Every call after the take carries the lease version it answered; ``409 lease-lost`` tells the runner to stop."""

from __future__ import annotations

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Response, status

from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.logging import get_logger
from winter_fleet.hub.api import node_steps, problems_sentinels
from winter_fleet.hub.api.auth import RunnerPrincipal, require_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import project_ref
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, ProjectId
from winter_fleet.hub.domain.runners.registration import RunnerCapability
from winter_fleet.hub.domain.sentinels.conversations import (
    ConversationMissing,
    Offer,
    SeatLost,
    TakeAnswer,
    Taken,
    WakeNotInHand,
)
from winter_fleet.hub.domain.sentinels.definition import SentinelDefinition
from winter_fleet.hub.domain.sentinels.holding import SentinelHolding
from winter_fleet.hub.domain.sentinels.taking import SentinelAsk, SentinelTaking
from winter_fleet.hub.domain.sentinels.wakes import Wake, WakeKind
from winter_fleet.wire.act import SubjectRef
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel_lease import (
    LeaseVersion,
    NodeSessionConfig,
    SentinelClosedRequest,
    SentinelClosedResponse,
    SentinelConversation,
    SentinelEndRequest,
    SentinelLeaseView,
    SentinelRenewalResponse,
    SentinelSeatRef,
    SentinelStartedRequest,
    SentinelStartedResponse,
    SentinelTakeRequest,
    SentinelTakeResponse,
    SentinelWaiting,
    SentinelWake,
)

_log = get_logger("winter_fleet.hub.sentinels")

router = APIRouter(
    prefix="/api/fleet/sentinels",
    tags=["fleet"],
    dependencies=[Depends(require_runner_principal), Depends(tenant_bound)],
)

_Caller = Annotated[RunnerPrincipal, Depends(require_runner_principal)]
_Projects = FromDishka[IReadProjectRepository]
type _Refs = Mapping[ProjectId, ProjectRef]

_HAPPENED = {
    WakeKind.PROPOSAL_RAISED: "A garden proposal was raised",
    WakeKind.CHUNK_AWAITING_PROMOTION: "A chunk is waiting to be promoted",
    WakeKind.CHUNK_ESCALATED: "A chunk was escalated",
    WakeKind.QUESTION_ASKED: "A question was asked",
    WakeKind.GATE_OPENED: "A gate was opened",
    WakeKind.CHUNK_DELIVERED: "A chunk was delivered",
    WakeKind.INTERVAL: "The sentinel's interval came round",
    WakeKind.BY_HAND: "A person woke the sentinel",
}


def _summary(wake: Wake) -> str:
    """What happened, in one line; a kind this build does not know is named as it is stored."""
    happened = _HAPPENED[wake.kind] if isinstance(wake.kind, WakeKind) else str(wake.kind)
    return happened if wake.subject is None else f"{happened}: {wake.subject.kind} {wake.subject.id}"


def _refs(projects: IReadProjectRepository, *named: ProjectId | None) -> _Refs:
    ids = sorted({each for each in named if each is not None})
    return {key: project_ref(found) for key, found in projects.get_many(ids).items()} if ids else {}


def _ref(refs: _Refs, project_id: ProjectId | None) -> ProjectRef | None:
    return None if project_id is None else refs.get(project_id)


def _wake(offer: Offer, refs: _Refs) -> SentinelWake:
    wake = offer.wake
    subject = wake.subject
    return SentinelWake(
        wake_id=wake.wake_id,
        kind=str(wake.kind),
        project=_ref(refs, wake.project_id),
        subject=None if subject is None else SubjectRef(kind=subject.kind, id=subject.id, name=subject.name),
        summary=_summary(wake),
        queued_at=iso_utc(wake.queued_at),
        queued_behind=offer.behind,
    )


def _session(definition: SentinelDefinition) -> NodeSessionConfig:
    session = definition.effective_session()
    return NodeSessionConfig(
        session_name=session.name,
        session_model=session.model,
        session_effort=session.effort,
        session_harnesses=session.harnesses,
        session_rotate=node_steps.rotate_view(session.rotate),
        session_compaction_window=session.compaction_window,
    )


def _conversation(taken: Taken, refs: _Refs) -> SentinelConversation:
    conversation, definition = taken.conversation, taken.definition
    seat = conversation.seat
    return SentinelConversation(
        conversation_id=conversation.conversation_id,
        lease=SentinelLeaseView(version=conversation.lease_version, expires_at=iso_utc(taken.expires_at)),
        sentinel=SentinelSeatRef(id=seat.sentinel_id, name=taken.name, project=_ref(refs, seat.project_id)),
        session=_session(definition),
        instructions=definition.instructions,
        wake=_wake(taken.offer, refs),
        event_time_limit_seconds=definition.effective_event_time_limit().minutes * 60,
        hub_access=None,
    )


def _answer(answer: TakeAnswer, projects: IReadProjectRepository) -> SentinelTakeResponse:
    taken = answer.taken
    named = [each.seat.project_id for each in answer.waiting]
    if taken is not None:
        named += [taken.conversation.seat.project_id, taken.offer.wake.project_id]
    refs = _refs(projects, *named)
    return SentinelTakeResponse(
        conversation=None if taken is None else _conversation(taken, refs),
        waiting=[
            SentinelWaiting(
                sentinel=each.name,
                project=_ref(refs, each.seat.project_id),
                serves=each.serves,
                reason=each.reason,
            )
            for each in answer.waiting
        ],
    )


@contextmanager
def _answering() -> Generator[None]:
    """Turn each reason a call is refused into its problem."""
    try:
        yield
    except ConversationMissing as exc:
        raise ProblemHTTPException(partial(problems_sentinels.conversation_not_found_problem, str(exc))) from exc
    except SeatLost as exc:
        raise ProblemHTTPException(partial(problems_sentinels.lease_lost_problem, str(exc))) from exc
    except WakeNotInHand as exc:
        raise ProblemHTTPException(partial(problems_sentinels.wake_not_in_hand_problem, str(exc))) from exc


@router.post("/take", response_model=SentinelTakeResponse, **flag_guard("sentinels", declared_problem=True))
@inject_sync
def take_sentinel(
    body: SentinelTakeRequest, caller: _Caller, service: FromDishka[SentinelTaking], projects: _Projects
) -> SentinelTakeResponse:
    """Ask for one conversation: the seat this runner may take whose first wake has waited longest, with that wake.
    Every other seat with a wake queued is answered with why it is waiting."""
    harnesses = tuple(
        RunnerCapability(
            harness_id=c.harness_id,
            version=c.version,
            tiers=tuple(c.tiers),
            supported_models=tuple(c.supported_models),
            default=c.default,
            available=c.available,
        )
        for c in body.harnesses
    )
    return _answer(service.take(SentinelAsk(caller.runner_id, harnesses, body.counted_free)), projects)


@router.post(
    "/conversations/{conversation_id}/renewals",
    response_model=SentinelRenewalResponse,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def renew_sentinel_lease(
    conversation_id: str, body: LeaseVersion, caller: _Caller, service: FromDishka[SentinelHolding]
) -> SentinelRenewalResponse:
    """Keep the seat for another 120 seconds."""
    with _answering():
        expires_at = service.renew(conversation_id, body.version, runner_id=caller.runner_id)
    return SentinelRenewalResponse(expires_at=iso_utc(expires_at))


@router.post(
    "/conversations/{conversation_id}/wakes/{wake_id}/started",
    response_model=SentinelStartedResponse,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def start_sentinel_wake(
    conversation_id: str,
    wake_id: str,
    body: SentinelStartedRequest,
    caller: _Caller,
    service: FromDishka[SentinelHolding],
) -> SentinelStartedResponse:
    """The model first replied to the wake. From here it is never offered again, and must close by `limit_at`."""
    with _answering():
        limit_at = service.started(conversation_id, wake_id, body.version, runner_id=caller.runner_id)
    _log.info(
        "sentinel wake started",
        conversation_id=conversation_id,
        wake_id=wake_id,
        session_id=body.session_id,
        replied_at=body.at,
    )
    return SentinelStartedResponse(limit_at=iso_utc(limit_at))


@router.post(
    "/conversations/{conversation_id}/wakes/{wake_id}/closed",
    response_model=SentinelClosedResponse,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def close_sentinel_wake(
    conversation_id: str,
    wake_id: str,
    body: SentinelClosedRequest,
    caller: _Caller,
    service: FromDishka[SentinelHolding],
    projects: _Projects,
) -> SentinelClosedResponse:
    """The turn ended. Answers the next wake for the same conversation, or why it stops."""
    with _answering():
        after = service.closed(conversation_id, wake_id, body.version, body.outcome, runner_id=caller.runner_id)
    if isinstance(after, Offer):
        return SentinelClosedResponse(next=_wake(after, _refs(projects, after.wake.project_id)))
    return SentinelClosedResponse(stop=after)


@router.post(
    "/conversations/{conversation_id}/end",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def end_sentinel_conversation(
    conversation_id: str, body: SentinelEndRequest, caller: _Caller, service: FromDishka[SentinelHolding]
) -> Response:
    """Give the seat up. A wake offered and never started goes back to its place in the queue."""
    with _answering():
        service.end(conversation_id, body.version, body.cause, body.detail, runner_id=caller.runner_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
