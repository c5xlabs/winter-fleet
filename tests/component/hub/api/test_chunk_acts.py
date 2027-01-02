"""Who did what to a chunk (component tier).

Every route that changes a chunk, its questions, decisions, dependencies, work items, or place in a queue records one
act in the change's own transaction, naming its verb, project, subject, person and how they came; a request that
changes nothing records none. The census holds the scenarios to every such route the hub mounts. ``GET
/api/chunks/{chunk_id}/acts`` lists a chunk's acts, newest first, each person by their current username."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from tests.support.agent_visit import agent_visit
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.gate_decisions import (
    _open_decision,  # pyright: ignore[reportPrivateUsage]  # shared test helper, imported from tests.support.gate_decisions
)
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.route_classes import HUB_LEVEL, HUMAN
from tests.support.scaffolding import (
    build_hub,
    count_rows_read,
    default_project,
    default_tenant,
    emitted_events,
    hub_scoped,
    ingest,
    make_ready,
    report_escalation,
    report_lease,
    runner_token,
    scoped_connections,
    seed_project,
    seed_session,
    seed_user,
)
from tests.support.step_grants import ACTING
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.foundation.platform_tracing.handle import IPlatformTracing, build_platform_tracing
from winter_fleet.foundation.trace_export.config import TracingConfig
from winter_fleet.hub.auth.keys import AccessKey, AsIdentity, AsPerson, Ended, KeyToken
from winter_fleet.hub.auth.reach import TENANT
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.model import ViaKind
from winter_fleet.hub.domain.accountability.ports import ActFilter, IReadActRepository
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.access_key_store import AccessKeyStore
from winter_fleet.hub.store.internal.act_store import ActStore
from winter_fleet.wire.chunk import CHUNK_IN_ANOTHER_PROJECT

_RUNNER = "r7"


@dataclass(frozen=True)
class _Expected:
    """What one request's act names. ``subject`` is its id, or ``None`` when the request itself mints it."""

    kind: str
    verb: Permission
    subject_kind: str
    subject: str | None
    chunk_id: str | None


@dataclass(frozen=True)
class _Call:
    """One request ready to make, and the act it is to record."""

    method: str
    path: str
    body: dict[str, Any]
    expected: _Expected


class _World:
    """A hub ``ada``, an admin of its one tenant, is signed in to."""

    def __init__(self, tmp_path: Path, *, tracing: IPlatformTracing | None = None, keys: bool = False) -> None:
        flags = (
            resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "access-keys": True}).flags if keys else None
        )
        self.hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=flags, platform_tracing=tracing)
        self.user = seed_user(self.hub, username="ada", role=Role.ADMIN)
        self.hub.client.cookies.set("bz_session", seed_session(self.hub, self.user))
        self.project = default_project(self.hub.engine)
        self._refs = iter(range(1, 100))

    def ok(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        resp = self.hub.client.request(method, path, json=body)
        assert resp.status_code in (200, 201, 202), resp.text
        return resp.json()

    def resting(self) -> str:
        """A chunk minted after every one before it, so the order they rank in is the order they were made."""
        self.hub.clock.advance(timedelta(seconds=1))
        return ingest(self.hub, [{"source": "default", "ref": str(next(self._refs))}], promote=False)

    def ready(self) -> str:
        chunk_id = self.resting()
        make_ready(self.hub, chunk_id)
        return chunk_id

    def claimed(self, *, seq: int = 1) -> tuple[str, str]:
        """A chunk ``_RUNNER`` works, and the node it is at."""
        chunk_id = self.ready()
        claim = self.ok(
            "POST",
            "/api/fleet/routes",
            {"chunk_id": chunk_id, "runner_id": _RUNNER, "workspace_id": "w1", "environment_ids": ["e"]},
        )
        report_lease(self.hub, chunk_id, epoch=1, seq=seq, runner_id=_RUNNER)
        return chunk_id, claim["envelope"]["node"]["node_id"]

    def question(self) -> tuple[str, dict[str, Any]]:
        """A chunk being worked, and a question its worker has not yet asked."""
        chunk_id, node_id = self.claimed()
        return chunk_id, {
            "question_id": "qn_1",
            "chunk_id": chunk_id,
            "node_id": node_id,
            "session_id": "sess-1",
            "runner_id": _RUNNER,
            "epoch": 1,
            "question": "Which API?",
            "options": [],
            "asked_at": "2026-07-13T00:00:00+00:00",
        }

    def item(self) -> tuple[str, str, str]:
        """A hub work item: its path, its id, and the chunk minted for it."""
        created = self.ok("POST", "/api/work-sources/hub/items", {"title": "fix it", "body": "b"})
        path = f"/api/work-sources/hub/items/{created['ref']}"
        with self.hub.engine.connect() as conn:
            item_id = conn.execute(
                hub_scoped(sa.select(s.work_items.c.work_item_id).where(s.work_items.c.ref == created["ref"]))
            ).scalar_one()
        return path, item_id, created["chunk_id"]

    def acts(self) -> list[sa.Row[Any]]:
        with self.hub.engine.connect() as conn:
            return list(conn.execute(hub_scoped(sa.select(s.acts).order_by(s.acts.c.at, s.acts.c.act_id))))

    def forget_acts(self) -> None:
        with self.hub.engine.begin() as conn:
            conn.execute(hub_scoped(sa.delete(s.acts)))

    def rows(self) -> dict[str, list[str]]:
        """Every row of every table, whole, so a row rewritten in place shows as well as one added."""
        with self.hub.engine.connect() as conn:
            return {
                table.name: sorted(repr(tuple(row)) for row in conn.execute(hub_scoped(sa.select(table))))
                for table in s.metadata.sorted_tables
            }


def _as_runner() -> dict[str, str]:
    """The headers ``_RUNNER`` calls the fleet with, once a claim has seeded it."""
    return {"Authorization": f"Bearer {runner_token(_RUNNER)}"}


def _on_chunk(kind: str, chunk_id: str | None, verb: Permission = Permission.CHUNK_CONTROL) -> _Expected:
    return _Expected(f"chunk.{kind}", verb, "chunk", chunk_id, chunk_id)


def _ingest(world: _World) -> _Call:
    world.resting()  # the tenant's first chunk mints its default graph ahead of its own unit
    expected = _on_chunk("ingest", None, Permission.CHUNK_INGEST)
    return _Call("POST", "/api/chunks", {"tokens": ["default:900"]}, expected)


def _requeue(world: _World, *, seq: int = 1) -> _Call:
    chunk_id, _ = world.claimed(seq=seq)
    world.hub.clock.advance(timedelta(minutes=1))
    ack = report_escalation(world.hub, chunk_id, epoch=1, seq=seq + 1, takeover_command="cd wd", runner_id=_RUNNER)
    assert ack["applied"] == [seq + 1], ack
    return _Call("POST", f"/api/chunks/{chunk_id}/requeues", {}, _on_chunk("requeue", chunk_id))


def test_requeue_names_the_key_and_identity_only_when_used(tmp_path: Path) -> None:
    exporter = InMemorySpanExporter()
    tracing = build_platform_tracing(
        TracingConfig(platform=True, platform_sample_ratio=1.0),
        {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"},
        resource={"service.name": "hub-test"},
        scope="blizzard.hub.platform",
        scope_version="1",
        exporter=exporter,
    )
    world = _World(tmp_path, tracing=tracing, keys=True)
    hub = world.hub
    bot = world.ok(
        "POST",
        "/api/identities",
        {"name": "grok-bot", "role_id": builtin_role(hub, Role.CONTRIBUTOR), "area": {"kind": "tenant"}},
    )
    token = KeyToken.mint()
    now = hub.clock.now()
    key = AccessKey(
        "key_build",
        world.user.user_id,
        "nightly",
        token.plaintext[-4:],
        AsIdentity(bot["identity_id"]),
        now,
        now + timedelta(days=1),
        None,
    )
    keys = AccessKeyStore(scoped_connections(hub.engine, default_tenant(hub.engine)))
    keys.add(key, token.hash)
    keyed = _requeue(world)
    session = _requeue(world, seq=3)
    hub.client.cookies.clear()
    response = hub.client.post(keyed.path, json={}, headers={"Authorization": f"Bearer {token.plaintext}"})
    assert response.status_code == 202, response.text
    hub.client.cookies.set("bz_session", seed_session(hub, world.user))
    world.ok("POST", session.path, {})
    tracing.shutdown(5.0)
    spans = exporter.get_finished_spans()
    assert all(token.plaintext not in span.to_json() for span in spans)
    requests = [dict(span.attributes or {}) for span in spans if span.kind.name == "SERVER"]
    keyed_span, session_span = requests[-2:]
    assert keyed_span["blizzard.caller"] == "key"
    assert keyed_span["blizzard.access_key.id"] == key.key_id
    assert keyed_span["blizzard.automation_identity"] == "grok-bot"
    assert "blizzard.access_key.id" not in session_span
    assert "blizzard.automation_identity" not in session_span

    keys.end(key.key_id, Ended("revoked", world.user.user_id, hub.clock.now()))

    def requeue_act(call: _Call) -> dict[str, Any]:
        page = world.ok("GET", f"/api/chunks/{call.expected.chunk_id}/acts")
        return next(entry for entry in page["entries"] if entry["kind"] == "chunk.requeue")

    by_key, by_session = requeue_act(keyed), requeue_act(session)
    assert by_key["person"] == by_session["person"] == {"user_id": world.user.user_id, "name": "ada"}
    assert by_key["identity"] == {"identity_id": bot["identity_id"], "name": "grok-bot"}
    assert (by_key["via"], by_key["key_id"], by_key["via_name"]) == ("key", key.key_id, key.name)
    selector = f"identity:{bot['identity_id']}"
    assert selector in {choice["actor"] for choice in world.ok("GET", "/api/events/actors")}
    feed = world.ok("GET", f"/api/events?actor={selector}")
    assert by_key in [event["act"] for event in feed["events"]]
    assert world.ok("GET", "/api/events?actor=agents")["events"] == []
    assert by_session["via"] == "session"
    assert by_session["identity"] is by_session["key_id"] is by_session["via_name"] is None

    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "access-keys": False}).flags
    world.hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=flags)
    world.hub.client.cookies.set("bz_session", seed_session(world.hub, world.user))
    assert requeue_act(keyed) == by_key
    assert requeue_act(session) == by_session


