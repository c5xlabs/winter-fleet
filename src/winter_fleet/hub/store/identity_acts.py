"""Record an act on the tenant connection pinned to an identity unit of work."""

from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.store.internal.act_store import pinned_act_writer
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import tenant_transactions


def record_identity_act(store: ScopedConnections, act: Act) -> None:
    with tenant_transactions(store).begin() as transaction:
        pinned_act_writer(store).record(act, transaction=transaction.lock_set())
