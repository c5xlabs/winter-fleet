"""Tenant role catalogue and edits, serialized with grants by the identity unit."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.grants import (
    BUILTIN_ROLE_VERBS,
    IReachListener,
    TenantStanding,
    VerbNeeded,
    role_edit_refusal,
)
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.memberships import standing_in
from winter_fleet.hub.auth.reach import TENANT, TENANT_VERBS, Principal, Project, Role
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.tenancy import StoreScope, TenantId


@domain_model
@dataclass(frozen=True)
class HolderLabel:
    kind: str
    id: str
    name: str
    project_id: str | None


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
        repository: Callable[[ScopedConnections], IRoleRepository],
    ) -> None:
        self._transactions = transactions
        self._clock = clock
        self._reach = reach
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
            holders = repo.holders(self._clock.now())
            projects = repo.projects()
            users = writes.users.get_many(sorted(standing.members))
            for uid, user in users.items():
                for grant in standing.held.get(uid, ()):
                    project = grant.area.project_id if isinstance(grant.area, Project) else None
                    holders.setdefault(grant.role.role_id, []).append(
                        HolderLabel("members", uid, user.username, project)
                    )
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
            store = writes.tenant_connections(StoreScope(tenant))
            with store.write("lock_open_tenant"):
                pass
            repo = self._repository(store)
            standing = standing_in(writes, tenant)
            current = standing.acting(actor)
            if not current.reach.allows(Permission.USER_MANAGE, TENANT):
                raise VerbNeeded(TENANT)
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
                affected.update(h.id for h in result.holders or [] if h.kind == "identities")
        for uid in affected:
            self._reach.reach_changed(tenant, uid)
        return result