def _restart(world: _World) -> _Call:
    chunk_id = world.ready()
    return _Call("POST", f"/api/chunks/{chunk_id}/restart", {}, _on_chunk("restart", chunk_id))


def _detach(world: _World) -> _Call:
    chunk_id, _ = world.claimed()
    return _Call("POST", f"/api/chunks/{chunk_id}/detach", {}, _on_chunk("detach", chunk_id))


def _pause(world: _World) -> _Call:
    chunk_id = world.ready()
    return _Call("POST", f"/api/chunks/{chunk_id}/pause", {}, _on_chunk("pause", chunk_id))


def _resume(world: _World) -> _Call:
    chunk_id = world.ready()
    world.ok("POST", f"/api/chunks/{chunk_id}/pause", {})
    return _Call("POST", f"/api/chunks/{chunk_id}/resume", {}, _on_chunk("resume", chunk_id))


def _stop(world: _World) -> _Call:
    chunk_id = world.ready()
    return _Call("POST", f"/api/chunks/{chunk_id}/stop", {}, _on_chunk("stop", chunk_id))


def _complete(world: _World) -> _Call:
    chunk_id = world.ready()
    return _Call("POST", f"/api/chunks/{chunk_id}/complete", {}, _on_chunk("complete", chunk_id))


def _promote(world: _World) -> _Call:
    chunk_id = world.resting()
    return _Call("POST", f"/api/chunks/{chunk_id}/promote", {}, _on_chunk("promote", chunk_id))


def _demote(world: _World) -> _Call:
    chunk_id = world.ready()
    return _Call("POST", f"/api/chunks/{chunk_id}/demote", {}, _on_chunk("demote", chunk_id))


def _group(world: _World) -> _Call:
    survivor, folded = world.resting(), world.resting()
    body = {"merge_chunk_ids": [folded]}
    return _Call("POST", f"/api/chunks/{survivor}/group", body, _on_chunk("group", survivor))


def _edit(world: _World) -> _Call:
    chunk_id = world.resting()
    return _Call("PATCH", f"/api/chunks/{chunk_id}", {"default_effort": "high"}, _on_chunk("edit", chunk_id))


def _delete(world: _World) -> _Call:
    chunk_id = world.resting()
    return _Call("DELETE", f"/api/chunks/{chunk_id}", {}, _on_chunk("delete", chunk_id))


