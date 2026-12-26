"""Record an act on the tenant connection pinned to an identity unit of work."""

from winter_fleet.hub.domain.accountability.model import Act
from winter_fleet.hub.store.internal.act_store import ActStore
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import HubTransactions


def record_identity_act(store: ScopedConnections, act: Act) -> None:
    with HubTransactions(store).begin() as transaction:
        ActStore(store).record(act, transaction=transaction.lock_set())
