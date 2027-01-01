"""A hub whose chunks' own events wake a sentinel, and each act that records one of those events."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import sqlalchemy as sa
from sqlalchemy import event

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.flow_driver_world import World
from tests.support.scaffolding import (
    default_project,
    hub_store_connections,
    pointer_token,
    report_escalation,
    report_question,
)
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, definition
from winter_fleet.foundation.escalation_causes import EscalationCause
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.domain.actions.effects import ActionEscalation, Pass
from winter_fleet.hub.store import schema as s

AWAITING = "chunk.awaiting-promotion"
ESCALATED = "chunk.escalated"
DELIVERED = "chunk.delivered"
ASKED = "question.asked"
GATE = "gate.opened"
EVENTS = (WAKES_ON_PROPOSAL, AWAITING, ESCALATED, DELIVERED, ASKED, GATE)

_CHOICES = """
        fail:
          description: Incomplete.
          to: build
"""
_HEAD = """
name: default
entry: build
nodes:
  build:
    executor: runner
    prompt: Build the change.
    judgement:
      prompt: Assess the build.
      choices:
        pass:
          description: Complete and green.
"""
#: ``build`` passes straight to ``done``.
TO_DONE = f"{_HEAD}          to: done{_CHOICES}"
#: ``build`` passes to a person's gate, whose ``stuck`` escalates.
TO_GATE = f"""{_HEAD}          to: signoff{_CHOICES}
  signoff:
    executor: runner
    judgement:
      by: human
      choices:
        approve:
          description: Ship it.
          to: done
        stuck:
          description: Nobody can say.
          to: escalate
"""


class EventWorld(World):
    """A hub with sign-in off, and two sentinels told apart by whether they list one event."""

    def __init__(self, root: Path, *, on: bool = True) -> None:
        flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "sentinels": on}).flags
        super().__init__(root, flags=flags)
        self.project = default_project(self.hub.engine)
        self.failed_wakes = 0

    def ok(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        answer = self.hub.client.request(method, path, json=body)
        assert answer.status_code < 300, f"{path}: {answer.text}"
        return answer.json() if answer.content else None

    def listen(self, kind: str) -> None:
        """Define ``listener`` for ``kind`` alone, and ``other`` for every event but it."""
        admin = next(role["role_id"] for role in self.ok("GET", "/api/roles") if role["builtin"] == "admin")
        self.ok("POST", "/api/identities", {"name": "keeper", "role_id": admin, "area": {"kind": "tenant"}})
        self.ok("PUT", "/api/sentinels", definition("listener", wake=[kind]))
        self.ok("PUT", "/api/sentinels", definition("other", wake=[each for each in EVENTS if each != kind]))

    def queue(self, sentinel: str = "listener") -> list[dict[str, Any]]:
        return [wake for seat in self.ok("GET", f"/api/sentinels/{sentinel}")["seats"] for wake in seat["queue"]]

    def the_wake(self, kind: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """The subject and step of the one wake queued, which is ``listener``'s."""
        assert self.queue("other") == []
        [wake] = self.queue()
        assert (wake["kind"], wake["project"]["project_id"]) == (kind, self.project)
        return wake["subject"], wake["step"]

    def ingest(self, ref: str = "1") -> str:
        body = {"tokens": [pointer_token({"source": "default", "ref": ref})]}
        return self.ok("POST", "/api/chunks", body)["chunk_id"]

    def land(self, chunk_id: str) -> None:
        """Record that a repository of ``chunk_id`` landed."""
        row = {"chunk_id": chunk_id, "repo": "acme/widget", "commit_hash": "a" * 40, "landed_at": self.hub.clock.now()}
        store = hub_store_connections(self.hub.engine)
        with self.hub.engine.begin() as conn:
            conn.execute(store.insert(s.delivery_repo_landed).values(**row))

    def gate(self, chunk_id: str, build: str) -> dict[str, Any]:
        """Gate ``build`` by the runner's own configuration."""
        body: dict[str, Any] = {"from_node_id": build, "epoch": 1, "runner_id": "r1", "artifacts": []}
        return self.ok("POST", f"/api/fleet/chunks/{chunk_id}/decisions", body)

    def decision(self, chunk_id: str) -> str:
        return self.detail(chunk_id)["decision"]["decision_id"]

    def ask(self, chunk_id: str) -> httpx2.Response:
        """The worker's question on the fleet's own route."""
        body: dict[str, Any] = {
            "question_id": "q_1",
            "chunk_id": chunk_id,
            "node_id": "nd_build",
            "session_id": "sess-1",
            "runner_id": "r1",
            "epoch": 1,
            "question": "Which API?",
            "options": [],
            "asked_at": "2026-07-13T00:00:00+00:00",
        }
        return self.hub.client.post("/api/questions", json=body)

    @contextmanager
    def failing_wakes(self) -> Generator[None]:
        """Every wake is inserted, then its unit fails."""

        def fail(conn: Any, clauseelement: Any, *args: Any) -> None:
            if isinstance(clauseelement, sa.Insert) and clauseelement.table.name == s.sentinel_wakes.name:
                self.failed_wakes += 1
                raise RuntimeError("stopped after the insert")

        event.listen(self.hub.engine, "after_execute", fail)
        try:
            yield
        finally:
            event.remove(self.hub.engine, "after_execute", fail)