def _declare(world: _World) -> _Call:
    dependent, prerequisite = world.resting(), world.resting()
    expected = _Expected("dependency.declare", Permission.CHUNK_CONTROL, "dependency", None, dependent)
    body = {"prerequisite_chunk_id": prerequisite}
    return _Call("POST", f"/api/chunks/{dependent}/dependencies", body, expected)


def _release(world: _World) -> _Call:
    declared = _declare(world)
    edge = world.ok(declared.method, declared.path, declared.body)
    chunk_id = declared.expected.chunk_id
    expected = _Expected("dependency.release", Permission.CHUNK_CONTROL, "dependency", edge["dependency_id"], chunk_id)
    return _Call("POST", f"{declared.path}/release", declared.body, expected)


def _ask(world: _World) -> _Call:
    chunk_id, question = world.question()
    expected = _Expected("question.ask", Permission.QUESTION_ANSWER, "question", "qn_1", chunk_id)
    return _Call("POST", "/api/questions", question, expected)


def _answer(world: _World) -> _Call:
    chunk_id, question = world.question()
    world.ok("POST", "/api/questions", question)
    expected = _Expected("question.answer", Permission.QUESTION_ANSWER, "question", "qn_1", chunk_id)
    return _Call("POST", "/api/questions/qn_1/answers", {"answer": "rest"}, expected)


def _resolve(world: _World) -> _Call:
    decision_id = _open_decision(world.hub)
    with world.hub.engine.connect() as conn:
        chunk_id = conn.execute(
            hub_scoped(sa.select(s.decisions.c.chunk_id).where(s.decisions.c.decision_id == decision_id))
        ).scalar_one()
    expected = _Expected("decision.resolve", Permission.GATE_RESOLVE, "decision", decision_id, chunk_id)
    return _Call("POST", f"/api/decisions/{decision_id}/resolutions", {"choice": "approve"}, expected)


def _replace(path: str, list_: str, mint: Callable[[_World], str]) -> Callable[[_World], _Call]:
    def call(world: _World) -> _Call:
        first, second = mint(world), mint(world)
        expected = _Expected("queue.reorder", Permission.QUEUE_REORDER, "queue", list_, None)
        return _Call("PUT", path, {"chunk_ids": [second, first]}, expected)

    return call


def _move(path: str, mint: Callable[[_World], str], where: dict[str, Any]) -> Callable[[_World], _Call]:
    def call(world: _World) -> _Call:
        mint(world)
        last = mint(world)
        expected = _on_chunk("reorder", last, Permission.QUEUE_REORDER)
        return _Call("POST", path, {"chunk_id": last, **where}, expected)

    return call


def _create_item(world: _World) -> _Call:
    world.item()  # the tenant's first item starts its default graph and its refs ahead of its own unit
    expected = _Expected("work_item.create", Permission.CHUNK_INGEST, "work_item", None, None)
    return _Call("POST", "/api/work-sources/hub/items", {"title": "fix it", "body": "b"}, expected)


def _edit_item(world: _World) -> _Call:
    path, item_id, chunk_id = world.item()
    expected = _Expected("work_item.edit", Permission.CHUNK_CONTROL, "work_item", item_id, chunk_id)
    return _Call("PATCH", path, {"title": "fix it well"}, expected)


def _withdraw_item(world: _World) -> _Call:
    path, _, chunk_id = world.item()
    return _Call("DELETE", path, {}, _on_chunk("delete", chunk_id))


_FRONT = {"placement": {"kind": "front"}}

#: A request that changes something at each route, by the route.
_CALLS: dict[tuple[str, str], Callable[[_World], _Call]] = {
    ("POST", "/api/chunks"): _ingest,
    ("POST", "/api/chunks/{chunk_id}/requeues"): _requeue,
    ("POST", "/api/chunks/{chunk_id}/restart"): _restart,
    ("POST", "/api/chunks/{chunk_id}/detach"): _detach,
    ("POST", "/api/chunks/{chunk_id}/pause"): _pause,
    ("POST", "/api/chunks/{chunk_id}/resume"): _resume,
    ("POST", "/api/chunks/{chunk_id}/stop"): _stop,
    ("POST", "/api/chunks/{chunk_id}/complete"): _complete,
    ("POST", "/api/chunks/{chunk_id}/promote"): _promote,
    ("POST", "/api/chunks/{chunk_id}/demote"): _demote,
    ("POST", "/api/chunks/{chunk_id}/group"): _group,
    ("POST", "/api/chunks/{chunk_id}/dependencies"): _declare,
    ("POST", "/api/chunks/{chunk_id}/dependencies/release"): _release,
    ("PATCH", "/api/chunks/{chunk_id}"): _edit,
    ("DELETE", "/api/chunks/{chunk_id}"): _delete,
    ("POST", "/api/questions"): _ask,
    ("POST", "/api/questions/{question_id}/answers"): _answer,
    ("POST", "/api/decisions/{decision_id}/resolutions"): _resolve,
    ("PUT", "/api/queue"): _replace("/api/queue", "ready", _World.ready),
    ("POST", "/api/queue/position"): _move("/api/queue/position", _World.ready, {"after_chunk_id": None}),
    ("POST", "/api/queue/placement"): _move("/api/queue/placement", _World.ready, _FRONT),
    ("PUT", "/api/backlog"): _replace("/api/backlog", "not_ready", _World.resting),
    ("POST", "/api/backlog/position"): _move("/api/backlog/position", _World.resting, {"after_chunk_id": None}),
    ("POST", "/api/backlog/placement"): _move("/api/backlog/placement", _World.resting, _FRONT),
    ("POST", "/api/work-sources/{source}/items"): _create_item,
    ("PATCH", "/api/work-sources/{source}/items/{ref}"): _edit_item,
    ("DELETE", "/api/work-sources/{source}/items/{ref}"): _withdraw_item,
}

#: The verbs a chunk, its questions, decisions, dependencies, work items and queue order are changed under.
_CHUNK_VERBS = {
    Permission.CHUNK_CONTROL,
    Permission.CHUNK_INGEST,
    Permission.QUEUE_REORDER,
    Permission.QUESTION_ANSWER,
    Permission.GATE_RESOLVE,
}

#: Mutating routes under those verbs whose act is on another record, each with whose.
_ANOTHER_RECORDS_ACT = {
    ("POST", "/api/routines/{routine_id}/run"): "the act names the routine that ran, and the chunk it minted",
}

