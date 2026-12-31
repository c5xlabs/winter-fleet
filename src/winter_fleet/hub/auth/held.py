"""Compare a caller with the authority attached to existing work."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth import keys
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EVERY_VERB, TENANT, Agent, AutomationIdentity, Principal, Session, reach_of
from winter_fleet.hub.auth.run_as import MayNotRunAs, choice_refusal
from winter_fleet.hub.domain.accountability.model import (
    CADENCE,
    UNNAMED_PERSON,
    Subject,
    cadence_subject,
    chunk_subject,
)
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.tenancy import TenantId


@dataclass(frozen=True)
class HeldWork:
    tenant: TenantId
    service: AutomationIdentities
    members: TenantMembers
    accountable: AccountablePeople

    def person(self, user: str, *, transaction: LockedTransaction | None = None) -> Principal:
        if not self.accountable.signed_in and user == UNNAMED_PERSON:
            return Principal(user, Session(), None, EVERY_VERB, HUB_PERMISSIONS)
        return self.members.person(self.tenant, user, transaction=transaction)

    def chunk_refusal(
        self, by: Principal, chunk: Chunk, *, transaction: LockedTransaction | None = None
    ) -> MayNotRunAs | None:
        return self._refusal(
            by, chunk_subject(chunk.chunk_id), chunk.run_as, chunk.run_as_identity_id, transaction=transaction
        )

    def cadence_refusal(
        self, by: Principal, cadence: Cadence, *, transaction: LockedTransaction | None = None
    ) -> MayNotRunAs | None:
        subject = cadence_subject(cadence.cadence_id, cadence.slug)
        return self._refusal(by, subject, cadence.run_as, cadence.run_as_identity_id, transaction=transaction)

    def _current(self, by: Principal, transaction: LockedTransaction | None) -> Principal:
        # An agent keeps its issued visit grant. A person may lose reach while the
        # request waits for the tenant lock, and cannot exceed the credential used.
        if isinstance(by.via, Agent) or not self.accountable.signed_in:
            return by
        current = self.person(by.user_id, transaction=transaction)
        reach = by.reach.meet(current.reach)
        if key := by.access_key():
            bound = None
            role = None
            if isinstance(key.acts_as, keys.AsIdentity):
                identity = self.service.find(self.tenant, key.acts_as.identity_id, transaction=transaction)
                bound = reach_of((identity.grant,)) if identity else None
            else:
                role = self.service.role(self.tenant, key.acts_as.role_id, transaction=transaction)
            reach = keys.reach_of(key, reach, bound, role)
        return replace(by, reach=reach, hub_permissions=by.hub_permissions & current.hub_permissions)

    def _refusal(
        self,
        by: Principal,
        subject: Subject,
        kind: str,
        identity_id: str | None,
        *,
        transaction: LockedTransaction | None = None,
    ) -> MayNotRunAs | None:
        if kind == "builder":
            return None
        user = self.accountable.person_of(subject, transaction=transaction)
        if user in self.accountable.absent_since([user], transaction=transaction):
            return MayNotRunAs(Permission.FLEET_VIEW, TENANT)
        by = self._current(by, transaction)
        person = self.person(user, transaction=transaction)
        if kind == "person":
            return choice_refusal(by, "person", person)
        identity = self.service.find(self.tenant, identity_id, transaction=transaction) if identity_id else None
        if identity is None:
            return MayNotRunAs(Permission.FLEET_VIEW, TENANT)
        return choice_refusal(by, identity, person)

    def blocked_cadences(
        self, by: Principal, cadences: Sequence[Cadence], identities: Mapping[str, AutomationIdentity]
    ) -> set[str]:
        targets = [c for c in cadences if c.run_as != "builder"]
        refusals = self.cadence_refusals(by, targets, identities=identities)
        return {c.cadence_id for c, refusal in zip(targets, refusals, strict=True) if refusal}

    def cadence_refusals(
        self,
        by: Principal,
        targets: Sequence[Cadence],
        *,
        creating: frozenset[str] = frozenset(),
        transaction: LockedTransaction | None = None,
        identities: Mapping[str, AutomationIdentity] | None = None,
    ) -> list[MayNotRunAs | None]:
        """Judge non-builder choices in order. A stored and proposed choice can share one owner."""
        if not targets:
            return []
        stored = {c.cadence_id for c in targets} - creating
        owners = self.accountable.people_of(CADENCE, sorted(stored), transaction=transaction) if stored else {}
        owner = by.user_id if self.accountable.signed_in else UNNAMED_PERSON
        owners.update(dict.fromkeys(creating, owner))
        users = set(owners.values())
        absent = self.accountable.absent_since(list(users), transaction=transaction)
        people = (
            self.members.people(self.tenant, users, transaction=transaction)
            if self.accountable.signed_in
            else {user: self.person(user) for user in users}
        )
        current = self._current(by, transaction)
        if identities is None:
            identities = (
                self.service.identities(self.tenant, transaction=transaction)
                if any(c.run_as == "identity" for c in targets)
                else {}
            )
        refusals: list[MayNotRunAs | None] = []
        for cadence in targets:
            owner = owners[cadence.cadence_id]
            choice = "person" if cadence.run_as == "person" else identities.get(cadence.run_as_identity_id or "")
            if owner in absent or choice is None:
                refusals.append(MayNotRunAs(Permission.FLEET_VIEW, TENANT))
            else:
                refusals.append(choice_refusal(current, choice, people[owner]))
        return refusals
