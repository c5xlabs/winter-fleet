"""``/api/fleet/sentinels``: a runner takes a sentinel's seat, keeps it, is handed each wake once, and gives it up.

Every call after the take carries the lease version it answered; ``409 lease-lost`` tells the runner to stop.
Turns and what was spent are taken without the lease."""

from __future__ import annotations

from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Request, Response, status

from winter_fleet.foundation.instants import iso_instant, iso_utc
from winter_fleet.foundation.logging import get_logger
from winter_fleet.hub.api import node_steps, problems_sentinels
from winter_fleet.hub.api.auth import RunnerPrincipal, require_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.fleet import FleetRequest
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
from winter_fleet.hub.domain.sentinels.notes import NotesConflict
from winter_fleet.hub.domain.sentinels.spending import Invocation, InvocationTooLate, SentinelSpending
from winter_fleet.hub.domain.sentinels.taking import SentinelAsk, SentinelTaking
from winter_fleet.hub.domain.sentinels.turns import SentinelTurns, Turn, TurnCaps, TurnsTooLate
from winter_fleet.hub.domain.sentinels.wakes import Wake, WakeKind
from winter_fleet.wire.act import SubjectRef
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel_lease import (
    LeaseVersion,
    NodeSessionConfig,
    NotesConflictView,
    SentinelClosedRequest,
    SentinelClosedResponse,
    SentinelConversation,
    SentinelEndRequest,
    SentinelHubAccess,
    SentinelInvocationRequest,
    SentinelLeaseView,
    SentinelRenewalResponse,
    SentinelSeatRef,
    SentinelStartedRequest,
    SentinelStartedResponse,
    SentinelTakeRequest,
    SentinelTakeResponse,
    SentinelTurnsRequest,
    SentinelTurnsResponse,
    SentinelWaiting,
    SentinelWake,
)
from winter_fleet.wire.sentinel_notes import SentinelNotesView
from winter_fleet.wire.transcript_segment import TurnSegmentView

_log = get_logger("winter_fleet.hub.sentinels")

router = APIRouter(
    prefix="/api/fleet/sentinels",
    tags=["fleet"],
    dependencies=[Depends(require_runner_principal), Depends(tenant_bound)],
)

_Caller = Annotated[RunnerPrincipal, Depends(require_runner_principal)]
_Fleet = Annotated[FleetRequest, Depends(FleetRequest.of)]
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


def _conversation(taken: Taken, refs: _Refs, hub_access: SentinelHubAccess) -> SentinelConversation:
    conversation, definition = taken.conversation, taken.definition
    seat = conversation.seat
    return SentinelConversation(
        conversation_id=conversation.conversation_id,
        lease=SentinelLeaseView(version=conversation.lease_version, expires_at=iso_utc(taken.expires_at)),
        sentinel=SentinelSeatRef(id=seat.sentinel_id, name=taken.name, project=_ref(refs, seat.project_id)),
        session=_session(definition),
        instructions=definition.instructions,
        notes=SentinelNotesView(text=taken.notes[0], revision=taken.notes[1]),
        wake=_wake(taken.offer, refs),
        event_time_limit_seconds=definition.effective_event_time_limit().minutes * 60,
        hub_access=hub_access,
    )


