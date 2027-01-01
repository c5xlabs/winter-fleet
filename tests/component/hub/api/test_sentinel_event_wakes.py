"""The wakes a chunk's own events queue — left unpromoted, escalated, delivered, asking a question, opening a gate — each
in the transaction that records its event."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.agent_visit import agent_visit
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.event_wake_world import (
    ASKED,
    AWAITING,
    DELIVERED,
    ESCALATED,
    EVENT_ACTS,
    GATE,
    TO_DONE,
    TO_GATE,
    EventWorld,
)
from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import seed_role
from tests.support.scaffolding import (
    hub_scoped,
    hub_store_connections,
    ingest,
    report_escalation,
    report_question,
    runner_token,
)
from tests.support.sentinel_world import WAKES_ON_PROPOSAL, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.escalation_causes import EscalationCause
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, KeyToken
from winter_fleet.hub.domain.actions.effects import ActionEscalation, Pass
from winter_fleet.hub.domain.cadence.errands import errands
from winter_fleet.hub.domain.cadence.mint import CadenceMint, ErrandPlanning
from winter_fleet.hub.domain.cadence.ports import IReadCadenceRepository
from winter_fleet.hub.domain.cadence.services import CadenceAttention
from winter_fleet.hub.domain.garden.routines import IReadRoutineRepository, IReadRoutineScopeRepository
from winter_fleet.hub.domain.garden.scopes import IReadScopeRepository
from winter_fleet.hub.domain.graph.model import IReadGraphRepository
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.access_key_store import AccessKeyStore


@pytest.fixture
def world(tmp_path: Path) -> EventWorld:
    return EventWorld(tmp_path)


def _chunk(chunk_id: str) -> dict[str, str]:
    return {"kind": "chunk", "id": chunk_id, "name": chunk_id}


def _step(chunk_id: str, epoch: int = 1) -> dict[str, Any]:
    return {"chunk_id": chunk_id, "epoch": epoch}


# --- chunk.awaiting-promotion ---


def test_an_ingested_chunk_waits_for_promotion(world: EventWorld) -> None:
    world.listen(AWAITING)
    chunk_id = world.ingest()
    assert world.the_wake(AWAITING) == (_chunk(chunk_id), None)


def test_a_chunk_minted_for_a_work_item_or_a_routines_run_waits_for_promotion(world: EventWorld) -> None:
    world.ok("POST", "/api/graphs", {"definition_yaml": TO_DONE})
    routine = {"slug": "nightly", "graph_name": "default", "default_scope_slug": "blizzard"}
    routine_id = world.ok("POST", "/api/routines", routine)["routine_id"]
    world.listen(AWAITING)
    run = world.ok("POST", f"/api/routines/{routine_id}/run", {})
    assert world.the_wake(AWAITING) == (_chunk(run["chunk_id"]), None)
    world.hub.clock.advance(timedelta(seconds=1))
    raised: dict[str, object] = {"title": "t", "class": "c", "body": "b", "findings": []}
    proposal = world.ok("POST", "/api/garden-proposals", raised)["proposal_id"]
    accepted = world.ok("POST", f"/api/garden-proposals/{proposal}/accept", {})
    assert [wake["subject"]["id"] for wake in world.queue()] == [run["chunk_id"], accepted["chunk_id"]]


@pytest.mark.parametrize("promote", [True, False])
def test_a_cadences_chunk_wakes_only_when_it_is_left_unpromoted(world: EventWorld, promote: bool) -> None:
    world.ok("POST", "/api/graphs", {"definition_yaml": TO_DONE})
    world.ok("POST", "/api/routines", {"slug": "nightly", "graph_name": "default", "default_scope_slug": "blizzard"})
    chores = [{"key": "a", "routine": "nightly", "promote": promote}]
    made = world.ok(
        "POST", f"/api/projects/{world.project}/cadences", {"slug": "c", "spacing": "10d", "chores": chores}
    )
    world.listen(AWAITING)
    hub = world.hub
    cadence = hub.default_adapter(IReadCadenceRepository).get(made["cadence_id"])
    assert cadence is not None
    attention = CadenceAttention(
        routines=hub.default_adapter(IReadRoutineRepository),
        routine_scopes=hub.default_adapter(IReadRoutineScopeRepository),
        scopes=hub.default_adapter(IReadScopeRepository),
        graphs=hub.default_adapter(IReadGraphRepository),
    )
    facts = attention.facts([cadence])[cadence.project_id]
    (errand,) = errands(cadence, facts)
    inputs = hub.default_adapter(ErrandPlanning).inputs([(errand, facts)])[errand.key]
    minted = hub.default_adapter(CadenceMint).mint(errand, judged=None, inputs=inputs)
    assert minted is not None
    if promote:
        assert world.queue() == []
    else:
        assert world.the_wake(AWAITING) == (_chunk(minted.chunk.chunk_id), None)


def test_a_demoted_chunk_waits_again_and_a_demote_that_writes_nothing_wakes_nobody(world: EventWorld) -> None:
    chunk_id = world.ingest()
    world.hub.promote(chunk_id)
    world.listen(AWAITING)
    world.hub.clock.advance(timedelta(seconds=1))
    for _ in range(2):
        world.hub.client.post(f"/api/chunks/{chunk_id}/demote")
        assert world.the_wake(AWAITING) == (_chunk(chunk_id), None)


# --- chunk.escalated ---


def test_a_runners_escalation_names_the_step_and_its_replay_queues_none(world: EventWorld) -> None:
    chunk_id, _ = world.mint()
    world.listen(ESCALATED)
    for _ in range(2):
        report_escalation(world.hub, chunk_id, epoch=1, seq=2)
        assert world.the_wake(ESCALATED) == (_chunk(chunk_id), _step(chunk_id))


def test_a_refused_escalation_queues_none(world: EventWorld) -> None:
    chunk_id, _ = world.mint()
    world.listen(ESCALATED)
    assert report_escalation(world.hub, chunk_id, epoch=0, seq=2)["applied"] == []
    assert world.queue() == []


def _judged_stuck(world: EventWorld) -> tuple[str, Callable[[], object]]:
    """A chunk whose gate a person judged ``stuck``, and the worker's transition that escalates it for that."""
    chunk_id, build = world.mint(TO_GATE)
    world.complete(chunk_id, build)
    decision_id = world.decision(chunk_id)
    world.hub.clock.advance(timedelta(seconds=1))
    world.ok("POST", f"/api/decisions/{decision_id}/resolutions", {"choice": "stuck"})
    carried: dict[str, object] = {
        "choice": "stuck",
        "epoch": 1,
        "runner_id": "r1",
        "from_node_id": world.detail(chunk_id)["current_node_id"],
        "decision_id": decision_id,
        "artifacts": [],
    }
    return chunk_id, lambda: world.hub.client.post(f"/api/fleet/chunks/{chunk_id}/completions", json=carried)


