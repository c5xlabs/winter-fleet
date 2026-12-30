"""Tenant key management. Recheck the person's standing under the identity lock."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.key_state import KeyState
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.automation import IdentityDirectory
from winter_fleet.hub.auth.grants import IReachListener, TenantStanding, VerbLacked
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.keys import (
    AccessKey,
    ActsAs,
    AsPerson,
    BeyondPerson,
    Ended,
    KeyRefusal,
    KeyToken,
    MayNotActAs,
    NewKey,
    SignInNeeded,
    creation_refusal,
    default_days,
    grant_refusal,
)
from winter_fleet.hub.auth.keys import reach_of as key_reach
from winter_fleet.hub.auth.memberships import standing_in
from winter_fleet.hub.auth.reach import TENANT, AutomationIdentity, Grant, Principal, Project, Session, Tenant, reach_of
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.tenancy import StoreScope, TenantClosed, TenantId, UnknownTenant


def key_state(key: AccessKey, now: datetime) -> KeyState:
    if key.ended:
        return "ended"
    if key.expires_at <= now:
        return "expired"
    return "expiring-soon" if key.expires_at <= now + timedelta(days=14) else "live"


class IKeyStore(Protocol):
    def limit(self) -> int: ...
    def recent(
        self, since: datetime, owner: str | None, key_id: str | None = None
    ) -> list[tuple[AccessKey, datetime | None]]: ...
    def get(self, key_id: str) -> AccessKey | None: ...
    def add(self, key: AccessKey, token_hash: str) -> None: ...
    def end(self, key_id: str, end: Ended) -> None: ...


KeyStores = Callable[[ScopedConnections], IKeyStore]


class KeyMissing(LookupError):
    """The target is absent or belongs to someone else."""


class KeyActorMissing(KeyMissing):
    """The requested role or automation identity does not exist."""


class KeyRefused(Exception):
    def __init__(self, reason: KeyRefusal, missing: VerbLacked | None = None) -> None:
        self.reason = reason
        self.missing = missing


@domain_model
@dataclass(frozen=True)
class KeyListing:
    directory: IdentityDirectory
    now: datetime
    rows: list[tuple[AccessKey, datetime | None]]


def _resolve(directory: IdentityDirectory, owner: str, choice: ActsAs) -> Grant | AutomationIdentity:
    if isinstance(choice, AsPerson):
        if isinstance(choice.area, Project) and choice.area.project_id not in directory.projects:
            raise KeyMissing
        role = directory.roles.get(choice.role_id)
        if role is None:
            raise KeyActorMissing
        return Grant(owner, choice.area, role)
    identity = directory.identities.get(choice.identity_id)
    if identity is None:
        raise KeyActorMissing
    return identity


@domain_model
@dataclass(frozen=True)
class KeyChoices:
    directory: IdentityDirectory
    roles: dict[str, list[Tenant | Project]]
    identities: list[str]
    longest_days: int
    default_days: int


class KeyManagement:
    def __init__(
        self,
        transactions: IIdentityTransactions,
        clock: IClock,
        listener: IReachListener,
        repository: KeyStores,
        directory: Callable[[ScopedConnections], IdentityDirectory],
        read: Callable[[TenantId, str | None, datetime, str | None], KeyListing],
        choices: Callable[[TenantId], tuple[IdentityDirectory, int]],
    ) -> None:
        self._transactions = transactions
        self._clock = clock
        self._listener = listener
        self._repository = repository
        self._directory = directory
        self._read = read
        self._choices = choices

    def choices(self, tenant: TenantId, actor: Principal) -> KeyChoices:
        directory, limit = self._choices(tenant)
        areas: list[Tenant | Project] = [TENANT, *(Project(ProjectId(pid)) for pid in directory.projects)]
        roles: dict[str, list[Tenant | Project]] = {}
        for role in directory.roles.values():
            allowed = [area for area in areas if grant_refusal(actor, Grant(actor.user_id, area, role)) is None]
            if allowed:
                roles[role.role_id] = allowed
        identities = [item.identity_id for item in directory.identities.values() if grant_refusal(actor, item) is None]
        return KeyChoices(directory, roles, identities, limit, default_days(limit))

    def listing(self, tenant: TenantId, owner: str | None, *, key_id: str | None = None) -> KeyListing:
        result = self._read(tenant, owner, self._clock.now(), key_id)
        result.rows.sort(key=lambda row: key_state(row[0], result.now) in ("expired", "ended"))
        return result

    def create(
        self,
        tenant: TenantId,
        actor: Principal,
        name: str,
        choice: ActsAs,
        days: int | None,
        replaces: str | None,
    ) -> tuple[KeyListing, KeyToken]:
        if type(actor.via) is not Session:
            raise KeyRefused(SignInNeeded())
        with self._transactions.begin() as writes:
            store = writes.tenant_connections(StoreScope(tenant))
            with store.write("lock_open_tenant"):
                pass
            standing = standing_in(writes, tenant)
            if not standing.person(actor.user_id).member:
                raise KeyMissing
            actor = standing.acting(actor)
            result = self._create(writes, store, tenant, actor, name, choice, days, replaces, issue=True)
            assert result is not None
            return result

    def device(
        self,
        writes: IdentityWrites,
        tenant: TenantId,
        user_id: str,
        name: str,
        choice: ActsAs,
        days: int | None,
        replaces: str | None,
        *,
        issue: bool,
    ) -> tuple[KeyListing, KeyToken] | None:
        """Judge the approver's current grants at both approval and redemption. Only redemption issues a key."""
        if writes.users.get(user_id) is None:
            raise KeyMissing
        store = writes.tenant_connections(StoreScope(tenant))
        try:
            with store.write("lock_open_tenant"):
                pass
        except (TenantClosed, UnknownTenant) as exc:
            raise KeyMissing from exc
        person = standing_in(writes, tenant).person(user_id)
        if not person.member:
            raise KeyMissing
        actor = Principal(user_id, Session(), None, person.reach(), frozenset())
        return self._create(writes, store, tenant, actor, name, choice, days, replaces, issue=issue)

    def _create(
        self,
        writes: IdentityWrites,
        store: ScopedConnections,
        tenant: TenantId,
        actor: Principal,
        name: str,
        choice: ActsAs,
        days: int | None,
        replaces: str | None,
        *,
        issue: bool,
    ) -> tuple[KeyListing, KeyToken] | None:
        repo = self._repository(store)
        directory = self._directory(store)
        grant = _resolve(directory, actor.user_id, choice)
        now = self._clock.now()
        limit = repo.limit()
        lifetime = default_days(limit) if days is None else days
        live = tuple(k for k, _ in repo.recent(now, actor.user_id) if not k.ended and k.expires_at > now)
        if replaces is not None and not any(k.key_id == replaces and k.name == name for k in live):
            raise KeyMissing
        refusal = creation_refusal(actor, NewKey(name, lifetime, grant, replaces, live), limit)
        if isinstance(refusal, (BeyondPerson, MayNotActAs)):
            target = grant if isinstance(grant, Grant) else grant.grant
            missing = reach_of([target]).verbs_in(target.area) - actor.reach.verbs_in(target.area)
            raise KeyRefused(refusal, VerbLacked(missing, target.area))
        if refusal:
            raise KeyRefused(refusal)
        if not issue:
            return None
        token = KeyToken.mint()
        key = AccessKey(
            Id.mint_at(IdPrefix.ACCESS_KEY, now).value,
            actor.user_id,
            name,
            token.plaintext[-4:],
            choice,
            now,
            now + timedelta(days=lifetime),
            None,
        )
        repo.add(key, token.hash)
        writes.record_act(
            tenant,
            act_by(actor, "key.create", None, Subject("key", key.key_id, name), project_id=None, chunk_id=None, at=now),
        )
        return KeyListing(directory, now, [(key, None)]), token

    def current_actor(
        self, store: ScopedConnections, standing: TenantStanding, actor: Principal, now: datetime
    ) -> Principal:
        """Bound admission by the live grant and owner in the caller's locked transaction."""
        admitted = actor.access_key()
        if admitted is None:
            return standing.acting(actor)
        current = self._repository(store).get(admitted.key_id)
        if current is None or current.user_id != actor.user_id or current.ended or current.expires_at <= now:
            raise KeyMissing
        person = standing.person(actor.user_id)
        if not person.member:
            raise KeyMissing
        grant = _resolve(self._directory(store), actor.user_id, current.acts_as)
        if isinstance(grant, Grant):
            identity = None
            bounded = key_reach(current, person.reach(), None, grant.role)
        else:
            identity = grant
            bounded = key_reach(current, person.reach(), reach_of([identity.grant]), None)
        return replace(actor, via=current, identity=identity, reach=actor.reach.meet(bounded))

    def revoke(self, tenant: TenantId, actor: Principal, key_id: str, *, named_key_id: str | None = None) -> None:
        with self._transactions.begin() as writes:
            store = writes.tenant_connections(StoreScope(tenant))
            with store.write("lock_open_tenant"):
                pass
            repo = self._repository(store)
            key = repo.get(key_id)
            standing = standing_in(writes, tenant)
            person = standing.person(actor.user_id)
            if not person.member:
                raise KeyMissing
            now = self._clock.now()
            if named_key_id is not None:
                # A 404 alone cannot tell the caller whether an exact ID exists. Check
                # that and the expected personal name match under the same write lock.
                if key is not None or type(actor.via) is not Session:
                    raise KeyMissing
                matches = [
                    candidate
                    for candidate, _ in repo.recent(now, actor.user_id)
                    if candidate.name == key_id and not candidate.ended and candidate.expires_at > now
                ]
                if len(matches) != 1 or matches[0].key_id != named_key_id:
                    raise KeyMissing
                key = matches[0]
                key_id = key.key_id
            if key is None:
                raise KeyMissing
            actor = self.current_actor(store, standing, actor, now)
            own = type(actor.via) is Session and key.user_id == actor.user_id
            if not own and Permission.USER_MANAGE not in actor.reach.verbs_in(TENANT):
                raise KeyMissing
            if key.ended or key.expires_at <= now:
                return
            repo.end(key_id, Ended("revoked", actor.user_id, now))
            writes.record_act(
                tenant,
                act_by(
                    actor,
                    "key.revoke",
                    None if own else Permission.USER_MANAGE,
                    Subject("key", key_id, key.name),
                    project_id=None,
                    chunk_id=None,
                    at=now,
                ),
            )
        self._listener.reach_changed(tenant, key_id)
