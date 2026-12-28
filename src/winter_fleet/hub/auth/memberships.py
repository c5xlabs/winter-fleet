"""Memberships — one user's role in one tenant, recorded as facts (``bzh:facts-not-status``).

The newest fact per ``(tenant, user)`` is in force; a fact with no role revokes. A membership's role is one of
:data:`~winter_fleet.hub.auth.membership_roles.MEMBERSHIP_ROLES`. The facts are global — a person's memberships are
read before any tenant is known — so the repository holds hub-level connections, never a tenant's. The concrete adapter
lives at ``src/winter_fleet/hub/auth/internal/membership_repository.py`` (``bzh:dependency-inversion``).

:class:`TenantMembers` grants, changes and revokes memberships under the rules of granting
(``src/winter_fleet/hub/auth/grants.py``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.facts import USER_ROLE_CHANGED, AuthFactsService
from winter_fleet.hub.auth.grants import (
    GrantChoices,
    GrantFact,
    IReachListener,
    IReadTenantGrants,
    NotAMember,
    TenantStanding,
    grant_refusal,
    removal_refusal,
)
from winter_fleet.hub.auth.hub_admins import IReadHubAdminRepository
from winter_fleet.hub.auth.membership_roles import MEMBERSHIP_ROLES
from winter_fleet.hub.auth.models import ResolvedIdentity, User
from winter_fleet.hub.auth.reach import TENANT, Area, Project, Tenant
from winter_fleet.hub.auth.reach import Role as TenantRole
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.tenancy import StoreScope, TenantId

if TYPE_CHECKING:
    from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions

#: ``set_by`` of a membership the identity migration carried over from a user's former role.
SET_BY_MIGRATION = "migration"
#: ``set_by`` of the admin membership the first hub administrator's claim grants.
SET_BY_BOOTSTRAP = "bootstrap"
#: ``set_by`` of a membership granted under ``auth.mode = "none"``, where no user acts.
SET_BY_OPERATOR = "operator"


class MembershipRoleRefused(ValueError):
    """Raised when a membership fact names a role outside :data:`MEMBERSHIP_ROLES`."""

    def __init__(self, role: Role) -> None:
        super().__init__(f"{role.value} is not a membership role")
        self.role = role


@domain_model
@dataclass(frozen=True)
class MembershipFact:
    """One grant, change, or revocation (``role`` is ``None``) of ``user_id``'s membership in ``tenant_id``.
    ``set_by`` is the granting user's id, the id of the invitation whose acceptance granted it, or one of the
    ``SET_BY_*`` values."""

    tenant_id: TenantId
    user_id: str
    role: Role | None
    set_at: datetime
    set_by: str

    def __post_init__(self) -> None:
        if self.role is not None and self.role not in MEMBERSHIP_ROLES:
            raise MembershipRoleRefused(self.role)


@domain_model
@dataclass(frozen=True)
class Membership:
    """A membership in force: ``user_id`` holds ``role`` in ``tenant_id``."""

    tenant_id: TenantId
    user_id: str
    role: Role


class IReadMembershipRepository(Protocol):
    """Read-only membership lookups, each answering from the newest fact per ``(tenant, user)``."""

    def role_in(self, tenant: TenantId, user_id: str) -> Role | None:
        """``user_id``'s role in ``tenant``, or ``None`` when they hold no membership there."""
        ...

    def memberships_for(self, user_id: str) -> list[Membership]:
        """Every membership ``user_id`` holds, one per tenant, ordered by tenant id."""
        ...

    def members(self, tenant: TenantId) -> list[Membership]:
        """Every membership in force in ``tenant``, ordered by user id."""
        ...

    def admin_count(self, tenant: TenantId) -> int:
        """How many of ``tenant``'s members hold ``admin``."""
        ...

    def only_tenant(self) -> TenantId | None:
        """The hub's tenant while it holds exactly one, else ``None``."""
        ...


class IWriteMembershipRepository(IReadMembershipRepository, Protocol):
    """Adds the membership write."""

    def record(self, fact: MembershipFact) -> None:
        """Append ``fact``; it is in force from now on for its ``(tenant, user)``."""
        ...