def test_a_choice_that_escalates_names_the_step_that_took_it(world: EventWorld) -> None:
    chunk_id, carry = _judged_stuck(world)
    world.listen(ESCALATED)
    for _ in range(2):
        carry()
        assert world.detail(chunk_id)["status"] == "needs_human"
        assert world.the_wake(ESCALATED) == (_chunk(chunk_id), _step(chunk_id))


def test_a_hub_steps_escalation_names_the_epoch_it_is_recorded_at(world: EventWorld) -> None:
    chunk_id = world.at_merge()
    world.listen(ESCALATED)
    world.action.answer = Pass(choice=None, escalation=ActionEscalation(EscalationCause.FORGE_AUTH, "token revoked"))
    world.tick()
    with world.hub.engine.connect() as conn:
        epoch = conn.execute(hub_scoped(sa.select(s.escalations.c.epoch))).scalar_one()
    assert world.the_wake(ESCALATED) == (_chunk(chunk_id), _step(chunk_id, epoch))
    world.tick()
    assert len(world.queue()) == 1


# --- question.asked ---


@pytest.mark.parametrize("door", ["route", "events"])
def test_a_question_names_its_asker_and_its_replay_queues_none(world: EventWorld, door: str) -> None:
    chunk_id, _ = world.mint()
    world.listen(ASKED)
    for seq in (2, 3):
        if door == "route":
            assert world.ask(chunk_id).status_code == 201
        else:
            report_question(world.hub, chunk_id, epoch=1, seq=seq)
        subject = {"kind": "question", "id": "q_1", "name": "q_1"}
        assert world.the_wake(ASKED) == (subject, _step(chunk_id))


