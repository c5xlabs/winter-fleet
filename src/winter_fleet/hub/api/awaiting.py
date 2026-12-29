"""Render a missing membership without naming anyone unless detail supplies the person."""

from collections.abc import Iterable, Mapping
from datetime import datetime

from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api.graph_names import GraphNames
from winter_fleet.hub.domain.chunk.model import Chunk, ChunkFacts
from winter_fleet.hub.domain.chunk.ports.route import IReadChunkRouteRepository
from winter_fleet.hub.domain.execution.completion import NextStep
from winter_fleet.hub.domain.execution.eligibility import requires_hub_access
from winter_fleet.hub.domain.kernel.transactions import ReadTransaction
from winter_fleet.wire.act import AwaitingPersonView, PersonRef


def awaiting_view(
    missing: Mapping[str, datetime | None], key: str, person: PersonRef | None = None
) -> AwaitingPersonView | None:
    if key not in missing:
        return None
    since = missing[key]
    return AwaitingPersonView(since=iso_utc(since) if since is not None else None, person=person)


def runner_waits(
    routes: IReadChunkRouteRepository,
    chunks: Iterable[tuple[Chunk, ChunkFacts]],
    names: GraphNames,
    *,
    transaction: ReadTransaction | None = None,
) -> set[str]:
    """A released or held visit waits until a new start, unless its access requirement changes."""
    candidates = [
        chunk.chunk_id
        for chunk, facts in chunks
        if chunk.run_as != "builder"
        and (graph := names.graph(chunk.graph_id)) is not None
        and requires_hub_access(chunk, graph)
        and NextStep.of(graph, facts.current_node_id() or graph.entry_node_id).starts_runner_visit()
    ]
    return routes.waiting_routes(candidates, transaction=transaction) if candidates else set()
