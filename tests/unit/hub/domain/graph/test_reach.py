"""The starting mint is pinned; each cross-graph edge resolves its target by name."""

from datetime import UTC, datetime

from winter_fleet.foundation.node_steps import Executor, JudgedBy, SessionMode
from winter_fleet.hub.domain.graph.model import Edge, Graph, Node
from winter_fleet.hub.domain.graph.reach import acts, reachable


def _graph(name: str, *targets: str, acting: bool = False) -> Graph:
    node = Node(
        "start",
        name,
        "start",
        Executor.RUNNER,
        "work",
        [],
        [],
        SessionMode.FRESH,
        JudgedBy.WORKER,
        None,
        None,
        acts_on_hub=acting,
    )
    edges = [Edge("start", target, f"graph:{target}", target_graph=target) for target in targets]
    return Graph(name, name, "start", [node], edges, datetime(2026, 1, 1, tzinfo=UTC))


def test_reach_ends_on_cycles_and_excludes_unrelated_graphs() -> None:
    root = _graph("a", "b")
    graphs = {"a": root, "b": _graph("b", "c"), "c": _graph("c", "a", "missing"), "other": _graph("other", acting=True)}
    assert reachable(root, graphs.get) == {"a", "b", "c", "missing"}
    assert not acts(root, graphs.get)
    graphs["missing"] = _graph("missing", acting=True)
    assert acts(root, graphs.get)