def record_membership(writes: IdentityWrites, fact: MembershipFact) -> None:
    """Append ``fact`` on ``writes``' unit of work and the grant beside it — the one way a membership is written.

    A role grants that role's built-in role across the tenant, its ``set_at`` and ``set_by`` kept; a revocation
    revokes every grant the person holds in the tenant, whatever its area, so a person added again holds only what
    that addition grants."""
    first_admin = fact.role is Role.ADMIN and writes.memberships.admin_count(fact.tenant_id) == 0
    writes.memberships.record(fact)
    grants = writes.grants(fact.tenant_id)
    if fact.role is None:
        grants.revoke_all(fact.user_id, at=fact.set_at, by=fact.set_by)
    else:
        grants.record(GrantFact(fact.user_id, None, grants.builtin_role_id(fact.role), fact.set_at, fact.set_by))
    if first_admin:
        writes.adopt_operator_work(fact.tenant_id, fact.user_id, fact.set_at)


@domain_model
@dataclass(frozen=True)
class Member:
    """A user as one tenant sees them: their membership's role there (``None`` without one) and whether they are a
    hub administrator."""

    user: User
    tenant: TenantId
    role: Role | None
    hub_admin: bool


def standing_in(writes: IdentityWrites, tenant: TenantId) -> TenantStanding:
    """``tenant``'s members, grants and built-in roles as ``writes``' unit of work reads them now."""
    grants = writes.grants(tenant)
    return TenantStanding.read(
        tenant,
        members=[m.user_id for m in writes.memberships.members(tenant)],
        held=grants.held(),
        roles=grants.builtin_roles(),
    )


class GrantRoleMissing(LookupError):
    """No live role matches the requested id."""


@domain_model
@dataclass(frozen=True)
class MemberDirectory:
    choices: GrantChoices
    roles: dict[str, TenantRole]
    projects: dict[str, tuple[str, str]]
    limit: frozenset[ProjectId] | None

    def grant_options(self, user_id: str, area: Area) -> tuple[list[str], bool]:
        person = self.choices.standing.person(user_id)
        actor = self.choices.actor
        assignable = sorted(
            role.role_id for role in self.roles.values() if grant_refusal(actor, person, area, role) is None
        )
        return assignable, grant_refusal(actor, person, area, None) is None

    def visible(self, user_id: str) -> bool:
        return self.limit is None or any(
            isinstance(g.area, Project) and g.area.project_id in self.limit
            for g in self.choices.standing.person(user_id).grants
        )


