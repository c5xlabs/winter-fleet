"""Automation holders and append-only grant facts, pinned to an identity transaction."""

from __future__ import annotations

from sqlalchemy import func

from winter_fleet.hub.auth.automation import IdentityDirectory
from winter_fleet.hub.auth.internal.role_repository import RoleRepository
from winter_fleet.hub.auth.reach import TENANT, AutomationIdentity, Grant, Project
from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.identity_acts import record_identity_act
from winter_fleet.hub.store.scoped import ScopedConnections

_identities = s.automation_identities
_facts = s.grant_facts


class AutomationRepository:
    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def directory(self) -> IdentityDirectory:
        catalogue = RoleRepository(self._store)
        roles = catalogue.live()
        identities: dict[str, AutomationIdentity] = {}
        with self._store.read("automation_identities") as conn:
            newest = (
                self._store.select(_facts, func.max(_facts.c.id))
                .where(_facts.c.holder_kind == "identity")
                .group_by(_facts.c.holder_id, _facts.c.project_id)
            )
            grants = {
                (row.holder_id, row.project_id): row.role_id
                for row in conn.execute(
                    self._store.select(_facts, _facts.c.holder_id, _facts.c.project_id, _facts.c.role_id).where(
                        _facts.c.id.in_(newest), _facts.c.role_id.is_not(None)
                    )
                )
            }
            live = (
                self._store.select(_identities).where(_identities.c.removed_at.is_(None)).order_by(_identities.c.name)
            )
            for row in conn.execute(live):
                area = TENANT if row.project_id is None else Project(ProjectId(row.project_id))
                role = roles[grants[row.identity_id, row.project_id]]
                identities[row.identity_id] = AutomationIdentity(
                    row.identity_id, row.name, Grant(row.identity_id, area, role)
                )
        return IdentityDirectory(identities, roles, catalogue.projects())

    def save(self, old: AutomationIdentity | None, new: AutomationIdentity | None, act: Act) -> None:
        with self._store.write("save_automation_identity") as conn:
            if old is None:
                assert new is not None
                conn.execute(
                    self._store.insert(_identities).values(
                        identity_id=new.identity_id,
                        name=new.name,
                        project_id=act.project_id,
                        created_by=act.user_id,
                        created_at=act.at,
                    )
                )
            else:
                update = self._store.update(_identities).where(_identities.c.identity_id == old.identity_id)
                conn.execute(
                    update.values(removed_at=act.at)
                    if new is None
                    else update.values(name=new.name, project_id=act.project_id)
                )
                if new is None or old.grant.area != new.grant.area:
                    area = old.grant.area
                    conn.execute(
                        self._store.insert(_facts).values(
                            holder_kind="identity",
                            holder_id=old.identity_id,
                            project_id=area.project_id if isinstance(area, Project) else None,
                            role_id=None,
                            set_by=act.user_id,
                            set_at=act.at,
                        )
                    )
            if new is not None and (old is None or old.grant != new.grant):
                conn.execute(
                    self._store.insert(_facts).values(
                        holder_kind="identity",
                        holder_id=new.identity_id,
                        project_id=act.project_id,
                        role_id=new.grant.role.role_id,
                        set_by=act.user_id,
                        set_at=act.at,
                    )
                )
        record_identity_act(self._store, act)
