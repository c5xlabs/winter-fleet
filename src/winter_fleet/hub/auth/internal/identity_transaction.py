"""SQLAlchemy adapter for the identity unit of work (package-private).

:meth:`IdentityTransactions.begin` opens one write transaction, takes the identity lock as its first statement, and
builds every identity repository over connections pinned to it: their ``read`` and ``write`` hand back that one
connection rather than opening their own, so nothing commits until the unit of work does, and every read a repository
makes follows the lock. A tenant-owned write joins the same transaction through :meth:`PinnedConnections.scoped` —
handed out as ``IdentityWrites.tenant_connections`` — whose connections are that tenant's builders over the one
connection, opened under the tenant's lock as any scoped write is.

The identity lock is the ``IDENTITY`` row of ``hub_locks``, taken by :func:`~winter_fleet.hub.store.locking.lock_hub`
(``bzh:store-exclusive-write``): a seeded row, where no identity table is guaranteed one
(``tests/component/hub/auth/test_identity_transaction.py::test_the_identity_lock_is_the_units_first_statement``). A unit
that also writes a tenant's lifecycle names ``hub=[HubLock.TENANT_LIFECYCLE]``; that lock follows ``IDENTITY`` before
any other statement. On SQLite the ``UPDATE`` takes the single writer lock before any read; on Postgres it queues every
other unit of work behind this one's commit, and each later statement reads what that commit wrote."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager

from winter_fleet.hub.auth.errors import RepoErrorFactory
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.internal.auth_facts_repository import AuthFactsRepository
from winter_fleet.hub.auth.internal.automation_repository import AutomationRepository
from winter_fleet.hub.auth.internal.device_request_repository import DeviceRequestRepository
from winter_fleet.hub.auth.internal.grant_repository import GrantRepository
from winter_fleet.hub.auth.internal.hub_admin_repository import HubAdminRepository
from winter_fleet.hub.auth.internal.identity_repository import IdentityRepository
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.internal.session_repository import SessionRepository
from winter_fleet.hub.auth.internal.superuser_bootstrap_repository import SuperuserBootstrapRepository
from winter_fleet.hub.auth.internal.user_repository import UserRepository
from winter_fleet.hub.auth.memberships import MemberReads
from winter_fleet.hub.domain.kernel.locks import HubLock
from winter_fleet.hub.domain.kernel.transactions import ReadTransaction, TransactionMisuse
from winter_fleet.hub.store.borrowed import BorrowedConnections, PinnedConnections
from winter_fleet.hub.store.errors import HubStoreConnections, HubStoreErrorFactory
from winter_fleet.hub.store.identity_acts import (
    adopt_identity_work,
    check_handover,
    count_work,
    move_work,
    record_identity_act,
    withdraw_starts,
)
from winter_fleet.hub.store.locking import lock_hub
from winter_fleet.hub.store.transactions import connection_in
from winter_fleet.hub.tenancy import StoreScope, TenantId


class IdentityTransactions:
    """Opens identity units of work over the hub store."""

    def __init__(
        self, store: HubStoreConnections, errors: RepoErrorFactory, store_errors: HubStoreErrorFactory
    ) -> None:
        self._store = store
        self._errors = errors
        self._store_errors = store_errors

    @contextmanager
    def authority_snapshot(
        self, tenant: TenantId, operation: str, transaction: ReadTransaction | None
    ) -> Generator[HubStoreConnections, None, None]:
        if transaction is None:
            with self._store.read_transaction(operation) as snapshot:
                yield snapshot
            return
        with connection_in(self._store.scoped(StoreScope(tenant)), transaction, operation) as conn:
            yield BorrowedConnections(conn, self._store_errors)

    @contextmanager
    def member_snapshot(
        self, tenant: TenantId, transaction: ReadTransaction | None = None
    ) -> Generator[MemberReads, None, None]:
        with self.authority_snapshot(tenant, "member_directory", transaction) as snapshot:
            yield MemberReads(
                memberships=MembershipRepository(snapshot),
                grants=GrantRepository(snapshot.scoped(StoreScope(tenant))),
                users=UserRepository(snapshot, self._errors),
                hub_admins=HubAdminRepository(snapshot),
                identities=IdentityRepository(snapshot, self._errors),
            )

    @contextmanager
    def begin(self, *, hub: Sequence[HubLock] = ()) -> Generator[IdentityWrites, None, None]:
        named = sorted(set(hub))
        if any(lock is not HubLock.TENANT_LIFECYCLE for lock in named):
            raise TransactionMisuse("an identity unit may name only the tenant lifecycle lock")
        with self._store.write("identity_transaction") as conn:
            lock_hub(conn, HubLock.IDENTITY)
            for lock in named:
                lock_hub(conn, lock)
            yield self._writes(PinnedConnections(conn, self._store_errors))

    def _writes(self, connections: PinnedConnections) -> IdentityWrites:
        return IdentityWrites(
            users=UserRepository(connections, self._errors),
            identities=IdentityRepository(connections, self._errors),
            sessions=SessionRepository(connections, self._errors),
            devices=DeviceRequestRepository(connections),
            memberships=MembershipRepository(connections),
            adopt_operator_work=lambda tenant, user_id, at: adopt_identity_work(
                connections.scoped(StoreScope(tenant)), user_id, at=at
            ),
            hub_admins=HubAdminRepository(connections),
            bootstrap=SuperuserBootstrapRepository(connections),
            auth_facts=AuthFactsRepository(connections),
            tenant_connections=connections.scoped,
            grants=lambda tenant: _grants(connections, tenant),
            record_act=lambda tenant, act: record_identity_act(connections.scoped(StoreScope(tenant)), act),
            withdraw_starts=lambda tenant, source, at: withdraw_starts(
                connections.scoped(StoreScope(tenant)), source, at
            ),
            count_work=lambda tenant, source, kind: count_work(connections.scoped(StoreScope(tenant)), source, kind),
            check_handover=lambda tenant, actor, source, target: check_handover(
                connections.scoped(StoreScope(tenant)),
                actor,
                source,
                target,
                AutomationRepository(connections.scoped(StoreScope(tenant))).grant_directory,
            ),
            move_work=lambda tenant, actor, source, target, kind, at: move_work(
                connections.scoped(StoreScope(tenant)),
                actor,
                source,
                target,
                kind,
                at,
                AutomationRepository(connections.scoped(StoreScope(tenant))).grant_directory,
            ),
        )


def _grants(connections: PinnedConnections, tenant: TenantId) -> GrantRepository:
    return GrantRepository(connections.scoped(StoreScope(tenant)))


_identity_transactions_conforms: type[IIdentityTransactions] = IdentityTransactions
