"""Resolve a bearer against the live key, its holder and the person's current ceiling."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth import keys
from winter_fleet.hub.auth.credential_reads import KeyTarget, MachineCredentialReads
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import IReadMembershipRepository
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import AutomationIdentity, Grant, Role, reach_of, tenant_role
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.tenancy import TenantId


class IKeyStanding(Protocol):
    def role(self, tenant: TenantId, role_id: str) -> Role | None: ...

    def identity(self, tenant: TenantId, identity_id: str) -> AutomationIdentity | None: ...


@domain_model
@dataclass(frozen=True)
class KeyPresentation:
    tenant: TenantId
    key: keys.AccessKey
    last_used_at: datetime | None
    identity: ResolvedIdentity | None


@dataclass(frozen=True)
class KeyAdmission:
    snapshot: Callable[[], AbstractContextManager["KeyReads"]]
    touch: Callable[[TenantId, str, datetime, datetime], None]
    clock: IClock

    def is_live_token(self, token: keys.KeyToken) -> bool:
        """Trace continuation needs only a live credential, not its holder's reach."""
        with self.snapshot() as reads:
            target = reads.credentials.access_key_for_token_hash(token.hash)
            return target is not None and self.live(target)

    def lookup(self, token: keys.KeyToken) -> KeyPresentation | None:
        with self.snapshot() as reads:
            target = reads.credentials.access_key_for_token_hash(token.hash)
            if target is None:
                return None
            identity = reads.resolve(target) if self.live(target) else None
            return KeyPresentation(target.tenant, target.key, target.last_used_at, identity)

    def live(self, target: KeyTarget) -> bool:
        return target.key.ended is None and target.key.expires_at > self.clock.now()

    def resolve(self, target: KeyPresentation) -> ResolvedIdentity | None:
        """Record use only after tenant checks, outside the admission snapshot."""
        if target.identity is None:
            return None
        now = self.clock.now()
        cutoff = now - timedelta(minutes=1)
        if target.last_used_at is None or target.last_used_at <= cutoff:
            self.touch(target.tenant, target.key.key_id, now, cutoff)
        return target.identity


@dataclass(frozen=True)
class KeyReads:
    credentials: MachineCredentialReads
    standing: IKeyStanding
    grants: IReadTenantGrants
    memberships: IReadMembershipRepository
    users: IReadUserRepository

    def resolve(self, target: KeyTarget) -> ResolvedIdentity | None:
        tenant, key = target.tenant, target.key
        user = self.users.get(key.user_id)
        if user is None or self.memberships.role_in(tenant, key.user_id) is None:
            return None
        person = reach_of(self.grants.grants_of(tenant, key.user_id))
        as_identity = None
        role = None
        grant = None
        if isinstance(key.acts_as, keys.AsIdentity):
            as_identity = self.standing.identity(tenant, key.acts_as.identity_id)
            if as_identity is not None:
                grant = as_identity.grant
        else:
            role = self.standing.role(tenant, key.acts_as.role_id)
            if role is not None:
                grant = Grant(key.user_id, key.acts_as.area, role)
        bound = reach_of([grant]) if grant else None
        reach = keys.reach_of(key, person, bound, role)
        return ResolvedIdentity(
            user_id=user.user_id,
            username=user.username,
            display_name=user.display_name,
            tenant=tenant,
            role=tenant_role([grant] if grant and reach == bound else []),
            permissions=reach.tenant,
            hub_admin=False,
            reach=reach,
            via=key,
            identity=as_identity,
        )
