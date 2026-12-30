"""Cross-graph edges resolve by name, even when the starting mint is pinned by id."""

from collections.abc import Callable, Iterator

from winter_fleet.hub.domain.graph.model import Graph

type ResolveGraph = Callable[[str], Graph | None]


def _walk(graph: Graph, resolve: ResolveGraph) -> Iterator[Graph]:
    yield graph
    pending = graph.cross_graph_targets()
    resolved: set[str] = set()
    while pending:
        name = pending.pop()
        if name in resolved:
            continue
        resolved.add(name)
        target = resolve(name)
        if target is not None and target.graph_id != graph.graph_id:
            yield target
            pending.extend(target.cross_graph_targets())


def reachable(graph: Graph, resolve: ResolveGraph) -> frozenset[str]:
    """Include named targets even when they have no enabled version yet."""
    names = {graph.name}
    for mint in _walk(graph, resolve):
        names.update(mint.cross_graph_targets())
    return frozenset(names)


def acts(graph: Graph, resolve: ResolveGraph) -> bool:
    return any(node.acts_on_hub for mint in _walk(graph, resolve) for node in mint.nodes)
