"""Memberships — one user's role in one tenant, recorded as facts (``bzh:facts-not-status``).

The newest fact per ``(tenant, user)`` is in force; a fact with no role revokes. A membership's role is one of
:data:`~winter_fleet.hub.auth.membership_roles.MEMBERSHIP_ROLES`. The facts are global — a person's memberships are
read before any tenant is known — so the repository holds hub-level connections, never a tenant's. The concrete adapter
lives at ``src/winter_fleet/hub/auth/internal/membership_repository.py`` (``bzh:dependency-inversion``).

:class:`TenantMembers` grants, changes and revokes memberships under the rules of granting
(``src/winter_fleet/hub/auth/grants.py``)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Protocol

from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.facts import USER_ROLE_CHANGED, AuthFactsService
from winter_fleet.hub.auth.grants import (
    GrantChoices,
    GrantFact,
    IReachListener,
    IReadGrantRepository,
    IReadTenantGrants,
    NotAMember,
    TenantStanding,
    grant_refusal,
    removal_refusal,
    require_handover,
    require_handover_run,
)
from winter_fleet.hub.auth.hub_admins import IReadHubAdminRepository
from winter_fleet.hub.auth.identities import IReadIdentityRepository
from winter_fleet.hub.auth.keys import Ended
from winter_fleet.hub.auth.membership_roles import MEMBERSHIP_ROLES
from winter_fleet.hub.auth.models import Identity, ResolvedIdentity, User
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import TENANT, Area, Principal, Project, Session, Tenant, reach_of
from winter_fleet.hub.auth.reach import Role as TenantRole
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.model import CADENCE, CHUNK, Subject, act_by
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
from winter_fleet.hub.domain.kernel.transactions import ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.model import SENTINEL
from winter_fleet.hub.tenancy import StoreScope, TenantId

if TYPE_CHECKING:
    from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
    from winter_fleet.hub.auth.key_management import KeyStores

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


def record_membership(writes: IdentityWrites, fact: MembershipFact, *, grant: GrantFact | None = None) -> None:
    """Append ``fact`` on ``writes``' unit of work and the grant beside it — the one way a membership is written.

    Without an explicit grant, the built-in role applies across the tenant. A revocation
    revokes every grant the person holds in the tenant, whatever its area, so a person added again holds only what
    that addition grants."""
    first_admin = fact.role is Role.ADMIN and writes.memberships.admin_count(fact.tenant_id) == 0
    writes.memberships.record(fact)
    grants = writes.grants(fact.tenant_id)
    if fact.role is None:
        grants.revoke_all(fact.user_id, at=fact.set_at, by=fact.set_by)
        writes.devices.deny_membership(fact.tenant_id, fact.user_id)
    elif grant is not None:
        grants.record(grant)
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


def _directory(
    actor: ResolvedIdentity,
    tenant: TenantId,
    limit: frozenset[ProjectId] | None,
    roster: list[Membership],
    grants: IReadGrantRepository,
) -> MemberDirectory:
    standing = TenantStanding.read(
        tenant, members=[m.user_id for m in roster], held=grants.held(), roles=grants.builtin_roles()
    )
    return MemberDirectory(
        GrantChoices(standing.acting(actor.principal()), standing), grants.live(), grants.projects(limit), limit
    )


@dataclass(frozen=True)
class MemberReads:
    """The directory's repositories, bound to one tenant and one read snapshot."""

    memberships: IReadMembershipRepository
    grants: IReadGrantRepository
    users: IReadUserRepository
    hub_admins: IReadHubAdminRepository
    identities: IReadIdentityRepository


_AFTER_BATCH = crashpoint("handover.after-batch", "a handover batch has committed before the next is selected")


@domain_model
@dataclass(frozen=True)
class WorkCounts:
    chunks: int
    cadences: int
    sentinels: int


def _work_counts(counts: Mapping[str, int]) -> WorkCounts:
    return WorkCounts(counts[CHUNK], counts[CADENCE], counts.get(SENTINEL, 0))


