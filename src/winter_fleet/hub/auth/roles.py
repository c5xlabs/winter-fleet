"""Tenant role catalogue and edits, serialized with grants by the identity unit."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.auth_core import Role as BuiltinRole
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.grants import (
    BUILTIN_ROLE_VERBS,
    BeyondActor,
    BuiltinAdmin,
    GrantFact,
    GrantRefusal,
    IReachListener,
    OutranksActor,
    OwnGrant,
    TenantStanding,
    VerbNeeded,
    grant_refusal,
    invitation_refusal,
    role_edit_refusal,
)
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.key_management import KeyManagement, KeyMissing
from winter_fleet.hub.auth.memberships import MembershipFact, record_membership, standing_in
from winter_fleet.hub.auth.reach import (
    TENANT,
    TENANT_VERBS,
    AutomationIdentity,
    Grant,
    Principal,
    Project,
    Reach,
    Role,
    reach_of,
)
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.tenancy import StoreScope, TenantId


@domain_model
@dataclass(frozen=True)
class HolderLabel:
    kind: str
    id: str
    name: str
    project_id: str | None
    key_owner: str | None = None


@domain_model
@dataclass(frozen=True)
class ListedRole:
    role: Role
    unknown: list[str]
    editable: frozenset[Permission]
    holders: list[HolderLabel] | None
    projects: dict[str, tuple[str, str]]


class IRoleRepository(Protocol):
    def live(self) -> dict[str, Role]: ...
    def unknown(self) -> dict[str, list[str]]: ...
    def holders(self, at: datetime) -> dict[str, list[HolderLabel]]: ...
    def projects(self) -> dict[str, tuple[str, str]]: ...
    def save(self, before: Role | None, role: Role, at: datetime) -> None: ...
    def retire(self, role: Role, at: datetime) -> None: ...
    def move_key(self, key_id: str, target: Role) -> None: ...
    def move_identity(self, fact: GrantFact) -> None: ...
    def move_invitation(self, invitation_id: str, target: Role, legacy: BuiltinRole) -> None: ...


class RoleInUse(Exception):
    def __init__(self, holders: list[HolderLabel]) -> None:
        super().__init__("role is still in use")
        self.holders = holders


class RoleMoveRefused(Exception):
    def __init__(self, holders: list[tuple[HolderLabel, GrantRefusal]]) -> None:
        super().__init__("one or more holders cannot be moved")
        self.holders = holders


def key_move_refusal(actor: Principal, grant: Grant, owner: Reach, target: Role) -> GrantRefusal | None:
    """Only the calling key is self. Its current reach is capped by its owner, not the destination grant."""
    key = actor.access_key()
    if key is not None and key.key_id == grant.holder:
        return OwnGrant()
    area = grant.area
    if not actor.reach.allows(Permission.USER_MANAGE, area):
        return VerbNeeded(area)
    held = owner.meet(reach_of((grant,)))
    available = actor.reach.verbs_in(area)
    if lacked := held.verbs_in(area) - available:
        return OutranksActor(lacked, area)
    if beyond := reach_of((replace(grant, role=target),)).verbs_in(area) - available:
        return BeyondActor(beyond, area)
    return None


def _move_refusal(
    actor: Principal, standing: TenantStanding, holder: HolderLabel, source: Role, target: Role
) -> GrantRefusal | None:
    area = TENANT if holder.project_id is None else Project(ProjectId(holder.project_id))
    if holder.key_owner is not None:
        owner = standing.person(holder.key_owner)
        return key_move_refusal(actor, Grant(holder.id, area, source), owner.reach(), target)
    if holder.kind == "invitations":
        return invitation_refusal(actor, source, area) or invitation_refusal(actor, target, area)
    if holder.kind == "identities":
        identity = AutomationIdentity(holder.id, holder.name, Grant(holder.id, area, source))
        return grant_refusal(actor, identity, area, target)
    person = standing.person(holder.id)
    # All tenant admins hold this same source. None of them survives a bulk demotion.
    if holder.project_id is None and source.builtin == "admin":
        person = replace(person, another_admin=False)
    return grant_refusal(actor, person, area, target)


def _move_holder(
    writes: IdentityWrites,
    repo: IRoleRepository,
    tenant: TenantId,
    holder: HolderLabel,
    target: Role,
    at: datetime,
    by: str,
) -> None:
    legacy = BuiltinRole(target.builtin) if target.builtin and holder.project_id is None else BuiltinRole.GUEST
    fact = GrantFact(holder.id, holder.project_id, target.role_id, at, by)
    if holder.kind == "invitations":
        repo.move_invitation(holder.id, target, legacy)
    elif holder.kind == "keys":
        repo.move_key(holder.id, target)
    elif holder.kind == "identities":
        repo.move_identity(fact)
    elif holder.project_id is None:
        record_membership(writes, MembershipFact(tenant, holder.id, legacy, at, by), grant=fact)
    else:
        writes.grants(tenant).record(fact)


class RoleConflict(Exception):
    """The supplied revision no longer describes the role."""


class RoleRefused(ValueError):
    """A role name or verb selection cannot be used."""


class RoleMissing(LookupError):
    """No live role in this tenant."""


class TenantRoles:
    def __init__(
        self,
        transactions: IIdentityTransactions,
        clock: IClock,
        reach: IReachListener,
        keys: KeyManagement,
        repository: Callable[[ScopedConnections], IRoleRepository],
    ) -> None:
        self._transactions = transactions
        self._clock = clock
        self._reach = reach
        self._keys = keys
        self._repository = repository

    def listing(self, tenant: TenantId, actor: Principal) -> list[ListedRole]:
        with self._transactions.begin() as writes:
            repo = self._repository(writes.tenant_connections(StoreScope(tenant)))
            standing = standing_in(writes, tenant)
            current = standing.acting(actor)
            if not current.reach.where(Permission.USER_MANAGE):
                raise VerbNeeded(TENANT)
            return self._describe(
                writes, repo, standing, current, sorted(repo.live().values(), key=lambda role: role.name)
            )

    def _describe(
        self,
        writes: IdentityWrites,
        repo: IRoleRepository,
        standing: TenantStanding,
        actor: Principal,
        roles: list[Role],
    ) -> list[ListedRole]:
        manager = actor.reach.allows(Permission.USER_MANAGE, TENANT)
        holders: dict[str, list[HolderLabel]] = {}
        projects: dict[str, tuple[str, str]] = {}
        if manager:
            holders = self._holders(writes, repo, standing, self._clock.now())
            projects = repo.projects()
        unknown = repo.unknown()
        return [
            ListedRole(
                role,
                unknown.get(role.role_id, []),
                actor.reach.tenant & TENANT_VERBS
                if role_edit_refusal(actor, role, role.verbs) is None
                else frozenset(),
                holders.get(role.role_id, []) if manager else None,
                projects,
            )
            for role in roles
        ]

    def _holders(
        self, writes: IdentityWrites, repo: IRoleRepository, standing: TenantStanding, at: datetime
    ) -> dict[str, list[HolderLabel]]:
        holders = repo.holders(at)
        users = writes.users.get_many(sorted(standing.members))
        for uid in sorted(standing.members):
            name = users[uid].username if uid in users else uid
            for grant in standing.held.get(uid, ()):
                project = grant.area.project_id if isinstance(grant.area, Project) else None
                holders.setdefault(grant.role.role_id, []).append(HolderLabel("members", uid, name, project))
        return holders

    def _authorize_change(
        self, writes: IdentityWrites, tenant: TenantId, actor: Principal
    ) -> tuple[IRoleRepository, TenantStanding, Principal]:
        store = writes.tenant_connections(StoreScope(tenant))
        with store.write("lock_open_tenant"):
            pass
        standing = standing_in(writes, tenant)
        try:
            current = self._keys.current_actor(store, standing, actor, self._clock.now())
        except KeyMissing as exc:
            raise VerbNeeded(TENANT) from exc
        if not current.reach.allows(Permission.USER_MANAGE, TENANT):
            raise VerbNeeded(TENANT)
        return self._repository(store), standing, current

    def move(self, tenant: TenantId, actor: Principal, role_id: str, to_role_id: str) -> dict[str, int]:
        counts = {"members": 0, "identities": 0, "invitations": 0, "keys": 0}
        with self._transactions.begin() as writes:
            repo, standing, current = self._authorize_change(writes, tenant, actor)
            roles = repo.live()
            if role_id not in roles or to_role_id not in roles:
                raise RoleMissing("no such role")
            if role_id == to_role_id:
                raise RoleRefused("choose a different destination role")
            source, target = roles[role_id], roles[to_role_id]
            at = self._clock.now()
            holders = self._holders(writes, repo, standing, at).get(role_id, [])
            refused = [
                (holder, reason)
                for holder in holders
                if (reason := _move_refusal(current, standing, holder, source, target)) is not None
            ]
            if refused:
                raise RoleMoveRefused(refused)
            for holder in holders:
                _move_holder(writes, repo, tenant, holder, target, at, actor.user_id)
                counts[holder.kind] += 1
            if holders:
                writes.record_act(
                    tenant,
                    act_by(
                        actor,
                        "role.moved",
                        Permission.USER_MANAGE,
                        Subject("role", role_id, source.name),
                        project_id=None,
                        chunk_id=None,
                        at=at,
                    ),
                )
        for uid in {holder.id for holder in holders if holder.kind != "invitations"}:
            self._reach.reach_changed(tenant, uid)
        return counts

    def remove(self, tenant: TenantId, actor: Principal, role_id: str) -> None:
        with self._transactions.begin() as writes:
            repo, standing, _ = self._authorize_change(writes, tenant, actor)
            role = repo.live().get(role_id)
            if role is None:
                raise RoleMissing("no such role")
            if role.builtin == "admin":
                raise BuiltinAdmin()
            at = self._clock.now()
            if holders := self._holders(writes, repo, standing, at).get(role_id):
                raise RoleInUse(holders)
            repo.retire(role, at)
            writes.record_act(
                tenant,
                act_by(
                    actor,
                    "role.removed",
                    Permission.USER_MANAGE,
                    Subject("role", role_id, role.name),
                    project_id=None,
                    chunk_id=None,
                    at=at,
                ),
            )

    def change(
        self,
        tenant: TenantId,
        actor: Principal,
        *,
        name: str | None,
        add: frozenset[Permission],
        remove: frozenset[Permission] = frozenset(),
        role_id: str | None = None,
        revision: int | None = None,
    ) -> ListedRole:
        affected: set[str] = set()
        with self._transactions.begin() as writes:
            repo, standing, current = self._authorize_change(writes, tenant, actor)
            roles = repo.live()
            at = self._clock.now()
            if role_id is None:
                before = None
                base = Role(Id.mint_at(IdPrefix.ROLE, at).value, "", None, frozenset(), 0)
            else:
                if role_id not in roles:
                    raise RoleMissing("no such role")
                before = base = roles[role_id]
                if revision != base.revision:
                    raise RoleConflict("role revision has changed")
            if add & remove or (add | remove) - TENANT_VERBS:
                raise RoleRefused("select disjoint sets of tenant verbs")
            verbs = (base.verbs | add) - remove
            if refusal := role_edit_refusal(current, base, verbs):
                raise refusal
            label = base.name if name is None else name
            if (
                not label
                or (label in BUILTIN_ROLE_VERBS and label != base.builtin)
                or any(r.role_id != role_id and r.name == label for r in roles.values())
            ):
                raise RoleRefused("role name is reserved or already in use")
            role = replace(base, name=label, verbs=verbs)
            if role != before:
                role = replace(role, revision=base.revision + 1)
                act = act_by(
                    actor,
                    "role.created" if before is None else "role.edited",
                    Permission.USER_MANAGE,
                    Subject("role", role.role_id, label),
                    project_id=None,
                    chunk_id=None,
                    at=at,
                )
                repo.save(before, role, at)
                writes.record_act(tenant, act)
                if before and verbs != base.verbs:
                    affected = {
                        uid for uid, grants in standing.held.items() if any(g.role.role_id == role_id for g in grants)
                    }
            result = self._describe(writes, repo, standing, current, [role])[0]
            if before and verbs != base.verbs:
                affected.update(h.id for h in result.holders or [] if h.kind in ("identities", "keys"))
        for uid in affected:
            self._reach.reach_changed(tenant, uid)
        return result
