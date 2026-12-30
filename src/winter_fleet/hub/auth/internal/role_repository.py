"""Role storage on a tenant connection pinned to the identity transaction."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func

from winter_fleet.auth_core import Permission
from winter_fleet.auth_core import Role as BuiltinRole
from winter_fleet.hub.auth.grants import GrantFact
from winter_fleet.hub.auth.internal.grant_repository import GrantRepository
from winter_fleet.hub.auth.reach import Role
from winter_fleet.hub.auth.roles import HolderLabel, RoleConflict
from winter_fleet.hub.store import schema as s


class RoleRepository(GrantRepository):
    def retire(self, role: Role, at: datetime) -> None:
        r = s.roles
        with self._store.write("remove_role") as conn:
            changed = conn.execute(
                self._store.update(r)
                .where(r.c.role_id == role.role_id, r.c.revision == role.revision, r.c.removed_at.is_(None))
                .values(removed_at=at, revision=role.revision + 1)
            )
            if changed.rowcount != 1:
                raise RoleConflict("role revision has changed")

    def move_key(self, key_id: str, target: Role) -> None:
        keys = s.access_keys
        with self._store.write("move_key") as conn:
            conn.execute(self._store.update(keys).where(keys.c.key_id == key_id).values(role_id=target.role_id))

    def move_identity(self, fact: GrantFact) -> None:
        self._record("identity", fact)

    def move_invitation(self, invitation_id: str, target: Role, legacy: BuiltinRole) -> None:
        inv = s.invitations
        with self._store.write("move_invitation") as conn:
            conn.execute(
                self._store.update(inv)
                .where(inv.c.invitation_id == invitation_id)
                .values(role_id=target.role_id, role=legacy.value)
            )

    def unknown(self) -> dict[str, list[str]]:
        unknown: dict[str, list[str]] = {}
        v = s.role_verbs
        with self._store.read("unknown_verbs") as conn:
            for row in conn.execute(
                self._store.select(v, v.c.role_id, v.c.verb).where(v.c.verb.not_in(list(Permission))).order_by(v.c.verb)
            ):
                unknown.setdefault(row.role_id, []).append(row.verb)
        return unknown

    def holders(self, at: datetime) -> dict[str, list[HolderLabel]]:
        result: dict[str, list[HolderLabel]] = {}
        inv = s.invitations
        a = s.automation_identities
        f = s.grant_facts
        with self._store.read("role_holders") as conn:
            k = s.access_keys.c
            for row in conn.execute(
                self._store.select(s.access_keys, k.key_id, k.name, k.role_id, k.project_id, k.user_id).where(
                    k.acts_as == "person", k.ended_at.is_(None), k.expires_at > at
                )
            ):
                result.setdefault(row.role_id, []).append(
                    HolderLabel("keys", row.key_id, row.name, row.project_id, row.user_id)
                )
            closed = self._store.select(s.invitation_facts, s.invitation_facts.c.invitation_id)
            builtins = {role.builtin: role.role_id for role in self.live().values() if role.builtin}
            for row in conn.execute(
                self._store.select(
                    inv, inv.c.invitation_id, inv.c.email, inv.c.project_id, inv.c.role, inv.c.role_id
                ).where(inv.c.expires_at > at, inv.c.invitation_id.not_in(closed))
            ):
                role_id = row.role_id or builtins.get(row.role)
                if role_id:
                    result.setdefault(role_id, []).append(
                        HolderLabel("invitations", row.invitation_id, row.email, row.project_id)
                    )
            newest = (
                self._store.select(f, func.max(f.c.id))
                .where(f.c.holder_kind == "identity")
                .group_by(f.c.holder_id, f.c.project_id)
            )
            roles = {
                (row.holder_id, row.project_id): row.role_id
                for row in conn.execute(
                    self._store.select(f, f.c.holder_id, f.c.project_id, f.c.role_id).where(
                        f.c.id.in_(newest), f.c.role_id.is_not(None)
                    )
                )
            }
            for row in conn.execute(
                self._store.select(a, a.c.identity_id, a.c.name, a.c.project_id).where(a.c.removed_at.is_(None))
            ):
                if role_id := roles.get((row.identity_id, row.project_id)):
                    result.setdefault(role_id, []).append(
                        HolderLabel("identities", row.identity_id, row.name, row.project_id)
                    )
        return result

    def save(self, before: Role | None, role: Role, at: datetime) -> None:
        r = s.roles
        v = s.role_verbs
        with self._store.write("save_role") as conn:
            if before is None:
                conn.execute(
                    self._store.insert(r).values(
                        role_id=role.role_id, name=role.name, revision=role.revision, created_at=at
                    )
                )
            else:
                changed = conn.execute(
                    self._store.update(r)
                    .where(r.c.role_id == role.role_id, r.c.revision == before.revision, r.c.removed_at.is_(None))
                    .values(name=role.name, revision=role.revision)
                )
                if changed.rowcount != 1:
                    raise RoleConflict("role revision has changed")
                removed = before.verbs - role.verbs
                if removed:
                    conn.execute(
                        self._store.delete(v).where(v.c.role_id == role.role_id, v.c.verb.in_(sorted(removed)))
                    )
            added = role.verbs if before is None else role.verbs - before.verbs
            if added:
                conn.execute(
                    self._store.insert(v), [{"role_id": role.role_id, "verb": verb.value} for verb in sorted(added)]
                )