def _answer(
    answer: TakeAnswer, projects: IReadProjectRepository, *, tenant_id: str, hub_url: str
) -> SentinelTakeResponse:
    taken = answer.taken
    named = [each.seat.project_id for each in answer.waiting]
    if taken is not None:
        named += [taken.conversation.seat.project_id, taken.offer.wake.project_id]
    refs = _refs(projects, *named)
    conversation = None
    if taken is not None:
        access = SentinelHubAccess(token=taken.token, tenant_id=tenant_id, hub_url=hub_url)
        conversation = _conversation(taken, refs, access)
    return SentinelTakeResponse(
        conversation=conversation,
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


@contextmanager
def _answering_turns() -> Generator[None]:
    """As :func:`_answering`, with the reason only turns are refused for."""
    with _answering():
        try:
            yield
        except TurnsTooLate as exc:
            raise ProblemHTTPException(partial(problems_sentinels.turns_too_late_problem, str(exc))) from exc


@contextmanager
def _answering_invocations() -> Generator[None]:
    """As :func:`_answering`, with the reason only what was spent is refused for."""
    with _answering():
        try:
            yield
        except InvocationTooLate as exc:
            raise ProblemHTTPException(partial(problems_sentinels.invocation_too_late_problem, str(exc))) from exc


@router.post("/take", response_model=SentinelTakeResponse, **flag_guard("sentinels", declared_problem=True))
@inject_sync
def take_sentinel(
    body: SentinelTakeRequest,
    request: Request,
    fleet: _Fleet,
    service: FromDishka[SentinelTaking],
    projects: _Projects,
) -> SentinelTakeResponse:
    """Ask for one conversation: the seat this runner may take whose first wake has waited longest, with that wake.
    Every other seat with a wake queued is answered with why it is waiting. `hub_access` holds the conversation's own
    token, answered this once."""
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
    answer = service.take(SentinelAsk(fleet.caller_id(), harnesses, body.counted_free))
    return _answer(answer, projects, tenant_id=fleet.scope.tenant, hub_url=str(request.base_url).rstrip("/"))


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
    """The turn ended. Answers the next wake for the same conversation, or why it stops. What was saved as notes becomes
    the seat's when it finished; `notes_conflict` answers a correction a person made meanwhile, and closes nothing."""
    with _answering():
        after = service.closed(
            conversation_id,
            wake_id,
            body.version,
            body.outcome,
            notes_revision=body.notes_revision,
            runner_id=caller.runner_id,
        )
    if isinstance(after, NotesConflict):
        standing = after.standing
        return SentinelClosedResponse(
            notes_conflict=NotesConflictView(text=standing.text, revision=standing.revision, saved_text=after.saved)
        )
    if isinstance(after, Offer):
        return SentinelClosedResponse(next=_wake(after, _refs(projects, after.wake.project_id)))
    return SentinelClosedResponse(stop=after)


def _words(turn: TurnSegmentView) -> Iterator[str]:
    """What was said in ``turn``, and in the subagent's conversation it carries, however deep."""
    yield turn.text
    if turn.sidechain is not None:
        for each in turn.sidechain.turns:
            yield from _words(each)


@router.post(
    "/conversations/{conversation_id}/turns",
    response_model=SentinelTurnsResponse,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def ship_sentinel_turns(
    conversation_id: str, body: SentinelTurnsRequest, fleet: _Fleet, service: FromDishka[SentinelTurns]
) -> SentinelTurnsResponse:
    """Keep turns of a conversation this runner holds, or held until a day ago. Each place keeps the first turn sent for
    it, so sending some again is safe. Turns of a wake the conversation does not have are refused, and none sent with
    them is kept."""
    caps = fleet.config.transcripts.transcript_caps()
    with _answering_turns():
        next_seq = service.ship(
            conversation_id,
            body.from_seq,
            [
                Turn(
                    wake_id=each.wake_id,
                    content=each.model_dump_json(exclude={"wake_id", "call_ids", "compaction"}),
                    text="\n".join(_words(each)),
                    call_ids=each.call_ids,
                    compaction=each.compaction,
                    at=iso_instant(each.timestamp),
                )
                for each in body.turns
            ],
            context_tokens=body.context_tokens,
            runner_id=fleet.caller_id(),
            caps=TurnCaps(caps.record_max_bytes, caps.runner_daily_rate_max_bytes),
        )
    return SentinelTurnsResponse(next_seq=next_seq)


@router.post(
    "/conversations/{conversation_id}/invocations",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    **flag_guard("sentinels", declared_problem=True),
)
@inject_sync
def record_sentinel_invocation(
    conversation_id: str, body: SentinelInvocationRequest, caller: _Caller, service: FromDishka[SentinelSpending]
) -> Response:
    """Keep what one run of the model used, in a conversation this runner holds, or held until a day ago. An id taken
    before keeps what it first was, so sending it again is safe."""
    invocation = Invocation(
        invocation_id=body.invocation_id,
        wake_id=body.wake_id,
        model=body.model,
        input_tokens=body.input_tokens,
        output_tokens=body.output_tokens,
        cache_read_tokens=body.cache_read_tokens,
        cache_create_tokens=body.cache_create_tokens,
        cost_usd=body.cost_usd,
        estimated_cost_usd=body.estimated_cost_usd,
    )
    with _answering_invocations():
        service.record(conversation_id, invocation, runner_id=caller.runner_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
