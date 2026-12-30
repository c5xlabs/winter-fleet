"""Tenant-wide work affected by a graph change, including work outside the editor's view."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends

from winter_fleet.hub.api.held import Held, RequestHeld
from winter_fleet.hub.api.request_graphs import RequestGraphs
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.held import HeldWork
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.cadence.ports import IReadCadenceRepository
from winter_fleet.hub.domain.chunk.ports.facts import IReadChunkFactsRepository
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.domain.garden.routines import IReadRoutineRepository
from winter_fleet.hub.domain.graph.model import Graph, GraphCheck, IReadGraphRepository, Mints
from winter_fleet.hub.domain.graph.reach import acts, reachable
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.tenancy import StoreScope, TenantId


@dataclass
class HeldGraphs:
    held: Held
    graphs: IReadGraphRepository
    chunks: IReadChunkRecordRepository
    cadences: IReadCadenceRepository
    routines: IReadRoutineRepository

    def default(self, before: str, after: str, transaction: LockedTransaction | None = None) -> None:
        if self.held.enabled:
            for graph in self.graphs.get_enabled_by_names([before, after], transaction=transaction).values():
                self.check(graph, transaction=transaction)

    def check(self, graph: Graph, *, transaction: LockedTransaction | None, retiring: bool = False) -> None:
        if not self.held.enabled:
            return
        reads = RequestGraphs.holding(self.graphs, graph, transaction=transaction)
        resolve = cache(reads.get_enabled_by_name)
        current = resolve(graph.name)
        versions = [graph, current]
        # Retiring the effective mint can expose a previously superseded acting version.
        if retiring and current is not None and current.graph_id == graph.graph_id:
            retired = self.graphs.retired_graph_ids(transaction=transaction) | {graph.graph_id}
            fallback = Mints.of(
                self.graphs.list_summaries(transaction=transaction), retired_ids=retired
            ).newest_by_name.get(graph.name)
            if fallback is not None:
                versions.append(reads.get(fallback.graph.graph_id))
        if not any(version is not None and acts(version, resolve) for version in versions):
            return

        @cache
        def reaches(graph_id: str) -> bool:
            root = reads.get(graph_id)
            return root is not None and graph.name in reachable(root, resolve)

        chunks = [chunk for chunk in self.chunks.list_all(transaction=transaction) if chunk.run_as != "builder"]
        reads.get_many([chunk.graph_id for chunk in chunks])
        for chunk in chunks:
            if reaches(chunk.graph_id):
                self.held.require_chunk(chunk, transaction=transaction)

        routines = {(r.project_id, r.slug): r.graph_name for r in self.routines.list_all(transaction=transaction)}
        for cadence in self.cadences.list_all(transaction=transaction):
            if cadence.run_as == "builder":
                continue
            for chore in cadence.chores:
                name = routines.get((cadence.project_id, chore.spec.routine_slug))
                if name is None:
                    continue
                if name == graph.name or ((root := resolve(name)) is not None and reaches(root.graph_id)):
                    self.held.cadence(cadence, transaction=transaction)
                    break


@inject_sync
def held_graphs(
    held: RequestHeld,
    graphs: FromDishka[IReadGraphRepository],
    chunks: FromDishka[IReadChunkRecordRepository],
    cadences: FromDishka[IReadCadenceRepository],
    routines: FromDishka[IReadRoutineRepository],
) -> HeldGraphs:
    return HeldGraphs(held, graphs, chunks, cadences, routines)


RequestHeldGraphs = Annotated[HeldGraphs, Depends(held_graphs)]


@dataclass(frozen=True)
class SyncAuthority:
    """Authorize a hub-level graph sync against the work of this tenant."""

    scope: StoreScope
    identities: AutomationIdentities
    members: TenantMembers
    accountable: AccountablePeople
    graphs: IReadGraphRepository
    facts: IReadChunkFactsRepository
    chunks: IReadChunkRecordRepository
    cadences: IReadCadenceRepository
    routines: IReadRoutineRepository

    def check_for(self, actor: ResolvedIdentity) -> GraphCheck:
        work = HeldWork(self.scope.tenant, self.identities, self.members, self.accountable)
        # A step retains its issued grant. A hub session needs its own reach in each target tenant.
        by = actor.principal() if actor.tenant is not None else work.person(actor.user_id)
        held = Held(True, by, work, self.graphs, self.facts)
        return HeldGraphs(held, self.graphs, self.chunks, self.cadences, self.routines).check


class TenantSyncChecks:
    """Open a graph check only for the tenant currently being reconciled."""

    def __init__(self) -> None:
        self._open: Callable[[TenantId], SyncAuthority] | None = None

    def bind(self, open: Callable[[TenantId], SyncAuthority]) -> None:
        self._open = open

    def check_for(self, actor: ResolvedIdentity, tenant: TenantId) -> GraphCheck:
        assert self._open is not None
        return self._open(tenant).check_for(actor)
