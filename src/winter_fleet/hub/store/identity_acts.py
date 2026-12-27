"""Record an act on the tenant connection pinned to an identity unit of work."""

from datetime import datetime

from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.store.internal.accountable_rows import adopt_operator_work
from winter_fleet.hub.store.internal.act_store import pinned_act_writer
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import tenant_transactions


def record_identity_act(store: ScopedConnections, act: Act) -> None:
    with tenant_transactions(store).begin() as transaction:
        pinned_act_writer(store).record(act, transaction=transaction.lock_set())


def adopt_identity_work(store: ScopedConnections, user_id: str, *, at: datetime) -> None:
    """Adopt the operator's work on the identity transaction's pinned tenant connection."""
    adopt_operator_work(store, user_id, at=at)
