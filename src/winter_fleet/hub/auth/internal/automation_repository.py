"""Automation holders and append-only grant facts, pinned to an identity transaction for changes."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func

from winter_fleet.hub.auth.automation import IdentityDirectory, IdentityUse
from winter_fleet.hub.auth.internal.grant_repository import GrantRepository
from winter_fleet.hub.auth.internal.role_repository import RoleRepository
from winter_fleet.hub.auth.reach import TENANT, AutomationIdentity, Grant, Project
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.identity_acts import identity_work
from winter_fleet.hub.store.scoped import ScopedConnections

_identities = s.automation_identities
_facts = s.grant_facts


class AutomationRepository:
    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def find(self, identity_id: str) -> AutomationIdentity | None:
        c = _identities.c
        with self._store.read("automation_identity") as conn:
            row = conn.execute(
                self._store.select(_identities, c.name, c.project_id).where(
                    c.identity_id == identity_id, c.removed_at.is_(None)
                )
            ).one_or_none()
        if row is None:
            return None
        area = TENANT if row.project_id is None else Project(ProjectId(row.project_id))
        for grant in GrantRepository(self._store).identity_grants(identity_id):
            if grant.area == area:
                return AutomationIdentity(identity_id, row.name, grant)
        return None

    def directory(self, at: datetime, projects: frozenset[ProjectId] | None = None) -> IdentityDirectory:
        directory = self.grant_directory(projects)
        for holder, kind, key, name in identity_work(self._store, set(directory.identities), at):
            directory.work.setdefault(holder, []).append(IdentityUse(kind, key, name))
        return directory

    def grant_directory(self, projects: frozenset[ProjectId] | None = None) -> IdentityDirectory:
        """Only grant metadata, without the work references needed to remove an identity."""
        catalogue = RoleRepository(self._store)
        roles = catalogue.live()
        identities: dict[str, AutomationIdentity] = {}
        with self._store.read("automation_identities") as conn:
            newest = (
                self._store.select(_facts, func.max(_facts.c.id))
                .where(_facts.c.holder_kind == "identity")
                .group_by(_facts.c.holder_id, _facts.c.project_id)
            )
            if projects is not None:
                newest = newest.where(_facts.c.project_id.in_(projects))
            holders = _identities.join(
                _facts,
                (_facts.c.holder_id == _identities.c.identity_id)
                & _facts.c.project_id.is_not_distinct_from(_identities.c.project_id),
            )
            live = (
                self._store.select(
                    holders, _identities.c.identity_id, _identities.c.name, _identities.c.project_id, _facts.c.role_id
                )
                .where(_identities.c.removed_at.is_(None), _facts.c.id.in_(newest), _facts.c.role_id.is_not(None))
                .order_by(_identities.c.name)
            )
            if projects is not None:
                live = live.where(_identities.c.project_id.in_(projects), _facts.c.project_id.in_(projects))
            for row in conn.execute(live):
                area = TENANT if row.project_id is None else Project(ProjectId(row.project_id))
                role = roles[row.role_id]
                identities[row.identity_id] = AutomationIdentity(
                    row.identity_id, row.name, Grant(row.identity_id, area, role)
                )
        return IdentityDirectory(identities, roles, catalogue.projects(projects), {})

    def save(
        self, old: AutomationIdentity | None, new: AutomationIdentity | None, user_id: str | None, at: datetime
    ) -> None:
        area = new.grant.area if new else None
        project_id = area.project_id if isinstance(area, Project) else None
        with self._store.write("save_automation_identity") as conn:
            if old is None:
                assert new is not None
                conn.execute(
                    self._store.insert(_identities).values(
                        identity_id=new.identity_id,
                        name=new.name,
                        project_id=project_id,
                        created_by=user_id,
                        created_at=at,
                    )
                )
            else:
                update = self._store.update(_identities).where(_identities.c.identity_id == old.identity_id)
                conn.execute(
                    update.values(removed_at=at) if new is None else update.values(name=new.name, project_id=project_id)
                )
                if new is None or old.grant.area != new.grant.area:
                    area = old.grant.area
                    conn.execute(
                        self._store.insert(_facts).values(
                            holder_kind="identity",
                            holder_id=old.identity_id,
                            project_id=area.project_id if isinstance(area, Project) else None,
                            role_id=None,
                            set_by=user_id,
                            set_at=at,
                        )
                    )
            if new is not None and (old is None or old.grant != new.grant):
                conn.execute(
                    self._store.insert(_facts).values(
                        holder_kind="identity",
                        holder_id=new.identity_id,
                        project_id=project_id,
                        role_id=new.grant.role.role_id,
                        set_by=user_id,
                        set_at=at,
                    )
                )