_ROUTES = pytest.mark.parametrize("route", list(_CALLS), ids=[f"{method} {path}" for method, path in _CALLS])


def test_every_mutating_route_under_a_chunk_verb_has_a_call_that_records_its_act() -> None:
    mutating = {
        route
        for route, verb in HUMAN.items()
        if route[0] != "GET" and route not in HUB_LEVEL and verb in _CHUNK_VERBS and route not in _ANOTHER_RECORDS_ACT
    }
    assert set(_CALLS) == mutating


@_ROUTES
def test_each_route_records_one_act_of_its_own(tmp_path: Path, route: tuple[str, str]) -> None:
    world = _World(tmp_path)
    call = _CALLS[route](world)
    world.forget_acts()

    answered = world.ok(call.method, call.path, call.body)

    [act] = world.acts()
    expected = call.expected
    assert (act.kind, act.verb, act.project_id, act.subject_kind) == (
        expected.kind,
        str(expected.verb),
        world.project,
        expected.subject_kind,
    )
    minted = expected.subject is None
    if minted:
        assert act.chunk_id == (expected.chunk_id or answered["chunk_id"])
    else:
        assert (act.subject_id, act.chunk_id) == (expected.subject, expected.chunk_id)
    assert act.subject_name
    assert (act.user_id, act.identity_id, act.via, act.via_id, act.via_name) == (
        world.user.user_id,
        None,
        "session",
        None,
        None,
    )


#: What a failed request still leaves: an item's ref is allocated ahead of its unit, and a failed mint burns it.
_BURNED = {("POST", "/api/work-sources/{source}/items"): {"work_item_sequence"}}


@_ROUTES
def test_a_change_whose_unit_fails_leaves_neither_the_change_nor_its_act(
    tmp_path: Path, route: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _World(tmp_path)
    call = _CALLS[route](world)
    record = ActStore.record

    def record_then_fail(self: ActStore, act: Any, *, transaction: Any) -> None:
        record(self, act, transaction=transaction)
        raise RuntimeError("the unit fails")

    before = world.rows()
    monkeypatch.setattr(ActStore, "record", record_then_fail)
    with pytest.raises(RuntimeError, match="the unit fails"):
        world.hub.client.request(call.method, call.path, json=call.body)

    after = world.rows()
    assert {name for name in after if after[name] != before[name]} == _BURNED.get(route, set())


#: The routes whose request, made a second time, is answered and changes nothing.
_REPEATABLE = (
    ("POST", "/api/chunks/{chunk_id}/pause"),
    ("POST", "/api/chunks/{chunk_id}/resume"),
    ("POST", "/api/chunks/{chunk_id}/complete"),
    ("POST", "/api/chunks/{chunk_id}/promote"),
    ("POST", "/api/chunks/{chunk_id}/demote"),
    ("POST", "/api/chunks/{chunk_id}/dependencies"),
    ("PATCH", "/api/chunks/{chunk_id}"),
    ("POST", "/api/questions"),
    ("PUT", "/api/queue"),
    ("POST", "/api/queue/position"),
    ("POST", "/api/queue/placement"),
    ("PUT", "/api/backlog"),
    ("POST", "/api/backlog/position"),
    ("POST", "/api/backlog/placement"),
    ("PATCH", "/api/work-sources/{source}/items/{ref}"),
)


@pytest.mark.parametrize("route", _REPEATABLE, ids=[f"{method} {path}" for method, path in _REPEATABLE])
def test_a_repeat_that_changes_nothing_records_nothing(tmp_path: Path, route: tuple[str, str]) -> None:
    world = _World(tmp_path)
    call = _CALLS[route](world)
    world.ok(call.method, call.path, call.body)
    before = world.rows()
    world.hub.clock.advance(timedelta(minutes=1))

    world.ok(call.method, call.path, call.body)

    after = world.rows()
    assert {name for name in after if after[name] != before[name]} == set()


@pytest.mark.parametrize("verb", ["pause", "resume"])
def test_a_repeated_pause_or_resume_sends_no_live_update(tmp_path: Path, verb: str) -> None:
    world = _World(tmp_path)
    chunk_id = world.ready()
    world.ok("POST", f"/api/chunks/{chunk_id}/pause", {})
    world.ok("POST", f"/api/chunks/{chunk_id}/{verb}", {})
    before = len(emitted_events(world.hub))

    world.ok("POST", f"/api/chunks/{chunk_id}/{verb}", {})

    assert len(emitted_events(world.hub)) == before


@pytest.mark.parametrize("scenario", [_answer, _resolve], ids=["answer", "resolution"])
def test_one_that_loses_to_an_earlier_one_records_nothing(tmp_path: Path, scenario: Callable[[_World], _Call]) -> None:
    world = _World(tmp_path)
    call = scenario(world)
    world.ok(call.method, call.path, call.body)
    before = world.acts()

    assert world.hub.client.request(call.method, call.path, json=call.body).status_code == 409

    assert world.acts() == before


def test_a_group_that_folds_nothing_records_nothing(tmp_path: Path) -> None:
    world = _World(tmp_path)
    chunk_id = world.resting()
    before = world.acts()

    world.ok("POST", f"/api/chunks/{chunk_id}/group", {"merge_chunk_ids": [chunk_id]})

    assert world.acts() == before


def test_a_withdrawn_item_no_chunk_holds_records_the_withdrawal(tmp_path: Path) -> None:
    world = _World(tmp_path)
    path, item_id, chunk_id = world.item()
    world.ok("POST", f"/api/chunks/{chunk_id}/stop", {})
    world.forget_acts()

    world.ok("DELETE", path, {})

    [act] = world.acts()
    assert (act.kind, act.subject_id, act.subject_name, act.chunk_id) == ("work_item.withdraw", item_id, "fix it", None)


def test_a_runner_s_own_pause_and_resume_record_the_runner_and_no_person(tmp_path: Path) -> None:
    world = _World(tmp_path)
    chunk_id, _ = world.claimed()
    world.forget_acts()

    for verb in ("pause", "pause", "resume", "resume"):
        resp = world.hub.client.post(f"/api/fleet/chunks/{chunk_id}/{verb}", headers=_as_runner())
        assert resp.status_code == 202, resp.text
        world.hub.clock.advance(timedelta(minutes=1))

    acts = world.acts()
    assert [act.kind for act in acts] == ["chunk.pause", "chunk.resume"]
    assert {(act.user_id, act.via) for act in acts} == {(None, "runner")}
    assert {act.via_id for act in acts} == {_RUNNER}
    assert all(act.via_name for act in acts)


def _as_named(world: _World, chunk_id: str, verb: str, user_id: str) -> Any:
    path = f"/api/fleet/chunks/{chunk_id}/{verb}"
    return world.hub.client.post(path, json={"by_user_id": user_id}, headers=_as_runner())


def _user_id(world: _World, username: str) -> str:
    with world.hub.engine.connect() as conn:
        return conn.execute(sa.select(s.users.c.id).where(s.users.c.username == username)).scalar_one()


def test_a_runner_s_pause_and_resume_record_the_person_it_names(tmp_path: Path) -> None:
    world = _World(tmp_path)
    chunk_id, _ = world.claimed()
    role = seed_role(world.hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])
    seed_member_with(world.hub, "grace", {world.project: role})
    grace = _user_id(world, "grace")
    before = len(emitted_events(world.hub))

    for verb in ("pause", "resume"):
        world.hub.clock.advance(timedelta(minutes=1))
        assert _as_named(world, chunk_id, verb, grace).status_code == 202
        if verb == "pause":
            assert world.ok("GET", f"/api/chunks/{chunk_id}")["pause"]["by"] == "grace"

    newest = world.ok("GET", f"/api/chunks/{chunk_id}/acts")["entries"][:2]
    assert [(act["kind"], act["person"], act["via"]) for act in newest] == [
        ("chunk.resume", {"user_id": grace, "name": "grace"}, "runner"),
        ("chunk.pause", {"user_id": grace, "name": "grace"}, "runner"),
    ]
    assert {act.via_id for act in world.acts()[-2:]} == {_RUNNER}
    changed = [e for e in emitted_events(world.hub)[before:] if "grace" in repr(e)]
    assert len(changed) == 2
    assert grace not in repr(emitted_events(world.hub)[before:])


