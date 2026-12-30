"""Compare a caller with the authority attached to existing work."""

from dataclasses import dataclass

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EVERY_VERB, TENANT, Principal, Session
from winter_fleet.hub.auth.run_as import MayNotRunAs, choice_refusal
from winter_fleet.hub.domain.accountability.model import Subject, cadence_subject, chunk_subject
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.tenancy import TenantId


@dataclass(frozen=True)
class HeldWork:
    tenant: TenantId
    service: AutomationIdentities
    members: TenantMembers
    accountable: AccountablePeople

    def chunk_refusal(self, by: Principal, chunk: Chunk) -> MayNotRunAs | None:
        return self._refusal(by, chunk_subject(chunk.chunk_id), chunk.run_as, chunk.run_as_identity_id)

    def cadence_refusal(self, by: Principal, cadence: Cadence) -> MayNotRunAs | None:
        subject = cadence_subject(cadence.cadence_id, cadence.slug)
        return self._refusal(by, subject, cadence.run_as, cadence.run_as_identity_id)

    def _refusal(self, by: Principal, subject: Subject, kind: str, identity_id: str | None) -> MayNotRunAs | None:
        if kind == "builder":
            return None
        user = self.accountable.person_of(subject)
        if user in self.accountable.absent_since([user]):
            return MayNotRunAs(Permission.FLEET_VIEW, TENANT)
        person = (
            self.members.person(self.tenant, user)
            if self.accountable.signed_in
            else Principal(user, Session(), None, EVERY_VERB, HUB_PERMISSIONS)
        )
        if kind == "person":
            return choice_refusal(by, "person", person)
        identity = self.service.find(self.tenant, identity_id) if identity_id else None
        if identity is None:
            return MayNotRunAs(Permission.FLEET_VIEW, TENANT)
        return choice_refusal(by, identity, person)
