"""Additional authorization for writes steering work that can act on the hub."""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends

from winter_fleet.hub.api.narrowed import Viewed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.run_as import RequestRunAs
from winter_fleet.hub.auth.held import HeldWork
from winter_fleet.hub.auth.reach import Principal, Project
from winter_fleet.hub.auth.run_as import MayNotRunAs
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.chunk.model import Chunk, ChunkFacts
from winter_fleet.hub.domain.chunk.ports.facts import IReadChunkFactsRepository
from winter_fleet.hub.domain.graph.model import Graph, IReadGraphRepository
from winter_fleet.hub.domain.graph.reach import acts
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.wire.run_as import OUTRANKED_BY_WORK, OutrankedByWorkProblem


def require_held(kind: str, refusal: MayNotRunAs | None) -> None:
    if refusal is None:
        return
    area = (
        refusal.area.project_id if isinstance(refusal.area, Project) else "hub" if refusal.area == "hub" else "tenant"
    )
    verb = refusal.verb.value

    def problem(*, instance: str) -> OutrankedByWorkProblem:
        return OutrankedByWorkProblem(
            type=OUTRANKED_BY_WORK,
            title="Outranked by work",
            status=403,
            instance=instance,
            detail=f"This work requires {verb} in {area}.",
            run_as=kind,
            verb=verb,
            area=area,
        )

    raise ProblemHTTPException(problem)


@dataclass(frozen=True)
class Held:
    enabled: bool
    by: Principal
    work: HeldWork
    graphs: IReadGraphRepository
    facts: IReadChunkFactsRepository

    def _chunk_refusal(
        self,
        chunk: Chunk,
        destination: Graph | None = None,
        *,
        facts: ChunkFacts | None = None,
        transaction: LockedTransaction | None = None,
    ) -> MayNotRunAs | None:
        if not self.enabled or chunk.run_as == "builder":
            return None
        if facts is None:
            facts = self.facts.load_facts(chunk.chunk_id, transaction=transaction)
        if facts is None or not facts.promoted:
            return None

        def resolve(name: str) -> Graph | None:
            return self.graphs.get_enabled_by_name(name, transaction=transaction)

        pinned = self.graphs.get_many([chunk.graph_id], transaction=transaction).get(chunk.graph_id)
        for graph in (pinned, destination):
            if graph and acts(graph, resolve):
                return self.work.chunk_refusal(self.by, chunk, transaction=transaction)
        return None

    def chunk(self, chunk: Chunk, destination: Graph | None = None) -> None:
        require_held(chunk.run_as, self._chunk_refusal(chunk, destination))

    def locked_chunk(
        self, destination: Graph | None, current: Chunk, facts: ChunkFacts, transaction: LockedTransaction
    ) -> None:
        require_held(current.run_as, self._chunk_refusal(current, destination, facts=facts, transaction=transaction))

    def chunk_editable(self, chunk: Chunk) -> bool:
        return self._chunk_refusal(chunk) is None

    def require_chunk(self, chunk: Chunk, *, transaction: LockedTransaction | None = None) -> None:
        if self.enabled:
            require_held(chunk.run_as, self.work.chunk_refusal(self.by, chunk, transaction=transaction))

    def cadence(self, cadence: Cadence, *, transaction: LockedTransaction | None = None) -> None:
        if self.enabled:
            require_held(cadence.run_as, self.work.cadence_refusal(self.by, cadence, transaction=transaction))

    def cadence_editable(self, cadence: Cadence) -> bool:
        return not self.enabled or self.work.cadence_refusal(self.by, cadence) is None


@inject_sync
def held_access(
    choices: RequestRunAs,
    accountable: FromDishka[AccountablePeople],
    graphs: FromDishka[IReadGraphRepository],
    facts: FromDishka[IReadChunkFactsRepository],
) -> Held:
    work = HeldWork(choices.tenant, choices.service, choices.members, accountable)
    return Held(choices.enabled, choices.by, work, graphs, facts)


RequestHeld = Annotated[Held, Depends(held_access)]


def viewed_held(choices: RequestRunAs, reads: Viewed) -> Held:
    work = HeldWork(choices.tenant, choices.service, choices.members, reads.accountable)
    return Held(choices.enabled, choices.by, work, reads.chunk_views.graphs, reads.chunk_views.facts)


ViewedHeld = Annotated[Held, Depends(viewed_held)]
