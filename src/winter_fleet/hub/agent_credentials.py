"""Resolve the person and identity behind a visit, or a sentinel's wake, without recomputing its authority."""

from dataclasses import dataclass

from winter_fleet.auth_core import Role
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.tokens import TokenHash
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.credential_reads import MachineCredentialReads
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EVERY_VERB, Agent, Sentinel, tenant_role
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.start_check import StepGrant
from winter_fleet.hub.tenancy import TenantId


@dataclass(frozen=True)
class AgentCredentials:
    reads: MachineCredentialReads
    clock: IClock
    flags: Flags
    identities: AutomationIdentities
    users: IReadUserRepository

    def live(self, token: str) -> bool:
        """Recheck the visit or the wake, and its credential, without rebuilding the stream's principal."""
        hashed, now = TokenHash(token).hex, self.clock.now()
        if self.reads.step_for_token_hash(hashed, now) is not None:
            return True
        return self.flags.on("sentinels") and self.reads.sentinel_for_token_hash(hashed, now) is not None

    def resolve(self, token: str) -> ResolvedIdentity | None:
        """The step, or the sentinel, ``token`` is the credential of now. Each kind answers only while its flag is
        on."""
        hashed, now = TokenHash(token).hex, self.clock.now()
        if self.flags.on("agent-access"):
            visit = self.reads.step_for_token_hash(hashed, now)
            if visit is not None:
                via = Agent(visit.chunk_id, visit.node_name, visit.epoch)
                return self._caller(visit.tenant, visit.grant, via)
        if self.flags.on("sentinels"):
            woken = self.reads.sentinel_for_token_hash(hashed, now)
            if woken is not None:
                return self._caller(woken.tenant, woken.grant, woken.via)
        return None

    def _caller(self, tenant: TenantId, grant: StepGrant, via: Agent | Sentinel) -> ResolvedIdentity | None:
        user = self.users.get(grant.user_id)
        identity = None
        role = Role.ADMIN if grant.reach == EVERY_VERB else Role.PENDING
        if grant.identity_id is not None:
            identity = self.identities.find(tenant, grant.identity_id)
            if identity is None:
                return None
            role = tenant_role((identity.grant,))
        return ResolvedIdentity(
            user_id=grant.user_id,
            username=user.username if user else grant.user_id,
            display_name=user.display_name if user else grant.user_id,
            tenant=tenant,
            role=role,
            permissions=grant.reach.tenant | grant.hub_permissions,
            hub_admin=grant.hub_permissions >= HUB_PERMISSIONS,
            reach=grant.reach,
            via=via,
            identity=identity,
        )
