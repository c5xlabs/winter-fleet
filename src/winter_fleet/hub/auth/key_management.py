"""Tenant key management. Recheck the person's standing under the identity lock."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.automation import IdentityDirectory
from winter_fleet.hub.auth.grants import IReachListener, VerbLacked
from winter_fleet.hub.auth.identity_transaction import IIdentityTransactions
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
)
from winter_fleet.hub.auth.memberships import standing_in
from winter_fleet.hub.auth.reach import TENANT, AutomationIdentity, Grant, Principal, Project, Session, reach_of
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.tenancy import StoreScope, TenantId

type KeyState = Literal["live", "expiring-soon", "expired", "ended"]


def key_state(key: AccessKey, now: datetime) -> KeyState:
    if key.ended:
        return "ended"
    if key.expires_at <= now:
        return "expired"
    return "expiring-soon" if key.expires_at <= now + timedelta(days=14) else "live"


class IKeyStore(Protocol):
    def limit(self) -> int: ...
    def recent(self, since: datetime, owner: str | None) -> list[tuple[AccessKey, datetime | None]]: ...
    def get(self, key_id: str) -> AccessKey | None: ...
    def add(self, key: AccessKey, token_hash: str) -> None: ...
    def end(self, key_id: str, end: Ended) -> None: ...


class KeyMissing(LookupError):
    """The target is absent or belongs to someone else."""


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
            raise KeyMissing
        return Grant(owner, choice.area, role)
    identity = directory.identities.get(choice.identity_id)
    if identity is None:
        raise KeyMissing
    return identity


class KeyManagement:
    def __init__(
        self,
        transactions: IIdentityTransactions,
        clock: IClock,
        listener: IReachListener,
        repository: Callable[[ScopedConnections], IKeyStore],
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
        self.choices = choices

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
            repo = self._repository(store)
            directory = self._directory(store)
            grant = _resolve(directory, actor.user_id, choice)
            now = self._clock.now()
            limit = repo.limit()
            lifetime = min(90, limit) if days is None else days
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
                act_by(
                    actor, "key.create", None, Subject("key", key.key_id, name), project_id=None, chunk_id=None, at=now
                ),
            )
            return KeyListing(directory, now, [(key, None)]), token

    def revoke(self, tenant: TenantId, actor: Principal, key_id: str) -> None:
        with self._transactions.begin() as writes:
            store = writes.tenant_connections(StoreScope(tenant))
            with store.write("lock_open_tenant"):
                pass
            repo = self._repository(store)
            key = repo.get(key_id)
            standing = standing_in(writes, tenant)
            if key is None or not standing.person(actor.user_id).member:
                raise KeyMissing
            actor = standing.acting(actor)
            own = type(actor.via) is Session and key.user_id == actor.user_id
            if not own and Permission.USER_MANAGE not in actor.reach.verbs_in(TENANT):
                raise KeyMissing
            if key.ended:
                return
            now = self._clock.now()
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
