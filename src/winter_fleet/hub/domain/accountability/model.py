"""An act: one thing a caller did that changed something, as the hub keeps it; and the person a record answers to.

A change records its act in its own transaction, so neither is ever there without the other. A request that changes
nothing records none."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.trace_ids import StepKey
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.auth.reach import Agent, Principal, Sentinel
from winter_fleet.hub.domain.projects.model import ProjectId

#: What a fact's own actor column holds for a runner that names no person.
UNNAMED_PERSON: Final = "operator"


class ViaKind(StrEnum):
    """How the caller of an act came."""

    AGENT = "agent"
    SENTINEL = "sentinel"
    SESSION = "session"
    KEY = "key"
    RUNNER = "runner"


@domain_model
@dataclass(frozen=True)
class RunnerActor:
    """A runner acting with its own credential, for the person signed in to its page when it names one."""

    runner_id: str
    runner_name: str
    #: The person's user id; ``None`` when the runner names nobody.
    user_id: str | None = None


#: Whoever a service records an act for: a signed-in caller, or a runner.
type Actor = Principal | RunnerActor


def person_of(actor: Actor) -> str:
    """What a fact's actor column records for ``actor``: the person's user id, or :data:`UNNAMED_PERSON`."""
    return UNNAMED_PERSON if actor.user_id is None else actor.user_id


def step_of(actor: Actor) -> StepKey | None:
    """The step ``actor`` acts from inside: its own visit for an agent, and none for anyone else."""
    if isinstance(actor, RunnerActor) or not isinstance(actor.via, Agent):
        return None
    return StepKey.attempt(actor.via.chunk_id, actor.via.epoch)


@domain_model
@dataclass(frozen=True)
class Subject:
    """The record an act changed, and its name as it was then — its id, for a record with no name of its own."""

    kind: str
    id: str
    name: str


#: ``Subject.kind`` of a chunk, of a cadence, and of a dependency, whose name is its prerequisite chunk's id.
CHUNK: Final = "chunk"
CADENCE: Final = "cadence"
DEPENDENCY: Final = "dependency"


def chunk_subject(chunk_id: str) -> Subject:
    """The chunk ``chunk_id`` as a fact's subject."""
    return Subject(CHUNK, chunk_id, chunk_id)


def cadence_subject(cadence_id: str, name: str) -> Subject:
    """The cadence ``cadence_id`` as a fact's subject, under its slug."""
    return Subject(CADENCE, cadence_id, name)


@domain_model
@dataclass(frozen=True)
class AnswersTo:
    """The person a mint gives its record to and why, with the act that did it when one was recorded."""

    user_id: str
    cause: AccountableCause
    act_id: str | None = None


@domain_model
@dataclass(frozen=True)
class Accountable:
    """The person ``subject`` answers to since ``set_at``. The newest per subject is in force."""

    subject: Subject
    user_id: str
    cause: AccountableCause | Unrecognized
    set_at: datetime


@domain_model
@dataclass(frozen=True)
class SentinelAct:
    """Where a sentinel's act came from. ``call_id`` names the call of its hub tool that made it, ``None`` when the
    request named none."""

    sentinel_id: str
    conversation_id: str
    call_id: str | None


@domain_model
@dataclass(frozen=True)
class Act:
    """One act. ``kind`` is ``<record>.<act>``. ``user_id`` is ``None`` when a runner acted and named nobody, and
    ``identity`` is the automation identity's id and its name as it was then. ``sentinel`` is set on a sentinel's
    alone. A ``verb`` or ``via`` a newer hub wrote
    reads as :class:`Unrecognized`."""

    act_id: str
    at: datetime
    kind: str
    verb: Permission | Unrecognized | None
    project_id: ProjectId | None
    subject: Subject
    chunk_id: str | None
    user_id: str | None
    identity: tuple[str, str] | None
    via: ViaKind | Unrecognized
    via_id: str | None
    via_name: str | None
    sentinel: SentinelAct | None = None


def fresh_act_id(at: datetime) -> str:
    """An id for an act done at ``at``, minted ahead of it when an earlier write of the unit names the act."""
    return Id.mint_at(IdPrefix.ACT, at).value


def act_by(
    actor: Actor,
    kind: str,
    verb: Permission | None,
    subject: Subject,
    *,
    project_id: ProjectId | None,
    chunk_id: str | None,
    at: datetime,
    act_id: str | None = None,
) -> Act:
    """The act of ``kind`` that ``actor`` did to ``subject`` at ``at``, under ``act_id`` or a fresh id."""
    identity = None
    sentinel = None
    if isinstance(actor, RunnerActor):
        via, via_id, via_name = ViaKind.RUNNER, actor.runner_id, actor.runner_name
    elif (key := actor.access_key()) is not None:
        via, via_id, via_name = ViaKind.KEY, key.key_id, key.name
        if actor.identity is not None:
            identity = (actor.identity.identity_id, actor.identity.name)
    elif isinstance(actor.via, Agent):
        via, via_id, via_name = ViaKind.AGENT, actor.via.chunk_id, actor.via.node_name
        if actor.identity is not None:
            identity = (actor.identity.identity_id, actor.identity.name)
    elif isinstance(actor.via, Sentinel):
        via, via_id, via_name = ViaKind.SENTINEL, actor.via.wake_id, actor.via.name
        sentinel = SentinelAct(actor.via.sentinel_id, actor.via.conversation_id, actor.via.call_id)
        if actor.identity is not None:
            identity = (actor.identity.identity_id, actor.identity.name)
    else:
        via, via_id, via_name = ViaKind.SESSION, None, None
    return Act(
        act_id=act_id if act_id is not None else fresh_act_id(at),
        at=at,
        kind=kind,
        verb=verb,
        project_id=project_id,
        subject=subject,
        chunk_id=chunk_id,
        user_id=actor.user_id,
        identity=identity,
        via=via,
        via_id=via_id,
        via_name=via_name,
        sentinel=sentinel,
    )


def chunk_act(
    actor: Actor,
    act: str,
    chunk_id: str,
    project_id: ProjectId | None,
    *,
    at: datetime,
    verb: Permission = Permission.CHUNK_CONTROL,
) -> Act:
    """``actor``'s ``chunk.<act>`` on ``chunk_id``."""
    subject = chunk_subject(chunk_id)
    return act_by(actor, f"chunk.{act}", verb, subject, project_id=project_id, chunk_id=chunk_id, at=at)
