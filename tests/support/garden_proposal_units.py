"""A real hub unit holding garden proposals' keys, for a test driving a proposal or closure store write directly, and
the queue such a test hands the garden's services."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from winter_fleet.hub.domain.garden.proposals.model import GardenProposal, garden_proposal_lock
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.sentinels.wakes import Cause
from winter_fleet.hub.store.internal.garden_proposal_store import GardenProposalStore
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import HubTransactions


@contextmanager
def proposal_unit(connections: ScopedConnections, *proposal_ids: str) -> Generator[LockedTransaction]:
    """One committed unit declaring every :func:`garden_proposal_lock` of ``proposal_ids``."""
    with HubTransactions(connections).begin() as unit:
        yield unit.lock_set(keys=[garden_proposal_lock(proposal_id) for proposal_id in proposal_ids])


class SeededProposals(GardenProposalStore):
    """The proposal store, seeding a proposal in a unit of its own."""

    def __init__(self, store: ScopedConnections) -> None:
        super().__init__(store)
        self._connections = store

    def seed(self, proposal_id: str, **fields: Any) -> GardenProposal:
        with proposal_unit(self._connections, proposal_id) as unit:
            return self.create(proposal_id, transaction=unit, **fields)


class RecordedWakes:
    """A queue that wakes nothing, recording each cause with the unit it was queued in."""

    def __init__(self) -> None:
        self.queued: list[tuple[Cause, datetime, LockedTransaction]] = []

    def queue(self, cause: Cause, *, at: datetime, transaction: LockedTransaction) -> int:
        self.queued.append((cause, at, transaction))
        return 0