@pytest.mark.parametrize("verb", ["pause", "resume"])
@pytest.mark.parametrize("who", ["guest", "elsewhere", "removed", "unknown"])
def test_a_runner_s_pause_or_resume_for_a_person_without_chunk_control_there_is_refused(
    tmp_path: Path, verb: str, who: str
) -> None:
    world = _World(tmp_path)
    hub = world.hub
    chunk_id, _ = world.claimed()
    if verb == "resume":
        world.ok("POST", f"/api/chunks/{chunk_id}/pause", {})
    control = seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])
    if who == "guest":
        seed_member_with(hub, who, {None: seed_role(hub, [Permission.FLEET_VIEW])})
    elif who == "elsewhere":
        seed_member_with(hub, who, {seed_project(hub.engine, "beta"): control})
    elif who == "removed":
        seed_member_with(hub, who, {None: control})
        assert hub.client.delete(f"/api/members/{_user_id(world, who)}").status_code == 204
    named = "usr_unknown" if who == "unknown" else _user_id(world, who)
    before = world.rows()

    refused = _as_named(world, chunk_id, verb, named)

    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:permission-required"
    assert refused.json()["verb"] == "chunk:control"
    assert world.rows() == before


def test_a_runner_naming_a_person_on_an_unknown_chunk_finds_none(tmp_path: Path) -> None:
    world = _World(tmp_path)
    world.claimed()

    assert _as_named(world, "ch_nope", "pause", world.user.user_id).status_code == 404


def test_a_name_given_while_sign_in_is_off_is_not_recorded(tmp_path: Path) -> None:
    hub = build_hub(tmp_path)
    chunk_id = ingest(hub, [{"source": "default", "ref": "1"}])
    claim = {"chunk_id": chunk_id, "runner_id": _RUNNER, "workspace_id": "w1", "environment_ids": ["e"]}
    assert hub.client.post("/api/fleet/routes", json=claim).status_code == 201

    hub.clock.advance(timedelta(minutes=1))
    path = f"/api/fleet/chunks/{chunk_id}/pause"
    assert hub.client.post(path, json={"by_user_id": "usr_x"}, headers=_as_runner()).status_code == 202

    newest = hub.client.get(f"/api/chunks/{chunk_id}/acts").json()["entries"][0]
    assert (newest["kind"], newest["person"], newest["via"]) == ("chunk.pause", None, "runner")


@pytest.mark.parametrize("named", [True, False], ids=["named", "nobody"])
def test_a_runner_s_requeue_note_records_an_act_and_weighs_nobody_s_verbs(tmp_path: Path, named: bool) -> None:
    world = _World(tmp_path)
    chunk_id, _ = world.claimed()
    seed_member_with(world.hub, "guest", {None: seed_role(world.hub, [Permission.FLEET_VIEW])})
    guest = _user_id(world, "guest") if named else None
    world.forget_acts()
    payload = {"chunk_id": chunk_id, "note": "try again", "at": "2026-07-17T13:00:00+00:00"}
    fact = {"seq": 2, "kind": "requeue.noted", "payload": payload | ({"by_user_id": guest} if named else {})}

    for _ in range(2):  # a replay lands nothing more
        ack = world.hub.client.post("/api/fleet/events", json={"facts": [fact]}, headers=_as_runner())
        assert ack.json()["rejected"] == []

    [act] = world.acts()
    assert (act.kind, act.verb, act.subject_id, act.project_id) == (
        "chunk.requeue",
        "chunk:control",
        chunk_id,
        world.project,
    )
    assert (act.user_id, act.via, act.via_id) == (guest, "runner", _RUNNER)
    [entry] = world.ok("GET", f"/api/chunks/{chunk_id}/acts")["entries"]
    assert entry["at"] == "2026-07-17T13:00:00+00:00"


# -- the list --------------------------------------------------------------------------------------------------


