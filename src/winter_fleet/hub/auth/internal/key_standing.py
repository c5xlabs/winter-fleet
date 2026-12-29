"""Tenant-scoped reads and the conditional last-use write during admission."""

from datetime import datetime

from winter_fleet.hub.auth.internal.grant_repository import GrantRepository
from winter_fleet.hub.auth.reach import AutomationIdentity, Role
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.store.schema import access_keys, automation_identities
from winter_fleet.hub.tenancy import StoreScope, TenantId


class KeyStanding:
    def __init__(self, store: HubStoreConnections) -> None:
        self._store = store

    def role(self, tenant: TenantId, role_id: str) -> Role | None:
        return GrantRepository(self._store.scoped(StoreScope(tenant))).live().get(role_id)

    def identity(self, tenant: TenantId, identity_id: str) -> AutomationIdentity | None:
        store = self._store.scoped(StoreScope(tenant))
        c = automation_identities.c
        with store.read("key_identity") as conn:
            name = conn.execute(
                store.select(automation_identities, c.name).where(c.identity_id == identity_id, c.removed_at.is_(None))
            ).scalar_one_or_none()
        grants = GrantRepository(store).identity_grants(identity_id)
        return AutomationIdentity(identity_id, name, grants[0]) if name is not None and len(grants) == 1 else None

    def touch(self, tenant: TenantId, key_id: str, now: datetime, cutoff: datetime) -> None:
        store = self._store.scoped(StoreScope(tenant))
        c = access_keys.c
        with store.write("touch_access_key") as conn:
            conn.execute(
                store.update(access_keys)
                .where(c.key_id == key_id, c.ended_at.is_(None), c.last_used_at.is_(None) | (c.last_used_at <= cutoff))
                .values(last_used_at=now)
            )
