"""Tenant access keys. Only issuance needs the token digest; reads return the grant and its lifetime."""

from datetime import datetime

from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, AsPerson, Ended
from winter_fleet.hub.auth.reach import Project
from winter_fleet.hub.store.internal.access_key_rows import access_key_from_row
from winter_fleet.hub.store.schema import access_keys, tenant_settings
from winter_fleet.hub.store.scoped import ScopedConnections


class AccessKeyStore:
    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def get(self, key_id: str) -> AccessKey | None:
        with self._store.read("read_access_key") as conn:
            row = conn.execute(self._store.select(access_keys).where(access_keys.c.key_id == key_id)).one_or_none()
        return access_key_from_row(row) if row is not None else None

    def limit(self) -> int:
        with self._store.read("key_lifetime") as conn:
            days = conn.execute(
                self._store.select(tenant_settings, tenant_settings.c.max_key_lifetime_days)
            ).scalar_one_or_none()
        return min(days or 365, 365)

    def recent(
        self, since: datetime, owner: str | None, key_id: str | None = None
    ) -> list[tuple[AccessKey, datetime | None]]:
        c = access_keys.c
        query = self._store.select(access_keys).where(
            c.expires_at >= since, c.ended_at.is_(None) | (c.ended_at >= since)
        )
        if owner is not None:
            query = query.where(c.user_id == owner)
        if key_id is not None:
            query = query.where(c.key_id == key_id)
        with self._store.read("recent_keys") as conn:
            return [
                (access_key_from_row(row), row.last_used_at)
                for row in conn.execute(query.order_by(c.created_at.desc(), c.key_id))
            ]

    def end(self, key_id: str, end: Ended) -> None:
        with self._store.write("end_access_key") as conn:
            conn.execute(
                self._store.update(access_keys)
                .where(access_keys.c.key_id == key_id)
                .values(ended_at=end.at, ended_by=end.by, ended_cause=end.cause)
            )

    def add(self, key: AccessKey, token_hash: str) -> None:
        grant = key.acts_as
        area = grant.area if isinstance(grant, AsPerson) else None
        with self._store.write("add_access_key") as conn:
            conn.execute(
                self._store.insert(access_keys).values(
                    key_id=key.key_id,
                    user_id=key.user_id,
                    name=key.name,
                    hint=key.hint,
                    token_hash=token_hash,
                    acts_as="person" if isinstance(grant, AsPerson) else "identity",
                    role_id=grant.role_id if isinstance(grant, AsPerson) else None,
                    project_id=area.project_id if isinstance(area, Project) else None,
                    identity_id=grant.identity_id if isinstance(grant, AsIdentity) else None,
                    created_at=key.created_at,
                    expires_at=key.expires_at,
                    ended_at=key.ended.at if key.ended else None,
                    ended_by=key.ended.by if key.ended else None,
                    ended_cause=key.ended.cause if key.ended else None,
                )
            )
