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
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.facts import AuthFactsService
from winter_fleet.hub.auth.grants import (
    GrantChoices,
    GrantFact,
    IReachListener,
    IReadTenantGrants,
    TenantStanding,
    grant_refusal,
    removal_refusal,
    require_handover,
)
from winter_fleet.hub.auth.hub_admins import IReadHubAdminRepository
from winter_fleet.hub.auth.membership_roles import MEMBERSHIP_ROLES
from winter_fleet.hub.auth.models import ResolvedIdentity, User
from winter_fleet.hub.auth.reach import TENANT, tenant_grant
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.model import CADENCE, CHUNK, Subject, act_by
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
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


_AFTER_BATCH = crashpoint("handover.after-batch", "a handover batch has committed before the next is selected")


@domain_model
@dataclass(frozen=True)
class WorkCounts:
    chunks: int
    cadences: int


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
        enforcement: StartEnforcement,
    ) -> None:
        self._memberships = memberships
        self._grants = grants
        self._hub_admins = hub_admins
        self._users = users
        self._transactions = transactions
        self._auth_facts = auth_facts
        self._clock = clock
        self._reach = reach
        self._enforcement = enforcement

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

    def work(self, tenant: TenantId, source: str) -> WorkCounts:
        with self._transactions.begin() as writes:
            return WorkCounts(writes.count_work(tenant, source, CHUNK), writes.count_work(tenant, source, CADENCE))

    def hand_over(self, actor: ResolvedIdentity, tenant: TenantId, source: str, target: str) -> WorkCounts:
        """Drain cadences first. A committed batch removes itself from the next selection."""
        principal = actor.principal()
        moved = {CADENCE: 0, CHUNK: 0}
        for kind in moved:
            while True:
                with self._transactions.begin() as writes:
                    with writes.tenant_connections(StoreScope(tenant)).write("lock_open_tenant"):
                        pass
                    require_handover(principal, standing_in(writes, tenant), source, target)
                    count = writes.move_work(tenant, principal, source, target, kind, self._clock.now())
                if not count:
                    break
                moved[kind] += count
                self._reach.work_changed()
                _AFTER_BATCH.reached()
        return WorkCounts(moved[CHUNK], moved[CADENCE])

    def change(
        self, *, actor: ResolvedIdentity, subject: Member, to_role: Role | None, hand_to: str | None = None
    ) -> Member:
        """Move ``subject`` to ``to_role`` in its tenant — ``None`` revokes — and record its act and a
        ``user_role_changed`` fact.

        ``subject`` names the user and tenant; everything the rules judge, the actor's own reach included, is read
        again inside the unit. The unit first takes the open tenant's lock, so a tenant closed or deleted meanwhile
        raises and nothing is written. Raises :class:`MembershipRoleRefused` or a ``GrantRefusal``. A change to the
        role already in force writes nothing; one that commits is told
        to the reach listener."""
        if to_role is not None and to_role not in MEMBERSHIP_ROLES:
            raise MembershipRoleRefused(to_role)
        with self._transactions.begin() as writes:
            with writes.tenant_connections(StoreScope(subject.tenant)).write("lock_open_tenant"):
                pass
            current = _member(
                subject.user, subject.tenant, memberships=writes.memberships, hub_admins=writes.hub_admins
            )
            standing = standing_in(writes, current.tenant)
            asking, person = actor.principal(), standing.person(current.user.user_id)
            if hand_to is not None:
                require_handover(asking, standing, person.user_id, hand_to)
            # Judged by the reach the actor came with, then by what is left of it: a grant lost since the request
            # resolved admits nothing, and hides no refusal the change meets either way.
            for judged in (asking, standing.acting(asking)):
                refusal = (
                    removal_refusal(judged, person)
                    if to_role is None
                    else grant_refusal(judged, person, TENANT, standing.role(to_role))
                )
                if refusal is not None:
                    raise refusal
            held = tenant_grant(person.grants)
            if current.role is to_role and (to_role is None or (held is not None and held.role.builtin == to_role)):
                return current
            now = self._clock.now()
            record_membership(writes, MembershipFact(current.tenant, current.user.user_id, to_role, now, actor.user_id))
            if to_role is None and self._enforcement is StartEnforcement.ENFORCE:
                writes.withdraw_starts(current.tenant, current.user.user_id, now)
            act = act_by(
                asking,
                "member.revoke" if to_role is None else "member.grant",
                Permission.USER_MANAGE,
                Subject("member", current.user.user_id, current.user.username),
                project_id=None,
                chunk_id=None,
                at=now,
            )
            writes.record_act(current.tenant, act)
            self._auth_facts.user_role_changed(
                actor=actor.username,
                subject=current.user.username,
                tenant=current.tenant,
                from_role=current.role,
                to_role=to_role,
                into=writes.auth_facts,
            )
        try:
            if hand_to is not None:
                self.hand_over(actor, current.tenant, current.user.user_id, hand_to)
        finally:
            self._reach.reach_changed(current.tenant, current.user.user_id)
        return replace(current, role=to_role)


def _member(
    user: User, tenant: TenantId, *, memberships: IReadMembershipRepository, hub_admins: IReadHubAdminRepository
) -> Member:
    return Member(
        user=user,
        tenant=tenant,
        role=memberships.role_in(tenant, user.user_id),
        hub_admin=hub_admins.is_hub_admin(user.user_id),
    )
