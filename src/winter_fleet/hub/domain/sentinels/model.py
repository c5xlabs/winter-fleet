"""A sentinel: a standing agent that acts as an automation identity and wakes on the fleet's events, and every reason
one is not defined, changed, or woken."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, cast

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import SentinelLifetime
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.auth.grants import may_act_as
from winter_fleet.hub.auth.reach import TENANT, Area, AutomationIdentity, Principal, Project
from winter_fleet.hub.domain.accountability.model import Subject
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.definition import DefinitionFault, SentinelDefinition
from winter_fleet.hub.domain.sentinels.wakes import Seat, SeatQueue, WakeKind

#: ``Subject.kind`` of a sentinel.
SENTINEL: Final = "sentinel"

#: The events a definition may list; every other wake is refused.
SERVED_EVENTS: Final = frozenset({WakeKind.PROPOSAL_RAISED})


class PauseCause(StrEnum):
    """Why a sentinel is paused."""

    OPERATOR = "operator"


@domain_model
@dataclass(frozen=True)
class Active:
    """The sentinel takes its wakes."""


@domain_model
@dataclass(frozen=True)
class Paused:
    """Wakes queue and none is taken, since ``at``. ``by`` is a user id."""

    cause: PauseCause | Unrecognized
    by: str
    at: datetime


type Standing = Active | Paused


@domain_model
@dataclass(frozen=True)
class ActsAs:
    """The identity a sentinel acts as, by its present name, and the project it is granted in: ``None`` across the
    tenant."""

    identity_id: str
    name: str
    project_id: ProjectId | None

    def area(self) -> Area:
        return TENANT if self.project_id is None else Project(self.project_id)


@domain_model
@dataclass(frozen=True)
class Sentinel:
    """``definition`` is version ``version``, the newest, and names the identity as it is named now."""

    sentinel_id: str
    definition: SentinelDefinition
    version: int
    standing: Standing
    acts_as: ActsAs
    removed_at: datetime | None = None

    def subject(self) -> Subject:
        return Subject(SENTINEL, self.sentinel_id, self.definition.name)

    def seen_from(self, projects: frozenset[ProjectId] | None) -> bool:
        """Whether someone who views ``projects`` (``None``: the whole tenant) sees it: they view its identity's
        whole area."""
        return projects is None or self.acts_as.project_id in projects

    def seat(self, project_id: ProjectId | None) -> Seat:
        """The seat a wake in ``project_id`` waits at."""
        per_project = self.definition.lifetime_scope == SentinelLifetime.PROJECT
        return Seat(self.sentinel_id, project_id if per_project else None)


@domain_model
@dataclass(frozen=True)
class SentinelListing:
    """A sentinel as someone who sees it is shown it: ``person`` is who it answers to, by user id, and ``identity``
    the live identity it acts as."""

    sentinel: Sentinel
    person: str
    seats: Sequence[SeatQueue]
    identity: AutomationIdentity | None

    def editable_by(self, actor: Principal) -> bool:
        return (
            self.sentinel.removed_at is None
            and self.identity is not None
            and actor.reach.allows(Permission.SENTINEL_EDIT, TENANT)
            and may_act_as(actor, self.identity)
        )


class SentinelMissing(LookupError):
    """No live sentinel has the id."""


class WakeMissing(LookupError):
    """The sentinel has no wake of that id the caller may see."""


class DefinitionRefused(Exception):
    """The document defines no sentinel; ``faults`` says why, each at its path."""

    def __init__(self, faults: Sequence[DefinitionFault]) -> None:
        super().__init__("; ".join(f"{fault.path}: {fault.message}" for fault in faults))
        self.faults = tuple(faults)


class DefinitionMoved(Exception):
    """The definition was changed since the version the save names."""

    def __init__(self, version: int) -> None:
        super().__init__(f"the definition is at version {version}")
        self.version = version


class WakeRefused(Exception):
    """The sentinel cannot be woken as asked."""


def unserved(doc: Mapping[str, object]) -> list[DefinitionFault]:
    """A fault for each key of ``doc`` asking for something not served yet: a wake outside :data:`SERVED_EVENTS`, an
    interval, or a spend limit. A value the parser refuses is left to it."""
    faults: list[DefinitionFault] = []
    listed = doc.get("wake")
    for index, item in enumerate(cast("list[object]", listed) if isinstance(listed, list) else []):
        if isinstance(item, dict) and "every" in item:
            faults.append(DefinitionFault(f"wake[{index}].every", "waking at an interval is not available yet"))
        elif isinstance(item, str) and item in _EVENT_NAMES - SERVED_EVENTS:
            faults.append(DefinitionFault(f"wake[{index}]", f"waking on {item} is not available yet"))
    if "spend_limit_usd_per_day" in doc:
        faults.append(DefinitionFault("spend_limit_usd_per_day", "a spend limit is not available yet"))
    return faults


_EVENT_NAMES = frozenset(WakeKind) - {WakeKind.INTERVAL, WakeKind.BY_HAND}
