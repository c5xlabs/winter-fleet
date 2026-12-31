"""Named automation holders. Grant checks and use checks run inside the identity change's unit."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.grants import IReachListener, identity_refusal, may_act_as
from winter_fleet.hub.auth.identity_transaction import IIdentityTransactions
from winter_fleet.hub.auth.memberships import standing_in
from winter_fleet.hub.auth.reach import Area, AutomationIdentity, Grant, Principal, Project, Role, Tenant
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.kernel.transactions import ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.tenancy import StoreScope, TenantId


@domain_model
@dataclass(frozen=True)
class IdentityUse:
    kind: str
    id: str
    name: str


#: What acts as each of a tenant's named identities, by identity id; one nothing acts as may be absent.
type UsesReader = Callable[[TenantId, Sequence[str]], Mapping[str, Sequence[IdentityUse]]]


class IReadIdentityUses(Protocol):
    """What of one kind acts as an identity, read on a connection of its own."""

    def uses(self, tenant: TenantId, identity_ids: Sequence[str]) -> Mapping[str, Sequence[IdentityUse]]: ...


class IdentityUses:
    """Each subsystem that can act as an identity registers its lookup here."""

    def __init__(self) -> None:
        self._readers: list[UsesReader] = []

    def register(self, reader: UsesReader) -> None:
        self._readers.append(reader)

    def users(self, tenant: TenantId, identity_ids: Sequence[str]) -> dict[str, list[IdentityUse]]:
        """Everything acting as each of ``identity_ids``, by id."""
        found: dict[str, list[IdentityUse]] = {each: [] for each in identity_ids}
        for reader in self._readers:
            for identity_id, uses in reader(tenant, identity_ids).items():
                found[identity_id].extend(uses)
        return found


class IdentityInUse(Exception):
    def __init__(self, users: list[IdentityUse]) -> None:
        super().__init__("The identity is still in use.")
        self.users = users


class IdentityMissing(LookupError):
    """An identity or its project does not exist in the caller's reach."""


class RoleMissing(LookupError):
    """The requested role does not exist in this tenant."""


class IdentityNameTaken(Exception):
    """A live identity already has the requested name."""


@domain_model
@dataclass(frozen=True)
class IdentityListing:
    identity: AutomationIdentity
    project: tuple[str, str] | None
    users: list[IdentityUse]
    usable: bool
    assignable: list[str]
    revocable: bool


@domain_model
@dataclass(frozen=True)
class IdentityDirectory:
    identities: dict[str, AutomationIdentity]
    roles: dict[str, Role]
    projects: dict[str, tuple[str, str]]
    work: dict[str, list[IdentityUse]] = field(default_factory=dict[str, list[IdentityUse]])


class IAutomationRepository(Protocol):
    def directory(self, at: datetime, projects: frozenset[ProjectId] | None = None) -> IdentityDirectory: ...
    def save(
        self, old: AutomationIdentity | None, new: AutomationIdentity | None, user_id: str | None, at: datetime
    ) -> None: ...


@domain_model
@dataclass(frozen=True)
class IdentityChange:
    name: str | None
    role_id: str | None
    area: Tenant | Project | None


