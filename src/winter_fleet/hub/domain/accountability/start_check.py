"""The start check: whether the person a record answers to still belongs to the tenant when one of its steps starts.

A person who left is the only refusal; one who lost every verb is admitted with an empty reach. Built to log, the
check stops only starts that would grant hub access (``engineering:start-check-warns-first``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EVERY_VERB, Reach
from winter_fleet.hub.domain.accountability.model import CHUNK, Subject, chunk_subject
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.accountability.ports import IReadMembers
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction


class StartEnforcement(StrEnum):
    """What a start the check refuses does: goes ahead with a warning, or does not start."""

    LOG = "log"
    ENFORCE = "enforce"


@domain_model
@dataclass(frozen=True)
class Admitted:
    """``user_id`` belongs to the tenant; the step starts with ``reach``."""

    user_id: str
    reach: Reach


@domain_model
@dataclass(frozen=True)
class PersonLeft:
    """``user_id`` holds no membership in the tenant."""

    user_id: str


@domain_model
@dataclass(frozen=True)
class StepGrant:
    """Access for one visit. An identity can only narrow its person's permissions."""

    user_id: str
    identity_id: str | None
    reach: Reach
    hub_permissions: frozenset[Permission]

    @classmethod
    def as_identity(cls, person: Admitted, identity_id: str, reach: Reach) -> StepGrant:
        return cls(person.user_id, identity_id, person.reach.meet(reach), frozenset())


class StartCheck:
    """Judges a start by the person its subject answers to."""

    def __init__(self, *, people: AccountablePeople, members: IReadMembers, enforcement: StartEnforcement) -> None:
        self._people = people
        self._members = members
        self._enforcement = enforcement

    def enforces(self) -> bool:
        return self._enforcement is StartEnforcement.ENFORCE

    def judge(self, subject: Subject, *, transaction: LockedTransaction) -> Admitted | PersonLeft:
        """The verdict on starting a step of ``subject``, read inside ``transaction``. Every tenant write holds the
        tenant's lock, a removal's included, so the membership read here still stands when the unit commits."""
        user_id = self._people.person_of(subject, transaction=transaction)
        if not self._people.signed_in:
            return Admitted(user_id, EVERY_VERB)
        reach = self._members.reach_of(user_id, transaction=transaction)
        return PersonLeft(user_id) if reach is None else Admitted(user_id, reach)

    def grant(
        self, verdict: Admitted | PersonLeft | None, identity_id: str | None, *, transaction: LockedTransaction
    ) -> StepGrant | None:
        """Settle an acting step's access in the same unit as its membership check."""
        if not isinstance(verdict, Admitted):
            return None
        if identity_id is not None:
            reach = self._members.identity_reach(identity_id, transaction=transaction)
            return StepGrant.as_identity(verdict, identity_id, reach)
        admin = not self._people.signed_in or self._members.is_hub_admin(verdict.user_id, transaction=transaction)
        return StepGrant(verdict.user_id, None, verdict.reach, HUB_PERMISSIONS if admin else frozenset())

    def chunk_person_left(self, chunk_id: str, *, transaction: LockedTransaction) -> bool:
        """Whether the person accountable for this chunk has left at the locked start check."""
        return isinstance(self.judge(chunk_subject(chunk_id), transaction=transaction), PersonLeft)

    def withheld(self, subject_ids: Sequence[str], *, kind: str = CHUNK) -> frozenset[str]:
        """Those of ``subject_ids`` withheld from starting, their person having left; none while the check only logs."""
        if not self.enforces():
            return frozenset()
        return self.departed(subject_ids, kind=kind)

    def departed(self, subject_ids: Sequence[str], *, kind: str = CHUNK) -> frozenset[str]:
        """Subjects whose accountable person has left, independent of warning policy."""
        if not self._people.signed_in or not subject_ids:
            return frozenset()
        members = self._members.member_ids()
        people = self._people.people_of(kind, subject_ids)
        return frozenset(subject_id for subject_id, person in people.items() if person not in members)