def test_the_list_shows_who_paused_and_who_resumed_by_their_current_names(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    chunk_id = world.ready()
    project = world.project
    control = seed_member_with(
        hub, "grace", {project: seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])}
    )
    hub.clock.advance(timedelta(minutes=1))
    world.ok("POST", f"/api/chunks/{chunk_id}/pause", {})
    hub.clock.advance(timedelta(minutes=1))
    hub.client.cookies.clear()
    assert hub.client.post(f"/api/chunks/{chunk_id}/resume", json={}, headers=control).status_code == 202
    with hub.engine.begin() as conn:
        conn.execute(sa.update(s.users).where(s.users.c.id == world.user.user_id).values(username="countess"))

    page = hub.client.get(f"/api/chunks/{chunk_id}/acts", headers=control).json()

    newest = [(entry["kind"], entry["person"]["name"]) for entry in page["entries"][:2]]
    assert newest == [("chunk.resume", "grace"), ("chunk.pause", "countess")]
    paused = page["entries"][1]
    assert paused == {
        "act_id": paused["act_id"],
        "at": paused["at"],
        "kind": "chunk.pause",
        "verb": "chunk:control",
        "subject": {"kind": "chunk", "id": chunk_id, "name": chunk_id},
        "person": {"user_id": world.user.user_id, "name": "countess"},
        "identity": None,
        "via": "session",
        "via_name": None,
        "key_id": None,
        "wake_id": None,
        "conversation_id": None,
        "call_id": None,
        "turn_seq": None,
    }
    assert page["next_cursor"] is None