# --- gate.opened ---


def _gate(decision_id: str) -> dict[str, str]:
    return {"kind": "decision", "id": decision_id, "name": decision_id}


def test_a_graphs_gate_names_the_step_that_reached_it(world: EventWorld) -> None:
    chunk_id, build = world.mint(TO_GATE)
    world.listen(GATE)
    for _ in range(2):
        world.complete(chunk_id, build)
        assert world.the_wake(GATE) == (_gate(world.decision(chunk_id)), _step(chunk_id))


def test_a_runners_gate_names_the_step_it_holds_and_its_replay_queues_none(world: EventWorld) -> None:
    chunk_id, build = world.mint()
    world.listen(GATE)
    for _ in range(2):
        world.gate(chunk_id, build)
        assert world.the_wake(GATE) == (_gate(world.decision(chunk_id)), _step(chunk_id))


@pytest.mark.parametrize("act", ["requeues", "restart"])
def test_a_gate_a_person_reopens_names_no_step(world: EventWorld, act: str) -> None:
    chunk_id, carry = _judged_stuck(world)
    carry()
    world.hub.clock.advance(timedelta(seconds=1))
    world.listen(GATE)
    gate_node = world.detail(chunk_id)["current_node_id"]
    world.ok("POST", f"/api/chunks/{chunk_id}/{act}", {"node_id": gate_node} if act == "restart" else None)
    assert world.the_wake(GATE) == (_gate(world.decision(chunk_id)), None)


# --- chunk.delivered ---


@pytest.mark.parametrize("landed", [True, False])
@pytest.mark.parametrize("path", ["hub step", "worker", "person"])
def test_a_chunk_is_delivered_once_on_each_path_and_only_with_something_landed(
    world: EventWorld, path: str, landed: bool
) -> None:
    chunk_id, build = world.mint(TO_DONE) if path == "worker" else world.mint()
    if path == "hub step":
        world.complete(chunk_id, build)
    if landed:
        world.land(chunk_id)
    world.listen(DELIVERED)

    def finish() -> None:
        if path == "hub step":
            world.action.answer = Pass(choice="landed")
            world.tick()
        elif path == "worker":
            world.complete(chunk_id, build)
        else:
            world.hub.client.post(f"/api/chunks/{chunk_id}/complete", json={})

    for _ in range(2):
        finish()
        assert world.detail(chunk_id)["status"] == "done"
        if not landed:
            assert world.queue() == []
            continue
        subject, step = world.the_wake(DELIVERED)
        assert subject == _chunk(chunk_id)
        if path == "person":
            assert step is None
        else:
            assert step is not None
            assert step["chunk_id"] == chunk_id


# --- every event ---


@pytest.mark.parametrize("name", EVENT_ACTS)
def test_a_unit_that_rolls_back_leaves_neither_the_event_nor_its_wake(world: EventWorld, name: str) -> None:
    each = EVENT_ACTS[name]
    subject = each.arrange(world)
    world.listen(each.kind)
    before = world.count(each.table)
    with world.failing_wakes(), contextlib.suppress(RuntimeError):
        each.act(world, *subject)
    assert world.failed_wakes == 1
    assert (world.count(each.table), world.count(s.sentinel_wakes)) == (before, 0)
    world.hub.clock.advance(timedelta(hours=1))
    each.act(world, *subject)
    assert (world.count(each.table), world.count(s.sentinel_wakes)) == (before + 1, 1)


def test_no_event_is_queued_while_the_flag_is_off(tmp_path: Path) -> None:
    on = EventWorld(tmp_path)
    on.listen(AWAITING)
    off = EventWorld(tmp_path, on=False)
    off.ingest()
    assert (off.count(s.sentinels), off.count(s.sentinel_wakes)) == (2, 0)


