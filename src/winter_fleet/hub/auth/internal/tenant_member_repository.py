"""SQLAlchemy adapter for the tenant's member seam (package-private).

A unit's reads run on its own connection, through the identity repositories pinned to it, so a start is judged by the
memberships and grants its own transaction sees."""

from __future__ import annotations

from winter_fleet.hub.auth.internal.automation_repository import AutomationRepository
from winter_fleet.hub.auth.internal.grant_repository import GrantRepository
from winter_fleet.hub.auth.internal.hub_admin_repository import HubAdminRepository
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.reach import Reach, reach_of
from winter_fleet.hub.domain.accountability.ports import IReadMembers
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.store.borrowed import PinnedConnections
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for


class TenantMemberRepository:
    """One tenant's members, read in a unit of the tenant's or on the hub's own connections."""

    def __init__(self, store: ScopedConnections, hub: HubStoreConnections) -> None:
        self._store = store
        self._hub = hub

    def reach_of(self, user_id: str, *, transaction: LockedTransaction) -> Reach | None:
        pinned = PinnedConnections(connection_for(self._store, transaction), self._hub.errors)
        if MembershipRepository(pinned).role_in(self._store.scope.tenant, user_id) is None:
            return None
        return reach_of(GrantRepository(pinned.scoped(self._store.scope)).grants_of(user_id))

    def identity_reach(self, identity_id: str, *, transaction: LockedTransaction) -> Reach:
        pinned = PinnedConnections(connection_for(self._store, transaction), self._hub.errors)
        identities = AutomationRepository(pinned.scoped(self._store.scope)).directory().identities
        return reach_of([identities[identity_id].grant])

    def is_hub_admin(self, user_id: str, *, transaction: LockedTransaction) -> bool:
        pinned = PinnedConnections(connection_for(self._store, transaction), self._hub.errors)
        return HubAdminRepository(pinned).is_hub_admin(user_id)

    def member_ids(self) -> frozenset[str]:
        return frozenset(m.user_id for m in MembershipRepository(self._hub).members(self._store.scope.tenant))


_tenant_members_conform: type[IReadMembers] = TenantMemberRepository
