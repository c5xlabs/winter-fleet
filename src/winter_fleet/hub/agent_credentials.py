"""Resolve the person and identity behind a visit without recomputing its authority."""

from dataclasses import dataclass

from winter_fleet.auth_core import Role
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.tokens import TokenHash
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.credential_reads import MachineCredentialReads
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EVERY_VERB, Agent, tenant_role
from winter_fleet.hub.auth.users import IReadUserRepository


@dataclass(frozen=True)
class AgentCredentials:
    reads: MachineCredentialReads
    clock: IClock
    flags: Flags
    identities: AutomationIdentities
    users: IReadUserRepository

    def live(self, token: str) -> bool:
        """Recheck the visit, route and credential without rebuilding the stream's principal."""
        return self.reads.step_for_token_hash(TokenHash(token).hex, self.clock.now()) is not None

    def resolve(self, token: str) -> ResolvedIdentity | None:
        if not self.flags.on("agent-access"):
            return None
        visit = self.reads.step_for_token_hash(TokenHash(token).hex, self.clock.now())
        if visit is None:
            return None
        grant = visit.grant
        user = self.users.get(grant.user_id)
        identity = None
        role = Role.ADMIN if grant.reach == EVERY_VERB else Role.PENDING
        if grant.identity_id is not None:
            identity = self.identities.find(visit.tenant, grant.identity_id)
            if identity is None:
                return None
            role = tenant_role((identity.grant,))
        return ResolvedIdentity(
            user_id=grant.user_id,
            username=user.username if user else grant.user_id,
            display_name=user.display_name if user else grant.user_id,
            tenant=visit.tenant,
            role=role,
            permissions=grant.reach.tenant | grant.hub_permissions,
            hub_admin=grant.hub_permissions >= HUB_PERMISSIONS,
            reach=grant.reach,
            via=Agent(visit.chunk_id, visit.node_name, visit.epoch),
            identity=identity,
        )