def test_the_list_pages_newest_first_and_refuses_a_cursor_it_never_gave(tmp_path: Path) -> None:
    world = _World(tmp_path)
    chunk_id, other = world.ready(), world.ready()
    for verb in ("pause", "resume", "pause"):  # all at one instant, so the id breaks the tie
        world.ok("POST", f"/api/chunks/{chunk_id}/{verb}", {})
    path = f"/api/chunks/{chunk_id}/acts"
    whole = world.ok("GET", path)["entries"]
    assert len(whole) == 5

    seen: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = world.ok("GET", f"{path}?limit=2" + (f"&cursor={cursor}" if cursor else ""))
        seen += page["entries"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert cursor == page["entries"][-1]["act_id"]

    assert seen == whole
    elsewhere = world.ok("GET", f"/api/chunks/{other}/acts")["entries"][0]["act_id"]
    for unknown in ("act_nope", elsewhere):
        assert world.hub.client.get(f"{path}?cursor={unknown}").status_code == 422


def test_the_list_is_missing_for_a_chunk_the_caller_cannot_see(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    chunk_id = world.ready()
    beta = seed_project(hub.engine, "beta")
    outsider = seed_member_with(hub, "outsider", {beta: seed_role(hub, [Permission.FLEET_VIEW])})
    hub.client.cookies.clear()

    hidden = hub.client.get(f"/api/chunks/{chunk_id}/acts", headers=outsider)
    unknown = hub.client.get("/api/chunks/ch_nope/acts", headers=outsider)

    assert (hidden.status_code, unknown.status_code) == (404, 404)
    assert hidden.json()["type"] == unknown.json()["type"]


def test_the_list_leaves_out_an_act_on_something_of_a_project_the_caller_cannot_see(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    chunk_id = world.ready()
    beta = seed_project(hub.engine, "beta")
    with hub.engine.begin() as conn:
        act = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
        hidden = {**act, "act_id": "act_hidden", "project_id": beta, "subject_name": "beta's own"}
        conn.execute(hub_scoped(sa.insert(s.acts).values(hidden)))
    viewer = seed_role(hub, [Permission.FLEET_VIEW])
    everywhere = seed_member_with(hub, "wide", {None: viewer})
    in_project = seed_member_with(hub, "narrow", {world.project: viewer})
    hub.client.cookies.clear()
    path = f"/api/chunks/{chunk_id}/acts"

    def listed(headers: dict[str, str]) -> set[str]:
        return {entry["act_id"] for entry in hub.client.get(path, headers=headers).json()["entries"]}

    assert listed(everywhere) - listed(in_project) == {"act_hidden"}
    assert listed(in_project) == {row.act_id for row in world.acts()} - {"act_hidden"}
    assert hub.client.get(f"{path}?cursor=act_hidden", headers=in_project).status_code == 422


def test_a_dependency_names_its_prerequisite_only_to_a_caller_who_can_see_it(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    beta = seed_project(hub.engine, "beta")
    ours, own, dropped, theirs, waiting = (world.resting() for _ in range(5))
    with hub.engine.begin() as conn:
        of_beta = s.chunks.c.chunk_id.in_([theirs, waiting])
        conn.execute(hub_scoped(sa.update(s.chunks).where(of_beta).values(project_id=beta)))
    world.forget_acts()
    for dependent, prerequisite in ((ours, own), (ours, dropped), (ours, theirs), (waiting, ours)):
        for verb in ("", "/release"):
            hub.clock.advance(timedelta(seconds=1))
            path = f"/api/chunks/{dependent}/dependencies{verb}"
            world.ok("POST", path, {"prerequisite_chunk_id": prerequisite})
    world.ok("DELETE", f"/api/chunks/{dropped}", {})
    with hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.update(s.acts).values(via="agent", via_name="build")))
    viewer = seed_role(hub, [Permission.FLEET_VIEW])
    everywhere = seed_member_with(hub, "wide", {None: viewer})
    in_both = seed_member_with(hub, "both", {world.project: viewer, beta: viewer})
    in_ours = seed_member_with(hub, "ours", {world.project: viewer})
    in_beta = seed_member_with(hub, "theirs", {beta: viewer})
    hub.client.cookies.clear()

    def named(headers: dict[str, str], chunk_id: str) -> list[tuple[str, str]]:
        """The chunk's dependency acts, oldest first, which its own list and the activity feed name alike."""
        listed = hub.client.get(f"/api/chunks/{chunk_id}/acts", headers=headers).json()["entries"]
        feed = hub.client.get(f"/api/events?actor=agents&chunk_id={chunk_id}", headers=headers).json()["events"]
        assert [event["act"] for event in feed] == listed
        subjects = [(act["kind"], act["subject"]) for act in reversed(listed)]
        return [(kind, subject["name"]) for kind, subject in subjects if subject["kind"] == "dependency"]

    def each(*names: str) -> list[tuple[str, str]]:
        return [(f"dependency.{verb}", name) for name in names for verb in ("declare", "release")]

    for headers in (everywhere, in_both):
        assert named(headers, ours) == each(own, dropped, theirs)
        assert named(headers, waiting) == each(ours)
    assert named(in_ours, ours) == each(own, dropped, CHUNK_IN_ANOTHER_PROJECT)
    assert named(in_beta, waiting) == each(CHUNK_IN_ANOTHER_PROJECT)


def test_a_runner_s_name_is_shown_only_with_the_tenant_wide_view(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    chunk_id, _ = world.claimed()
    hub.clock.advance(timedelta(minutes=1))
    assert hub.client.post(f"/api/fleet/chunks/{chunk_id}/pause", headers=_as_runner()).status_code == 202
    viewer = seed_role(hub, [Permission.FLEET_VIEW])
    everywhere = seed_member_with(hub, "wide", {None: viewer})
    in_project = seed_member_with(hub, "narrow", {world.project: viewer})
    hub.client.cookies.clear()

    def newest(headers: dict[str, str]) -> dict[str, Any]:
        return hub.client.get(f"/api/chunks/{chunk_id}/acts", headers=headers).json()["entries"][0]

    assert newest(everywhere)["via"] == newest(in_project)["via"] == "runner"
    assert newest(everywhere)["person"] is None
    assert newest(everywhere)["via_name"]
    assert newest(in_project)["via_name"] is None


def test_event_actor_filters_page_acts_and_apply_the_time_window(tmp_path: Path) -> None:
    world = _World(tmp_path)
    chunk = world.ready()
    hub = world.hub
    start = hub.clock.now()
    with hub.engine.begin() as conn:
        row = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
        for index, seconds in enumerate((0, 1, 1, 2, 1)):
            act = {
                **row,
                "act_id": f"act_{index}",
                "at": start + timedelta(seconds=seconds),
                "via": "agent",
                "via_name": "build",
                "user_id": world.user.user_id,
                "identity_id": "aid_other" if index == 4 else "aid_one" if index else None,
                "identity_name": "other" if index == 4 else "builder" if index else None,
            }
            conn.execute(hub_scoped(sa.insert(s.acts).values(act)))

    path = "/api/events"
    assert all(event["kind"] != "act" for event in world.ok("GET", path)["events"])
    agents = world.ok("GET", f"{path}?actor=agents")["events"]
    assert [event["act"]["act_id"] for event in agents] == ["act_3", "act_4", "act_2", "act_1", "act_0"]
    assert all(event["kind"] == "act" and event["severity"] == "info" for event in agents)
    assert agents[0]["act"]["person"]["name"] == "ada"
    assert agents[0]["act"]["via_name"] == "build"
    assert agents[-1]["act"].get("identity") is None
    params = {
        "actor": "identity:aid_one",
        "limit": "1",
        "chunk_id": chunk,
        "since": (start + timedelta(seconds=1)).isoformat(),
        "until": (start + timedelta(seconds=2)).isoformat(),
    }
    first = hub.client.get(path, params=params).json()
    second = hub.client.get(path, params={**params, "cursor": first["next_cursor"]}).json()
    assert first["events"] + second["events"] == agents[2:4]
    assert second["next_cursor"] is None
    selection = ActFilter(identity_id="aid_one", chunk_id=chunk)
    repository = hub.default_adapter(IReadActRepository)
    assert (
        count_rows_read(hub.engine, lambda: repository.matching_acts(selection, cursor=first["next_cursor"], limit=0))
        == 1
    )
    empty = hub.client.get(path, params={**params, "cursor": first["next_cursor"], "severity": "warning"})
    assert empty.status_code == 200 and empty.json()["events"] == []
    for query in ("kind=needs-human", "severity=warning", "runner_id=r1", "chunk_id=ch_unknown"):
        assert world.ok("GET", f"{path}?actor=agents&{query}")["events"] == []
    for query in ("kind=needs-human", "severity=warning", "runner_id=r1"):
        refused = hub.client.get(f"{path}?actor=agents&{query}&cursor=invalid")
        assert refused.status_code == 422
        assert refused.json()["type"] == "urn:blizzard:problem:malformed-cursor"
    for actor in ("unknown", "identity:", "identity:a:b", "agents:", "key", "key:", "key:a:b"):
        refused = hub.client.get(path, params={"actor": actor})
        assert refused.status_code == 422
        assert refused.headers["content-type"] == "application/problem+json"
        assert refused.json()["type"] == "urn:blizzard:problem:invalid-actor-selector"
        assert refused.json()["detail"] == "Unknown actor; expected agents, identity:<id>, key:<id>, sentinel:<id>"


def test_event_actor_choices_and_cursors_are_confined_to_the_visible_projects(tmp_path: Path) -> None:
    world = _World(tmp_path)
    hub = world.hub
    source = world.ready()
    beta = seed_project(hub.engine, "beta")
    choices = "/api/events/actors"
    assert world.ok("GET", choices) == []
    with hub.engine.begin() as conn:
        row = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
        for name, project in (("visible", world.project), ("hidden", beta)):
            act = {
                **row,
                "act_id": f"act_{name}",
                "project_id": project,
                "via": "agent",
                "via_id": source,
                "chunk_id": None,
                "identity_id": f"aid_{name}",
                "identity_name": name,
            }
            conn.execute(hub_scoped(sa.insert(s.acts).values(act)))
    assert len(world.ok("GET", choices)) == 3
    other = seed_member_with(hub, "other", {beta: seed_role(hub, [Permission.FLEET_VIEW])})
    member = seed_member_with(hub, "member", {world.project: seed_role(hub, [Permission.FLEET_VIEW])})
    hub.client.cookies.clear()
    assert hub.client.get(choices, headers=member).json() == [
        {"actor": "agents", "kind": "agent", "name": "Agents"},
        {"actor": "identity:aid_visible", "kind": "identity", "name": "visible"},
    ]
    path = "/api/events?actor=agents"
    entries = hub.client.get(path, headers=member).json()["events"]
    assert [event["act"]["act_id"] for event in entries] == ["act_visible"]
    assert hub.client.get(f"{path}&cursor=act_hidden", headers=member).status_code == 422
    assert entries[0]["chunk_id"] == source
    [outside] = hub.client.get(path, headers=other).json()["events"]
    assert outside["chunk_id"] is None
    assert hub.client.get(f"{path}&chunk_id={source}", headers=other).json()["events"] == []


def test_an_act_done_with_a_key_is_found_under_that_key_and_not_under_agents(tmp_path: Path) -> None:
    world = _World(tmp_path, keys=True)
    hub = world.hub
    keys = AccessKeyStore(scoped_connections(hub.engine, default_tenant(hub.engine)))
    now = hub.clock.now()
    acts: dict[str, str] = {}
    calls = [(key_id, _requeue(world, seq=seq)) for key_id, seq in (("key_build", 1), ("key_deploy", 3))]
    cookie = hub.client.cookies["bz_session"]
    hub.client.cookies.clear()
    for key_id, call in calls:
        token = KeyToken.mint()
        grant = AsPerson(builtin_role(hub, Role.CONTRIBUTOR), TENANT)
        name = key_id.removeprefix("key_")
        keys.add(
            AccessKey(
                key_id, world.user.user_id, name, token.plaintext[-4:], grant, now, now + timedelta(days=1), None
            ),
            token.hash,
        )
        response = hub.client.post(call.path, json={}, headers={"Authorization": f"Bearer {token.plaintext}"})
        assert response.status_code == 202, response.text
        assert call.expected.chunk_id is not None
        acts[key_id] = call.expected.chunk_id
    hub.client.cookies.set("bz_session", cookie)

    assert world.ok("GET", "/api/events/actors") == [
        {"actor": "key:key_build", "kind": "key", "name": "build"},
        {"actor": "key:key_deploy", "kind": "key", "name": "deploy"},
    ]
    for key_id, chunk_id in acts.items():
        [event] = world.ok("GET", f"/api/events?actor=key:{key_id}")["events"]
        assert (event["act"]["via"], event["act"]["key_id"], event["chunk_id"]) == ("key", key_id, chunk_id)
    assert world.ok("GET", "/api/events?actor=agents")["events"] == []
    assert world.ok("GET", "/api/events?actor=key:key_unknown")["events"] == []


def test_a_key_is_an_actor_only_where_the_viewer_sees_its_acts(tmp_path: Path) -> None:
    world = _World(tmp_path)
    world.ready()
    hub = world.hub
    beta = seed_project(hub.engine, "beta")
    with hub.engine.begin() as conn:
        row = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
        for act_id, project, via, via_id in (
            ("act_shown", world.project, "key", "key_shown"),
            ("act_hidden", beta, "key", "key_hidden"),
            ("act_both", beta, "key", "key_shown"),
            ("act_runner", world.project, "runner", "r1"),
        ):
            act = {**row, "act_id": act_id, "project_id": project, "via": via, "via_id": via_id, "via_name": "nightly"}
            conn.execute(hub_scoped(sa.insert(s.acts).values(act)))
    assert [choice["actor"] for choice in world.ok("GET", "/api/events/actors")] == ["key:key_hidden", "key:key_shown"]
    member = seed_member_with(hub, "member", {world.project: seed_role(hub, [Permission.FLEET_VIEW])})
    hub.client.cookies.clear()
    assert hub.client.get("/api/events/actors", headers=member).json() == [
        {"actor": "key:key_shown", "kind": "key", "name": "nightly"}
    ]
    for key_id, shown in (("key_shown", ["act_shown"]), ("key_hidden", [])):
        events = hub.client.get(f"/api/events?actor=key:{key_id}", headers=member).json()["events"]
        assert [event["act"]["act_id"] for event in events] == shown


def test_operational_cursor_is_checked_before_runner_permission(tmp_path: Path) -> None:
    world = _World(tmp_path)
    world.ready()
    hub = world.hub
    member = seed_member_with(hub, "member", {world.project: seed_role(hub, [Permission.FLEET_VIEW])})
    hub.client.cookies.clear()
    response = hub.client.get("/api/events?runner_id=r1&cursor=invalid", headers=member)
    assert response.status_code == 422
    assert response.json()["type"] == "urn:blizzard:problem:malformed-cursor"


def test_graph_act_links_to_the_acting_chunk(tmp_path: Path) -> None:
    visit = agent_visit(tmp_path)
    client = visit.hub.client
    graph = ACTING.replace("name: default", "name: probe")
    assert client.post("/api/graphs", headers=visit.headers, json={"definition_yaml": graph}).status_code == 201
    path = "/api/events?actor=agents"
    [event] = client.get(path).json()["events"]
    assert event["act"]["kind"] == "graph.mint"
    assert event["chunk_id"] == visit.chunk
    assert client.get(f"{path}&chunk_id={visit.chunk}").json()["events"] == [event]
    page = visit.hub.default_adapter(IReadActRepository).matching_acts(
        ActFilter(via=(ViaKind.AGENT,)), cursor=None, limit=1
    )
    assert page.acts[0].chunk_id is None
    assert page.linked_chunks[page.acts[0].act_id] == visit.chunk


def test_actor_choices_read_one_label_per_identity_as_history_deepens(tmp_path: Path) -> None:
    world = _World(tmp_path)
    world.ready()
    hub = world.hub
    repository = hub.default_adapter(IReadActRepository)
    with hub.engine.connect() as conn:
        original = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
    for depth in (1, 20):
        with hub.engine.begin() as conn:
            for index in range(depth):
                act = {
                    **original,
                    "act_id": f"act_{depth:02}_{index:02}",
                    "identity_id": "aid_builder",
                    "identity_name": f"name-{index}",
                    "via": "agent" if depth == 1 else "session",
                }
                conn.execute(hub_scoped(sa.insert(s.acts).values(act)))
        assert count_rows_read(hub.engine, lambda: repository.actors(None)) == 2
        assert world.ok("GET", "/api/events/actors") == [
            {"actor": "agents", "kind": "agent", "name": "Agents"},
            {"actor": "identity:aid_builder", "kind": "identity", "name": f"name-{depth - 1}"},
        ]


def test_actor_label_is_the_last_in_the_selected_project(tmp_path: Path) -> None:
    world = _World(tmp_path)
    world.ready()
    hub = world.hub
    beta = seed_project(hub.engine, "beta")
    with hub.engine.begin() as conn:
        row = conn.execute(hub_scoped(sa.select(s.acts).limit(1))).mappings().one()
        for index, project in enumerate((world.project, beta)):
            act = {
                **row,
                "act_id": f"act_{index}",
                "at": hub.clock.now() + timedelta(seconds=index),
                "project_id": project,
                "identity_id": "aid_shared",
                "identity_name": f"label-{index}",
            }
            conn.execute(hub_scoped(sa.insert(s.acts).values(act)))
    choices = "/api/events/actors"
    assert world.ok("GET", choices)[0]["name"] == "label-1"
    assert world.ok("GET", f"{choices}?project={world.project}")[0]["name"] == "label-0"
    member = seed_member_with(hub, "member", {world.project: seed_role(hub, [Permission.FLEET_VIEW])})
    hub.client.cookies.clear()
    assert hub.client.get(choices, headers=member).json()[0]["name"] == "label-0"