class TenantMembers:
    """Reads a tenant's members and grants, changes and revokes their memberships — each change in one identity unit
    of work, so the rules judge the memberships the change itself reads, and a concurrent change commits either before
    that judgment or after the judged change commits."""

    def __init__(
        self,
        *,
        keys: KeyStores,
        memberships: IReadMembershipRepository,
        grants: IReadTenantGrants,
        hub_admins: IReadHubAdminRepository,
        snapshot: Callable[[TenantId, ReadTransaction | None], AbstractContextManager[MemberReads]],
        transactions: IIdentityTransactions,
        auth_facts: AuthFactsService,
        clock: IClock,
        reach: IReachListener,
        enforcement: StartEnforcement,
        flags: Flags,
    ) -> None:
        self._keys = keys
        self._memberships = memberships
        self._grants = grants
        self._hub_admins = hub_admins
        self._snapshot = snapshot
        self._transactions = transactions
        self._auth_facts = auth_facts
        self._clock = clock
        self._reach = reach
        self._enforcement = enforcement
        self._flags = flags

    def person(self, tenant: TenantId, user_id: str, *, transaction: ReadTransaction | None = None) -> Principal:
        """The person's own authority, independent of a credential acting for them."""
        with self._snapshot(tenant, transaction) as reads:
            return Principal(
                user_id,
                Session(),
                None,
                reach_of(reads.grants.grants_of(user_id)),
                HUB_PERMISSIONS if reads.hub_admins.is_hub_admin(user_id) else frozenset(),
            )

    def people(
        self, tenant: TenantId, users: set[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, Principal]:
        """Resolve personal authority for a whole list of owners in one snapshot."""
        with self._snapshot(tenant, transaction) as reads:
            grants = reads.grants.held()
            admins = set(reads.hub_admins.holders())
        return {
            user: Principal(
                user,
                Session(),
                None,
                reach_of(grants.get(user, [])),
                HUB_PERMISSIONS if user in admins else frozenset(),
            )
            for user in users
        }

    def member(self, user: User, *, tenant: TenantId) -> Member:
        """``user`` as ``tenant`` sees them."""
        return _member(user, tenant, memberships=self._memberships, hub_admins=self._hub_admins)

    def of(self, users: Sequence[User], *, tenant: TenantId) -> list[Member]:
        """Each of ``users`` as ``tenant`` sees them, in order — two reads however many users."""
        roles = {m.user_id: m.role for m in self._memberships.members(tenant)}
        holders = set(self._hub_admins.holders())
        return [Member(u, tenant, roles.get(u.user_id), u.user_id in holders) for u in users]

    def listing(
        self, actor: ResolvedIdentity, tenant: TenantId, limit: frozenset[ProjectId] | None
    ) -> tuple[MemberDirectory, list[Member], dict[str, list[Identity]]]:
        """Read visibility and all visible member details as of the same moment."""
        with self._snapshot(tenant, None) as reads:
            roster = reads.memberships.members(tenant)
            directory = _directory(actor, tenant, limit, roster, reads.grants)
            visible = [m for m in roster if directory.visible(m.user_id)]
            users = reads.users.get_many([m.user_id for m in visible])
            holders = set(reads.hub_admins.holders())
            members = [
                Member(users[m.user_id], tenant, m.role, m.user_id in holders) for m in visible if m.user_id in users
            ]
            return directory, members, reads.identities.list_for_users([m.user.user_id for m in members])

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
        with self._snapshot(tenant, None) as reads:
            return _directory(actor, tenant, limit, reads.memberships.members(tenant), reads.grants)

    def work(self, tenant: TenantId, source: str) -> WorkCounts:
        with self._transactions.begin() as writes:
            counts = {kind: writes.count_work(tenant, source, kind) for kind in self._handed_over()}
        return _work_counts(counts)

    def _handed_over(self) -> tuple[str, ...]:
        """The kinds of work a handover moves, in order: cadences and sentinels first, since either can make chunks.
        Sentinels stay with their person while their flag is off."""
        return (CADENCE, SENTINEL, CHUNK) if self._flags.on("sentinels") else (CADENCE, CHUNK)

    def hand_over(self, actor: ResolvedIdentity, tenant: TenantId, source: str, target: str) -> WorkCounts:
        """Drain each kind of work in turn. A committed batch removes itself from the next selection."""
        principal = actor.principal()
        moved = dict.fromkeys(self._handed_over(), 0)
        for kind in moved:
            while True:
                with self._transactions.begin() as writes:
                    with writes.tenant_connections(StoreScope(tenant)).write("lock_open_tenant"):
                        pass
                    standing = standing_in(writes, tenant)
                    current, taker = _handover_parties(writes, principal, standing, source, target)
                    check = partial(_require_choices, writes, tenant, current, taker)
                    if kind == CADENCE and not moved[kind]:
                        check(writes.handover_choices(tenant, source, moved))
                    count = writes.move_work(tenant, current, source, taker, kind, self._clock.now(), check)
                if not count:
                    break
                moved[kind] += count
                self._reach.work_changed()
                _AFTER_BATCH.reached()
        return _work_counts(moved)

    def change(
        self,
        *,
        actor: ResolvedIdentity,
        subject: Member,
        to_role: Role | str | None,
        area: Area | None = None,
        hand_to: str | None = None,
    ) -> Member:
        """With no explicit area, None removes membership. An explicit area changes only that grant."""
        if isinstance(to_role, Role) and to_role not in MEMBERSHIP_ROLES:
            raise MembershipRoleRefused(to_role)
        removing = area is None and to_role is None
        target = TENANT if area is None else area
        with self._transactions.begin() as writes:
            store = writes.tenant_connections(StoreScope(subject.tenant))
            with store.write("lock_open_tenant"):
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
            if hand_to is not None:
                caller, taker = _handover_parties(writes, asking, standing, person.user_id, hand_to)
                choices = writes.handover_choices(current.tenant, person.user_id, self._handed_over())
                _require_choices(writes, current.tenant, caller, taker, choices)
            # Judged by the reach the actor came with, then by what is left of it: a grant lost since the request
            # resolved admits nothing, and hides no refusal the change meets either way.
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
                keys = self._keys(store)
                for key, _ in keys.recent(now, person.user_id):
                    if key.ended is None and key.expires_at > now:
                        keys.end(key.key_id, Ended("member-removed", actor.user_id, now))
                if self._enforcement is StartEnforcement.ENFORCE:
                    writes.withdraw_starts(current.tenant, person.user_id, now)
            else:
                grant = GrantFact(person.user_id, project_id, role.role_id if role else None, now, actor.user_id)
                if isinstance(target, Tenant):
                    # A rollback reads guest for a custom or absent tenant grant, never the previous admin role.
                    stored = Role(role.builtin) if role and role.builtin else Role.GUEST
                    fact = MembershipFact(current.tenant, person.user_id, stored, now, actor.user_id)
                    record_membership(writes, fact, grant=grant)
                else:
                    repo.record(grant)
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
        if hand_to is not None:
            self.hand_over(actor, current.tenant, current.user.user_id, hand_to)
        return replace(current, role=stored)


def _require_choices(
    writes: IdentityWrites,
    tenant: TenantId,
    actor: Principal,
    target: Principal,
    choices: set[tuple[str, str | None]],
) -> None:
    identities = writes.handover_identities(tenant) if any(kind == "identity" for kind, _ in choices) else {}
    for kind, identity_id in choices:
        if kind == "builder" or kind == "person":
            require_handover_run(actor, target, kind)
        else:
            require_handover_run(actor, target, identities.get(identity_id or ""))


def _handover_parties(
    writes: IdentityWrites, principal: Principal, standing: TenantStanding, source: str, target: str
) -> tuple[Principal, Principal]:
    """Limit the caller to current authority, but count everything the taker would gain for the work."""
    require_handover(principal, standing, source, target)
    admins = set(writes.hub_admins.holders())
    current = replace(
        principal,
        reach=principal.reach.meet(standing.person(principal.user_id).reach()),
        hub_permissions=principal.hub_permissions if principal.user_id in admins else frozenset(),
    )
    taker = Principal(
        target,
        Session(),
        None,
        standing.person(target).reach(),
        HUB_PERMISSIONS if target in admins else frozenset(),
    )
    return current, taker


def _member(
    user: User, tenant: TenantId, *, memberships: IReadMembershipRepository, hub_admins: IReadHubAdminRepository
) -> Member:
    return Member(
        user=user,
        tenant=tenant,
        role=memberships.role_in(tenant, user.user_id),
        hub_admin=hub_admins.is_hub_admin(user.user_id),
    )
