"""Decode the same key for tenant reads and pre-admission hash lookups."""

from typing import Any

from sqlalchemy import Row

from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, AsPerson, Ended
from winter_fleet.hub.auth.reach import TENANT, Project
from winter_fleet.hub.domain.projects.model import ProjectId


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
