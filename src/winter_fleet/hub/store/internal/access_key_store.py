"""Tenant access keys. Only issuance needs the token digest; reads return the grant and its lifetime."""

from typing import Any

from sqlalchemy import Row

from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, AsPerson, Ended
from winter_fleet.hub.auth.reach import TENANT, Project
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store.schema import access_keys
from winter_fleet.hub.store.scoped import ScopedConnections


def access_key_from_row(row: Row[Any]) -> AccessKey:
    area = TENANT if row.project_id is None else Project(ProjectId(row.project_id))
    return AccessKey(
        key_id=row.key_id,
        user_id=row.user_id,
        name=row.name,
        hint=row.hint,
        acts_as=AsPerson(row.role_id, area) if row.acts_as == "person" else AsIdentity(row.identity_id),
        created_at=row.created_at,
        expires_at=row.expires_at,
        ended=Ended(cause=row.ended_cause, by=row.ended_by, at=row.ended_at) if row.ended_at is not None else None,
    )


class AccessKeyStore:
    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def get(self, key_id: str) -> AccessKey | None:
        with self._store.read("read_access_key") as conn:
            row = conn.execute(self._store.select(access_keys).where(access_keys.c.key_id == key_id)).one_or_none()
        return access_key_from_row(row) if row is not None else None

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