@dataclass(frozen=True)
class EventAct:
    """One way an event of ``kind`` comes about: ``arrange`` readies a hub for it and answers what ``act`` needs, which
    adds one row to ``table``. The two may run in different processes."""

    kind: str
    table: sa.Table
    arrange: Callable[[EventWorld], tuple[str, ...]]
    act: Callable[..., object]


def _promoted(world: EventWorld) -> tuple[str, ...]:
    chunk_id = world.ingest()
    world.hub.promote(chunk_id)
    return (chunk_id,)


def _building(world: EventWorld) -> tuple[str, ...]:
    return world.mint()


def _before_the_gate(world: EventWorld) -> tuple[str, ...]:
    return world.mint(TO_GATE)


def _landed(world: EventWorld) -> tuple[str, ...]:
    chunk_id, build = world.mint(TO_DONE)
    world.land(chunk_id)
    return chunk_id, build


def _merging(world: EventWorld) -> tuple[str, ...]:
    return (world.at_merge(),)


def _landed_merging(world: EventWorld) -> tuple[str, ...]:
    chunk_id = world.at_merge()
    world.land(chunk_id)
    return (chunk_id,)


def _demote(world: EventWorld, chunk_id: str) -> object:
    return world.ok("POST", f"/api/chunks/{chunk_id}/demote")


def _escalate(world: EventWorld, chunk_id: str, _build: str) -> object:
    return report_escalation(world.hub, chunk_id, epoch=1, seq=2)


def _ask(world: EventWorld, chunk_id: str, _build: str) -> object:
    return world.ask(chunk_id)


def _ask_in_a_batch(world: EventWorld, chunk_id: str, _build: str) -> object:
    return report_question(world.hub, chunk_id, epoch=1, seq=2)


def _complete_by_hand(world: EventWorld, chunk_id: str, _build: str) -> object:
    return world.ok("POST", f"/api/chunks/{chunk_id}/complete", {})


def _take_the_turn(world: EventWorld) -> object:
    """As a hub does that has just started, which first ends a turn the last one left open."""
    world.driver.recover_turns(world.tenant)
    return world.tick()


def _escalate_by_the_hub(world: EventWorld, _chunk_id: str) -> object:
    world.action.answer = Pass(choice=None, escalation=ActionEscalation(EscalationCause.FORGE_AUTH, "token revoked"))
    return _take_the_turn(world)


def _deliver_by_the_hub(world: EventWorld, _chunk_id: str) -> object:
    world.action.answer = Pass(choice="landed")
    return _take_the_turn(world)


EVENT_ACTS: Mapping[str, EventAct] = {
    "ingested": EventAct(AWAITING, s.chunks, lambda _: (), EventWorld.ingest),
    "demoted": EventAct(AWAITING, s.chunk_demoted, _promoted, _demote),
    "escalated by its runner": EventAct(ESCALATED, s.escalations, _building, _escalate),
    "escalated by the hub": EventAct(ESCALATED, s.escalations, _merging, _escalate_by_the_hub),
    "asked": EventAct(ASKED, s.questions, _building, _ask),
    "asked in a batch": EventAct(ASKED, s.questions, _building, _ask_in_a_batch),
    "reached a gate": EventAct(GATE, s.decisions, _before_the_gate, EventWorld.complete),
    "gated by its runner": EventAct(GATE, s.decisions, _building, EventWorld.gate),
    "delivered by its worker": EventAct(DELIVERED, s.transitions, _landed, EventWorld.complete),
    "delivered by the hub": EventAct(DELIVERED, s.transitions, _landed_merging, _deliver_by_the_hub),
    "delivered by a person": EventAct(DELIVERED, s.chunk_completed, _landed, _complete_by_hand),
}
