"""GraphLifecycleService (unit tier) — the operator's retire/re-enable brake over one
specific ``graph_id``, facts only.

A fake stands in for the store — only ``record_lifecycle`` and ``is_retired`` are implemented;
every other seam raises loudly if called (``bzh:domain-core`` — no store, no tokens).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

from tests.support.acts import RecordedActs, person
from tests.support.fake_transactions import FakeTransactions
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.hub.domain.graph.lifecycle import GraphLifecycleService
from winter_fleet.hub.domain.graph.model import Graph, IWriteGraphRepository, graph_name_lock

_T0 = datetime(2026, 1, 1, tzinfo=UTC)
_GRAPH = Graph(graph_id="gr_1", name="alpha", entry_node_id="nd_1", nodes=[], edges=[], created_at=_T0)


@dataclass
class _FakeGraphRepo:
    """Only ``record_lifecycle`` and the read beside it are live; anything else is a bug."""

    recorded: list[tuple[str, bool, str, datetime]] = field(default_factory=list[tuple[str, bool, str, datetime]])
    tokens: list[object] = field(default_factory=list[object])

    def record_lifecycle(self, graph_id: str, *, retired: bool, at: datetime, by: str, transaction: object) -> None:
        self.recorded.append((graph_id, retired, by, at))
        self.tokens.append(transaction)

    def is_retired(self, graph_id: str, *, transaction: object) -> bool:
        return next((retired for named, retired, *_ in reversed(self.recorded) if named == graph_id), False)

    def __getattr__(self, name: str) -> Any:
        raise NotImplementedError(f"GraphLifecycleService should not touch {name!r}")


def _as_write_repo(repo: _FakeGraphRepo) -> IWriteGraphRepository:
    """Assert the fake satisfies the Protocol GraphLifecycleService depends on (see module docstring)."""
    return cast(IWriteGraphRepository, repo)


def test_retire_records_a_retired_true_fact() -> None:
    clock = FixedClock(instant=_T0)
    repo = _FakeGraphRepo()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo), clock=clock, transactions=FakeTransactions().as_port(), acts=RecordedActs()
    )

    service.retire(_GRAPH, by=person("operator"))

    assert repo.recorded == [("gr_1", True, "operator", _T0)]


def test_enable_records_a_retired_false_fact_and_its_act() -> None:
    clock = FixedClock(instant=_T0)
    repo, acts = _FakeGraphRepo(), RecordedActs()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo), clock=clock, transactions=FakeTransactions().as_port(), acts=acts
    )
    service.retire(_GRAPH, by=person("operator"))

    service.enable(_GRAPH, by=person("operator"))

    assert repo.recorded[1:] == [("gr_1", False, "operator", _T0)]
    assert acts.kinds == ["graph.retire", "graph.enable"]


def test_a_repeated_retire_or_an_enable_of_a_live_graph_writes_no_fact_and_no_act() -> None:
    repo, acts = _FakeGraphRepo(), RecordedActs()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo),
        clock=FixedClock(instant=_T0),
        transactions=FakeTransactions().as_port(),
        acts=acts,
    )

    service.enable(_GRAPH, by=person("operator"))
    assert (repo.recorded, acts.acts) == ([], [])
    service.retire(_GRAPH, by=person("operator"))
    service.retire(_GRAPH, by=person("operator"))

    assert repo.recorded == [("gr_1", True, "operator", _T0)]
    assert acts.kinds == ["graph.retire"]


def test_set_by_is_carried_onto_the_recorded_fact() -> None:
    clock = FixedClock(instant=_T0)
    repo = _FakeGraphRepo()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo), clock=clock, transactions=FakeTransactions().as_port(), acts=RecordedActs()
    )

    service.retire(_GRAPH, by=person("paul"))

    assert repo.recorded == [("gr_1", True, "paul", _T0)]


def test_retire_uses_the_injected_clock_not_the_wall_clock() -> None:
    later = datetime(2026, 6, 1, tzinfo=UTC)
    clock = FixedClock(instant=later)
    repo = _FakeGraphRepo()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo), clock=clock, transactions=FakeTransactions().as_port(), acts=RecordedActs()
    )

    service.retire(_GRAPH, by=person("operator"))

    assert repo.recorded == [("gr_1", True, "operator", later)]


def test_retire_and_enable_each_record_through_one_unit_locking_the_graph_name() -> None:
    """Both brakes serialize with a mint decision on the name: one unit each, declaring exactly the name lock, and
    the fact is recorded through that unit's token."""
    repo = _FakeGraphRepo()
    units = FakeTransactions()
    service = GraphLifecycleService(
        graphs=_as_write_repo(repo), clock=FixedClock(instant=_T0), transactions=units, acts=RecordedActs()
    )

    service.retire(_GRAPH, by=person("operator"))
    service.enable(_GRAPH, by=person("operator"))

    assert units.locked_keys == [[graph_name_lock("alpha")], [graph_name_lock("alpha")]]
    assert units.locked_chunks == [[], []]
    assert all(token is not None for token in repo.tokens)