def test_an_agents_acts_name_the_step_it_acts_from(tmp_path: Path) -> None:
    """The attempt it is on now, which is later than the one its visit began with."""
    on = {"agent-access": True, "project-access": True, "sentinels": True}
    visit = agent_visit(tmp_path, as_role=Role.ADMIN, flags=resolve_flags(FLAG_REGISTRY, "hub", on).flags)
    hub, client = visit.hub, visit.hub.client
    kinds = [AWAITING, DELIVERED, WAKES_ON_PROPOSAL]
    defined = client.put("/api/sentinels", json=definition(acts_as="builder", wake=kinds))
    assert defined.status_code == 200, defined.text
    done = ingest(hub, [{"source": "default", "ref": "8"}], promote=False)
    store = hub_store_connections(hub.engine)
    with hub.engine.begin() as conn:
        row = {"chunk_id": done, "repo": "acme/widget", "commit_hash": "a" * 40, "landed_at": hub.clock.now()}
        conn.execute(store.insert(s.delivery_repo_landed).values(**row))
        lease = {"chunk_id": visit.chunk, "epoch": 3, "runner_id": "r1", "minted_at": hub.clock.now()}
        conn.execute(store.insert(s.lease_facts).values(**lease))
        conn.execute(hub_scoped(sa.delete(s.sentinel_wakes)))
    client.cookies.clear()

    def act(path: str, body: dict[str, object]) -> Any:
        answer = client.post(path, headers=visit.headers, json=body)
        assert answer.status_code < 300, f"{path}: {answer.text}"
        return answer.json()

    made = act("/api/chunks", {"tokens": ["default:10"]})["chunk_id"]
    act(f"/api/chunks/{made}/promote", {})
    act(f"/api/chunks/{made}/demote", {})
    act(f"/api/chunks/{done}/complete", {})
    act("/api/garden-proposals", {"title": "t", "class": "c", "body": "b", "findings": []})

    wakes = s.sentinel_wakes.c
    with hub.engine.connect() as conn:
        rows = conn.execute(hub_scoped(sa.select(wakes.kind, wakes.cause_chunk_id, wakes.cause_epoch))).all()
    assert sorted(row.kind for row in rows) == [AWAITING, AWAITING, DELIVERED, WAKES_ON_PROPOSAL]
    assert {(row.cause_chunk_id, row.cause_epoch) for row in rows} == {(visit.chunk, 3)}


def test_a_sentinel_answers_the_question_that_woke_it(tmp_path: Path) -> None:
    """Acting as its identity, whose role holds ``question:answer`` and no more than it needs to look."""
    on = {"access-keys": True, "agent-access": True, "project-access": True, "sentinels": True}
    visit = agent_visit(tmp_path, as_role=Role.GUEST, flags=resolve_flags(FLAG_REGISTRY, "hub", on).flags)
    hub, client = visit.hub, visit.hub.client
    role = seed_role(hub, [Permission.FLEET_VIEW, Permission.QUESTION_ANSWER])
    identity = {"name": "answerer", "role_id": role, "area": {"kind": "tenant"}}
    identity_id = client.post("/api/identities", json=identity).json()["identity_id"]
    defined = client.put("/api/sentinels", json=definition(acts_as="answerer", wake=[ASKED]))
    assert defined.status_code == 200, defined.text
    payload = {"chunk_id": visit.chunk, "question_id": "q_1", "epoch": 1, "question": "which?"}
    payload["route_token"] = visit.route_token
    facts = [{"seq": 1, "kind": "question.asked", "payload": payload}]
    asked = client.post(
        "/api/fleet/events", headers=bearer(runner_token("r1")), json={"runner_id": "r1", "facts": facts}
    )
    assert asked.json()["applied"] == [1], asked.text
    client.cookies.clear()

    token, now = KeyToken.mint(), hub.clock.now()
    acts_as = AsIdentity(identity_id)
    key = AccessKey(
        "key_test", visit.person, "sentinel", token.plaintext[-4:], acts_as, now, now + timedelta(days=1), None
    )
    AccessKeyStore(hub_store_connections(hub.engine)).add(key, token.hash)
    as_sentinel = bearer(token.plaintext)
    [seat] = client.get("/api/sentinels/gardener", headers=as_sentinel).json()["seats"]
    [wake] = seat["queue"]
    answered = client.post(
        f"/api/questions/{wake['subject']['id']}/answers", headers=as_sentinel, json={"answer": "this one"}
    )
    assert answered.status_code == 201, answered.text
    assert (answered.json()["won"], answered.json()["answer"]) == (True, "this one")