class AutomationIdentities:
    def __init__(
        self,
        transactions: IIdentityTransactions,
        repository: Callable[[ScopedConnections], IAutomationRepository],
        uses: IdentityUses,
        clock: IClock,
        reach: IReachListener,
        read_directory: Callable[[TenantId, frozenset[ProjectId] | None, ReadTransaction | None], IdentityDirectory],
        read_identity: Callable[[TenantId, str, ReadTransaction | None], AutomationIdentity | None],
    ) -> None:
        self._transactions = transactions
        self._repository = repository
        self._uses = uses
        self._clock = clock
        self._reach = reach
        self._read_directory = read_directory
        self._read_identity = read_identity

    def find(
        self, tenant: TenantId, identity_id: str, *, transaction: ReadTransaction | None = None
    ) -> AutomationIdentity | None:
        return self._read_identity(tenant, identity_id, transaction)

    def role(self, tenant: TenantId, role_id: str, *, transaction: ReadTransaction | None = None) -> Role | None:
        """The current role bounding a key that acts as its owner."""
        return self._read_directory(tenant, None, transaction).roles.get(role_id)

    def identities(
        self, tenant: TenantId, *, transaction: ReadTransaction | None = None
    ) -> dict[str, AutomationIdentity]:
        """The live identities and their full grants, without management or usage details."""
        return self._read_directory(tenant, None, transaction).identities

    def listing(
        self, tenant: TenantId, actor: Principal, projects: frozenset[ProjectId] | None
    ) -> list[IdentityListing]:
        directory = self._read_directory(tenant, projects, None)
        return self._describe(tenant, actor, list(directory.identities.values()), directory)

    def _describe(
        self, tenant: TenantId, actor: Principal, items: Sequence[AutomationIdentity], directory: IdentityDirectory
    ) -> list[IdentityListing]:
        uses = self._uses.users(tenant, [item.identity_id for item in items])
        return [
            _listing(actor, item, directory.work.get(item.identity_id, []) + uses[item.identity_id], directory)
            for item in items
        ]

    def change(
        self, tenant: TenantId, actor: Principal, identity_id: str | None, change: IdentityChange | None
    ) -> IdentityListing | None:
        """Create without an id, remove without a change, otherwise edit the current grant in place."""
        with self._transactions.begin() as writes:
            store = writes.tenant_connections(StoreScope(tenant))
            with store.write("lock_open_tenant"):
                pass
            repo = self._repository(store)
            at = self._clock.now()
            directory = repo.directory(at)
            actor = standing_in(writes, tenant).acting(actor)
            old = None if identity_id is None else directory.identities.get(identity_id)
            if identity_id is not None and old is None:
                raise IdentityMissing
            if old is not None:
                _check_area(actor, old.grant.area, directory)
                if refusal := identity_refusal(actor, old, None):
                    raise refusal
            if change is None:
                assert old is not None
                uses = self._uses.users(tenant, [old.identity_id])[old.identity_id]
                if users := directory.work.get(old.identity_id, []) + uses:
                    raise IdentityInUse(users)
                new = None
                subject = old
                kind = "identity.delete"
            else:
                key = identity_id or Id.mint_at(IdPrefix.AUTOMATION_IDENTITY, at).value
                new = _proposed(actor, directory, old, key, change)
                if old == new:
                    return self._describe(tenant, actor, [new], directory)[0]
                subject = new
                kind = "identity.create" if old is None else "identity.edit"
            area = subject.grant.area
            act = act_by(
                actor,
                kind,
                Permission.USER_MANAGE,
                Subject("identity", subject.identity_id, subject.name),
                project_id=area.project_id if isinstance(area, Project) else None,
                chunk_id=None,
                at=at,
            )
            repo.save(old, new, act.user_id, at)
            writes.record_act(tenant, act)
            result = None if new is None else self._describe(tenant, actor, [new], directory)[0]
        if old is not None and (new is None or old.grant != new.grant):
            self._reach.reach_changed(tenant, old.identity_id)
        return result


def _listing(
    actor: Principal, item: AutomationIdentity, users: list[IdentityUse], directory: IdentityDirectory
) -> IdentityListing:
    area = item.grant.area
    return IdentityListing(
        item,
        directory.projects[area.project_id] if isinstance(area, Project) else None,
        users,
        may_act_as(actor, item),
        [role.role_id for role in directory.roles.values() if identity_refusal(actor, item, (role, area)) is None],
        not users and identity_refusal(actor, item, None) is None,
    )


def _check_area(actor: Principal, area: Area, directory: IdentityDirectory) -> None:
    if isinstance(area, Project) and (
        area.project_id not in directory.projects or not actor.reach.covers(area.project_id)
    ):
        raise IdentityMissing


def _proposed(
    actor: Principal, directory: IdentityDirectory, old: AutomationIdentity | None, key: str, change: IdentityChange
) -> AutomationIdentity:
    name, role_id, area = change.name, change.role_id, change.area
    if old is not None:
        name = name or old.name
        role_id = role_id or old.grant.role.role_id
        area = area or old.grant.area
    assert name and role_id and area is not None
    _check_area(actor, area, directory)
    role = directory.roles.get(role_id)
    if role is None:
        raise RoleMissing
    if refusal := identity_refusal(actor, old, (role, area)):
        raise refusal
    if any(item.name == name and item.identity_id != key for item in directory.identities.values()):
        raise IdentityNameTaken
    return AutomationIdentity(key, name, Grant(key, area, role))