class TenantMembers:
    """Reads a tenant's members and grants, changes and revokes their memberships — each change in one identity unit
    of work, so the rules judge the memberships the change itself reads, and a concurrent change commits either before
    that judgment or after the judged change commits."""

    def __init__(
        self,
        *,
        memberships: IReadMembershipRepository,
        grants: IReadTenantGrants,
        hub_admins: IReadHubAdminRepository,
        users: IReadUserRepository,
        transactions: IIdentityTransactions,
        auth_facts: AuthFactsService,
        clock: IClock,
        reach: IReachListener,
    ) -> None:
        self._memberships = memberships
        self._grants = grants
        self._hub_admins = hub_admins
        self._users = users
        self._transactions = transactions
        self._auth_facts = auth_facts
        self._clock = clock
        self._reach = reach

    def member(self, user: User, *, tenant: TenantId) -> Member:
        """``user`` as ``tenant`` sees them."""
        return _member(user, tenant, memberships=self._memberships, hub_admins=self._hub_admins)

    def of(self, users: Sequence[User], *, tenant: TenantId) -> list[Member]:
        """Each of ``users`` as ``tenant`` sees them, in order — two reads however many users."""
        roles = {m.user_id: m.role for m in self._memberships.members(tenant)}
        holders = set(self._hub_admins.holders())
        return [Member(u, tenant, roles.get(u.user_id), u.user_id in holders) for u in users]

    def listing(self, tenant: TenantId) -> list[Member]:
        """Every member of ``tenant``, ordered by user id — a fixed number of reads however many members."""
        memberships = self._memberships.members(tenant)
        users = self._users.get_many([m.user_id for m in memberships])
        holders = set(self._hub_admins.holders())
        return [
            Member(users[m.user_id], tenant, m.role, m.user_id in holders) for m in memberships if m.user_id in users
        ]

    def choices(self, actor: ResolvedIdentity, *, tenant: TenantId) -> GrantChoices:
        """The changes the rules let ``actor`` make to ``tenant``'s people — a fixed number of reads however many."""
        standing = TenantStanding.read(
            tenant,
            members=[m.user_id for m in self._memberships.members(tenant)],
            held=self._grants.held(tenant),
            roles=self._grants.builtin_roles(tenant),
        )
        return GrantChoices(standing.acting(actor.principal()), standing)

    def directory(
        self, actor: ResolvedIdentity, tenant: TenantId, limit: frozenset[ProjectId] | None
    ) -> MemberDirectory:
        with self._transactions.begin() as writes:
            standing = standing_in(writes, tenant)
            repo = writes.grants(tenant)
            return MemberDirectory(
                GrantChoices(standing.acting(actor.principal()), standing), repo.live(), repo.projects(limit), limit
            )

    def change(
        self, *, actor: ResolvedIdentity, subject: Member, to_role: Role | str | None, area: Area | None = None
    ) -> Member:
        """With no explicit area, None removes membership. An explicit area changes only that grant."""
        if isinstance(to_role, Role) and to_role not in MEMBERSHIP_ROLES:
            raise MembershipRoleRefused(to_role)
        removing = area is None and to_role is None
        target = TENANT if area is None else area
        with self._transactions.begin() as writes:
            with writes.tenant_connections(StoreScope(subject.tenant)).write("lock_open_tenant"):
                pass
            current = _member(
                subject.user, subject.tenant, memberships=writes.memberships, hub_admins=writes.hub_admins
            )
            standing = standing_in(writes, current.tenant)
            asking, person = actor.principal(), standing.person(current.user.user_id)
            repo = writes.grants(current.tenant)
            if not person.member and (
                area is not None or Permission.MEMBERSHIP_GRANT_ANY not in asking.hub_permissions
            ):
                raise NotAMember(person.user_id)
            role = None
            if isinstance(to_role, Role):
                role = standing.role(to_role)
            elif to_role is not None:
                role = repo.live().get(to_role)
                if role is None:
                    raise GrantRoleMissing(to_role)
            for judged in (asking, standing.acting(asking)):
                refusal = removal_refusal(judged, person) if removing else grant_refusal(judged, person, target, role)
                if refusal is not None:
                    raise refusal
            held = next((g.role for g in person.grants if g.area == target), None)
            if (removing and not person.member) or (not removing and held == role):
                return current
            now = self._clock.now()
            project_id = target.project_id if isinstance(target, Project) else None
            stored = current.role
            if removing:
                stored = None
                record_membership(writes, MembershipFact(current.tenant, person.user_id, None, now, actor.user_id))
            else:
                if isinstance(target, Tenant):
                    # A rollback reads guest for a custom or absent tenant grant, never the previous admin role.
                    stored = Role(role.builtin) if role and role.builtin else Role.GUEST
                    first_admin = stored is Role.ADMIN and not standing.admins
                    writes.memberships.record(
                        MembershipFact(current.tenant, person.user_id, stored, now, actor.user_id)
                    )
                    if first_admin:
                        writes.adopt_operator_work(current.tenant, person.user_id, now)
                repo.record(GrantFact(person.user_id, project_id, role.role_id if role else None, now, actor.user_id))
            act = act_by(
                asking,
                "member.revoke" if to_role is None else "member.grant",
                Permission.USER_MANAGE,
                Subject("member", current.user.user_id, current.user.username),
                project_id=project_id,
                chunk_id=None,
                at=now,
            )
            writes.record_act(current.tenant, act)
            before = (held.builtin or held.role_id) if held else "none"
            after = (role.builtin or role.role_id) if role else "none"
            where = current.tenant if project_id is None else f"{current.tenant}/{project_id}"
            self._auth_facts.record(
                USER_ROLE_CHANGED,
                actor=actor.username,
                subject=current.user.username,
                detail=f"{before} -> {after} in {where}",
                into=writes.auth_facts,
            )
        self._reach.reach_changed(current.tenant, current.user.user_id)
        return replace(current, role=stored)


def _member(
    user: User, tenant: TenantId, *, memberships: IReadMembershipRepository, hub_admins: IReadHubAdminRepository
) -> Member:
    return Member(
        user=user,
        tenant=tenant,
        role=memberships.role_in(tenant, user.user_id),
        hub_admin=hub_admins.is_hub_admin(user.user_id),
    )
