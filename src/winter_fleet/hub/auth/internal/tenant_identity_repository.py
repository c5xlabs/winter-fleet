"""SQLAlchemy adapter for the identities a tenant's sentinels act as (package-private).

A unit's read runs on its own connection, so a sentinel is judged by the grants its own transaction sees."""

from __future__ import annotations

from collections.abc import Mapping

from winter_fleet.hub.auth.internal.automation_repository import AutomationRepository
from winter_fleet.hub.auth.internal.key_standing import KeyStanding
from winter_fleet.hub.auth.keys import AccessKey, AsIdentity
from winter_fleet.hub.auth.keys import reach_of as key_reach
from winter_fleet.hub.auth.reach import AutomationIdentity, Reach, reach_of
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.sentinels.ports import IReadSentinelIdentities
from winter_fleet.hub.store.borrowed import PinnedConnections
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in


class TenantIdentityRepository:
    """One tenant's live automation identities, and what a key acting as one or as a role reaches."""

    def __init__(self, store: ScopedConnections, hub: HubStoreConnections) -> None:
        self._store = store
        self._hub = hub

    def live(self, *, transaction: ReadTransaction | None = None) -> Mapping[str, AutomationIdentity]:
        with connection_in(self._store, transaction, "live_automation_identities") as conn:
            pinned = PinnedConnections(conn, self._hub.errors).scoped(self._store.scope)
            return AutomationRepository(pinned).grant_directory().identities

    def key_reach(self, key: AccessKey, person: Reach, *, transaction: LockedTransaction) -> Reach:
        standing = KeyStanding(PinnedConnections(connection_for(self._store, transaction), self._hub.errors))
        tenant = self._store.scope.tenant
        if isinstance(key.acts_as, AsIdentity):
            identity = standing.identity(tenant, key.acts_as.identity_id)
            return key_reach(key, person, None if identity is None else reach_of([identity.grant]), None)
        return key_reach(key, person, None, standing.role(tenant, key.acts_as.role_id))


_tenant_identities_conform: type[IReadSentinelIdentities] = TenantIdentityRepository
