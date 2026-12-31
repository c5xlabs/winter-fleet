"""Each chunk and cadence answers to one person: the act that makes, promotes, or groups it records that person and the
cause, and an act that only changes it leaves the person alone. With sign-in off every read answers ``operator``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from pydantic import TypeAdapter

from tests.support.acts import person
from tests.support.registry_overrides import owned_ref
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_project,
    default_tenant,
    hub_scoped,
    ingest,
    project_record,
    report_escalation,
    report_lease,
    seed_membership,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.cli.collaborators import Response
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.cli.context import decode_answer
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.model import CADENCE, cadence_subject, chunk_subject
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
from winter_fleet.hub.domain.cadence.errands import errands
from winter_fleet.hub.domain.cadence.mint import CadenceMint, ErrandPlanning
from winter_fleet.hub.domain.cadence.model import CadenceShape
from winter_fleet.hub.domain.cadence.ports import IReadCadenceRepository
from winter_fleet.hub.domain.cadence.services import CadenceAttention, CadenceAuthoring
from winter_fleet.hub.domain.config.changes import ChangeContext, Door
from winter_fleet.hub.domain.garden.routines import IReadRoutineRepository, IReadRoutineScopeRepository
from winter_fleet.hub.domain.garden.scopes import IReadScopeRepository
from winter_fleet.hub.domain.graph.model import IReadGraphRepository
from winter_fleet.hub.events.brokers import TenantBrokers
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.chunk import ChunkDetail, ChunksPageView

_GRAPH = """
name: {name}
entry: build
nodes:
  build:
    executor: runner
    prompt: do the work
    judgement:
      prompt: judge it
      choices:
        pass:
          description: it works
          to: done
"""


class _World:
    """A hub with sign-in on, two administrators, two graphs, and a routine."""

    def __init__(self, hub: HubHarness) -> None:
        self.hub = hub
        self.project = default_project(hub.engine)
        self.users = {name: seed_user(hub, username=name, role=Role.ADMIN) for name in ("ada", "bob")}
        self.sign_in("ada")
        self.graphs = [
            self.ok("post", "/api/graphs", {"definition_yaml": _GRAPH.format(name=name)})["graph_id"]
            for name in ("alpha", "beta")
        ]
        routine = {"slug": "nightly", "graph_name": "alpha", "default_scope_slug": "blizzard"}
        self.routine = self.ok("post", "/api/routines", routine)["routine_id"]

    def sign_in(self, name: str) -> None:
        self.hub.client.cookies.set("bz_session", seed_session(self.hub, self.users[name]))

    def ok(self, method: str, path: str, body: dict[str, Any] | None = None, *, etag: int | None = None) -> Any:
        headers = {} if etag is None else {"If-Match": str(etag)}
        response = self.hub.client.request(method.upper(), path, json=body, headers=headers)
        assert response.status_code < 300, f"{path}: {response.text}"
        return response.json() if response.content else None

    def chunk(self, ref: str, *, promote: bool = False) -> str:
        return ingest(self.hub, [{"source": "default", "ref": ref}], promote=promote)

    def cadence(self, **fields: Any) -> dict[str, Any]:
        return self.ok("post", f"/api/projects/{self.project}/cadences", {"slug": "c", "spacing": "10d", **fields})

    def facts(self, subject_id: str) -> list[tuple[str, str]]:
        """Who ``subject_id`` has answered to, and why, oldest first."""
        t = s.accountable_facts
        with self.hub.engine.connect() as conn:
            rows = conn.execute(hub_scoped(sa.select(t).where(t.c.subject_id == subject_id).order_by(t.c.id))).all()
        names: dict[str, str] = {user.user_id: name for name, user in self.users.items()}
        assert {row.project_id for row in rows} <= {self.project}
        return [(str(names.get(row.user_id, row.user_id)), str(row.cause)) for row in rows]


@pytest.fixture
def world(tmp_path: Path) -> _World:
    return _World(build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH))


def _only_chunk(world: _World) -> str:
    with world.hub.engine.connect() as conn:
        return conn.execute(hub_scoped(sa.select(s.chunks.c.chunk_id))).scalar_one()


@pytest.mark.parametrize(("name_source", "name_taker"), [(False, True), (True, False), (True, True)])
def test_removal_accepts_exact_usernames_for_either_person(world: _World, name_source: bool, name_taker: bool) -> None:
    chunk = world.chunk("1")
    world.sign_in("bob")
    source = "ada" if name_source else world.users["ada"].user_id
    target = "bob" if name_taker else world.users["bob"].user_id
    path = f"/api/members/{source}"
    if name_taker:
        assert world.hub.client.delete(path, params={"hand_to": "Bob"}).status_code == 403
    if name_source:
        assert world.hub.client.delete("/api/members/Ada", params={"hand_to": target}).status_code == 404
    world.ok("delete", f"{path}?hand_to={target}")
    assert world.facts(chunk) == [("ada", "ingested"), ("bob", "handed-over")]


@pytest.mark.parametrize("immediate", [True, False])
@pytest.mark.parametrize("retired", [False, True])
def test_handover_moves_only_unfinished_work_once(world: _World, immediate: bool, retired: bool) -> None:
    waiting = world.chunk("1")
    finished = world.chunk("2", promote=True)
    world.ok("post", f"/api/chunks/{finished}/complete", {})
    cadence = world.cadence()["cadence_id"]
    url = f"/api/cadences/{cadence}"
    if retired:
        world.ok("post", f"{url}/retire", {})
        assert world.ok("get", url)["retired"]
    world.sign_in("bob")
    source, target = world.users["ada"].user_id, world.users["bob"].user_id
    member = f"/api/members/{source}"
    body = {"from_user_id": source, "to_user_id": target}
    expected = {"chunks": 1, "cadences": 1, "sentinels": 0}
    wakes: list[str] = []
    world.hub.process.resolver.get(TenantBrokers).on_work_changed(lambda: wakes.append(world.facts(waiting)[-1][0]))
    assert world.ok("get", f"{member}/work") == expected
    assert world.ok("get", "/api/members/ada/work") == expected
    assert world.ok("get", "/api/members/Ada/work") == {"chunks": 0, "cadences": 0, "sentinels": 0}
    world.ok("delete", f"{member}?hand_to={target}" if immediate else member)
    if not immediate:
        assert wakes == ["ada"]
        assert world.ok("get", f"{member}/work") == expected
        assert world.ok("get", "/api/members/ada/work") == expected
        assert world.ok("post", "/api/handovers", body) == expected
    assert wakes[-1] == "bob"
    count = len(wakes)
    assert world.ok("post", "/api/handovers", body) == {"chunks": 0, "cadences": 0, "sentinels": 0}
    assert len(wakes) == count
    assert world.facts(waiting)[-1] == ("bob", "handed-over")
    if retired:
        assert world.ok("get", url)["retired"]
        world.ok("post", f"{url}/enable", {})
    detail = world.ok("get", url)
    assert not detail["retired"]
    assert detail["accountable"]["user_id"] == target
    assert detail["awaiting_person"] is None
    assert world.facts(cadence) == [("ada", "created"), ("bob", "handed-over")]
    assert world.facts(finished)[-1][0] == "ada"


# --- acts that write a person ---


def test_detail_names_the_promoter_then_the_contributor(world: _World) -> None:
    contributor = seed_user(world.hub, username="cam", role=Role.CONTRIBUTOR)
    world.users["cam"] = contributor
    world.sign_in("cam")
    chunk = world.chunk("1")
    world.sign_in("bob")
    world.ok("post", f"/api/chunks/{chunk}/promote")

    detail = world.ok("get", f"/api/chunks/{chunk}")
    admin = {"user_id": world.users["bob"].user_id, "name": "bob"}
    assert detail["accountable"] == admin
    promoted, ingested = detail["accountable_history"]
    assert (promoted["person"], promoted["cause"]) == (admin, "promoted")
    assert ingested["person"] == {"user_id": contributor.user_id, "name": "cam"}
    assert ingested["cause"] == "ingested"
    assert promoted["at"] >= ingested["at"]


def test_client_reads_previous_hub_chunk_detail(world: _World) -> None:
    chunk = world.chunk("1")
    previous = world.ok("get", f"/api/chunks/{chunk}")
    # The native client checks the exported contract before decoding a response.
    assert world.hub.app is not None
    schema = world.hub.app.openapi()["components"]["schemas"]["ChunkDetail"]
    for field in (
        "accountable",
        "accountable_history",
        "awaiting_person",
        "blocked_elsewhere",
        "stopped_at",
        "operator_completed_at",
        "landed_count",
        "landing_total",
        "no_code_repos",
    ):
        del previous[field]
        assert schema["properties"][field]["x-blizzard-added"] is True
    _, detail = decode_answer(
        Response(200, json=previous), TypeAdapter(ChunkDetail), operation="GET /chunks/{id}", hub_url="http://test"
    )
    assert detail.chunk_id == chunk
    assert detail.accountable is None
    assert detail.accountable_history == []
    assert detail.awaiting_person is None
    page = world.ok("get", "/api/chunks")
    del page["chunks"][0]["awaiting_person"]
    _, listing = decode_answer(
        Response(200, json=page), TypeAdapter(ChunksPageView), operation="GET /chunks", hub_url="http://test"
    )
    assert listing.chunks[0].awaiting_person is None


@pytest.mark.parametrize("mode", [StartEnforcement.LOG, StartEnforcement.ENFORCE])
def test_missing_membership_marks_only_active_work_until_return(tmp_path: Path, mode: StartEnforcement) -> None:
    hub = build_hub(
        tmp_path,
        auth_mode=AUTH_MODE_OAUTH,
        overrides=lambda registry, overrides: overrides.replace_value(owned_ref(registry, StartEnforcement), mode),
    )
    world = _World(hub)
    waiting = world.chunk("1")
    stopped = world.chunk("2", promote=True)
    world.ok("post", f"/api/chunks/{stopped}/stop", {})
    done = world.chunk("4", promote=True)
    world.ok("post", f"/api/chunks/{done}/complete", {})
    cadence = world.cadence()["cadence_id"]
    world.sign_in("bob")
    world.chunk("3")
    filtered = "/api/chunks?awaiting_person=true"
    assert world.ok("get", filtered)["chunks"] == []
    ada = world.users["ada"].user_id
    world.ok("delete", f"/api/members/{ada}")
    marker = {"since": iso_utc(world.hub.clock.now()), "person": None}
    named = {**marker, "person": {"user_id": ada, "name": "ada"}}
    (summary,) = world.ok("get", filtered)["chunks"]
    assert summary["chunk_id"] == waiting
    assert summary["awaiting_person"] == marker
    assert world.ok("get", f"/api/chunks/{waiting}")["awaiting_person"] == named
    assert world.ok("get", f"/api/chunks/{stopped}")["awaiting_person"] is None
    assert world.ok("get", f"/api/chunks/{done}")["awaiting_person"] is None
    assert world.ok("get", "/api/cadences")[0]["awaiting_person"] == marker
    url = f"/api/cadences/{cadence}"
    assert world.ok("get", url)["awaiting_person"] == named
    world.ok("post", f"{url}/retire", {})
    assert world.ok("get", url)["awaiting_person"] is None
    assert world.ok("post", f"{url}/enable", {})["awaiting_person"] == marker
    seed_membership(world.hub.engine, default_tenant(world.hub.engine), ada, Role.ADMIN)
    assert world.ok("get", filtered)["chunks"] == []
    assert world.ok("get", url)["awaiting_person"] is None


def test_operator_work_waits_without_a_date_after_sign_in(world: _World) -> None:
    chunk = world.chunk("1")
    world.cadence()
    with world.hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.update(s.accountable_facts).values(user_id="operator")))
    marker = {"since": None, "person": None}
    assert world.ok("get", "/api/chunks?awaiting_person=true")["chunks"][0]["awaiting_person"] == marker
    assert world.ok("get", "/api/cadences")[0]["awaiting_person"] == marker
    assert world.ok("get", f"/api/chunks/{chunk}")["awaiting_person"] == {
        "since": None,
        "person": {"user_id": "operator", "name": "operator"},
    }


def test_an_ingest_answers_to_the_caller_until_someone_else_promotes(world: _World) -> None:
    chunk = world.chunk("1")
    assert world.facts(chunk) == [("ada", "ingested")]

    world.sign_in("bob")
    world.ok("post", f"/api/chunks/{chunk}/promote")

    assert world.facts(chunk) == [("ada", "ingested"), ("bob", "promoted")]
    people = world.hub.default_adapter(AccountablePeople)
    assert people.person_of(chunk_subject(chunk)) == world.users["bob"].user_id


def test_an_accountable_fact_names_the_act_recorded_with_it(world: _World) -> None:
    chunk = world.chunk("1", promote=True)

    with world.hub.engine.connect() as conn:
        facts = conn.execute(hub_scoped(sa.select(s.accountable_facts.c.act_id).order_by(s.accountable_facts.c.id)))
        named = [row.act_id for row in facts]
        acts = conn.execute(hub_scoped(sa.select(s.acts.c.act_id).where(s.acts.c.chunk_id == chunk))).scalars()
        assert None not in named and set(named) <= set(acts)


def test_a_new_work_item_answers_to_the_caller(world: _World) -> None:
    world.ok("post", "/api/work-sources/hub/items", {"title": "t", "body": "b"})

    assert world.facts(_only_chunk(world)) == [("ada", "ingested")]


def test_a_routine_run_answers_to_the_caller(world: _World) -> None:
    world.ok("post", f"/api/routines/{world.routine}/run", {})

    assert world.facts(_only_chunk(world)) == [("ada", "ingested")]


def test_an_accepted_proposals_chunk_answers_to_the_caller(world: _World) -> None:
    proposal = world.ok("post", "/api/garden-proposals", {"title": "t", "class": "c", "body": "b"})
    world.sign_in("bob")

    world.ok("post", f"/api/garden-proposals/{proposal['proposal_id']}/accept", {"mint_work_item": True})

    assert world.facts(_only_chunk(world)) == [("bob", "ingested")]


def test_grouping_into_a_promoted_chunk_gives_the_survivor_the_caller(world: _World) -> None:
    survivor, merged = world.chunk("1", promote=True), world.chunk("2")
    world.sign_in("bob")

    world.ok("post", f"/api/chunks/{survivor}/group", {"merge_chunk_ids": [merged]})

    assert world.facts(survivor) == [("ada", "ingested"), ("ada", "promoted"), ("bob", "grouped")]
    assert world.facts(merged) == [("ada", "ingested")]


def test_a_cadence_made_by_hand_answers_to_the_caller(world: _World) -> None:
    assert world.facts(world.cadence()["cadence_id"]) == [("ada", "created")]


def test_a_cadence_made_by_a_file_answers_to_whoever_applied_it_and_an_edit_by_file_leaves_it(world: _World) -> None:
    def applied(spacing: str) -> str:
        project = {"slug": world.hub.client.get("/api/projects").json()["projects"][0]["slug"]}
        cadence = {"slug": "filed", "spacing": spacing, "project": project["slug"]}
        world.ok("post", "/api/config/apply", {"version": 3, "cadences": [cadence]})
        (row,) = world.ok("get", f"/api/projects/{world.project}/cadences")
        return row["cadence_id"]

    cadence = applied("1d")
    assert world.facts(cadence) == [("ada", "created")]

    world.sign_in("bob")
    assert applied("2d") == cadence
    assert world.facts(cadence) == [("ada", "created")]


@pytest.mark.parametrize("promote", [True, False])
def test_a_cadences_run_answers_to_the_cadences_person(world: _World, promote: bool) -> None:
    made = world.cadence(chores=[{"key": "a", "routine": "nightly", "promote": promote}])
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
    assert world.facts(minted.chunk.chunk_id) == [("ada", "cadence")]
    world.sign_in("bob")
    owner = {"user_id": world.users["ada"].user_id, "name": "ada"}
    assert world.ok("get", f"/api/cadences/{cadence.cadence_id}")["accountable"] == owner
    detail = world.ok("get", f"/api/chunks/{minted.chunk.chunk_id}")
    assert detail["accountable"] == owner
    (assignment,) = detail["accountable_history"]
    assert (assignment["person"], assignment["cause"]) == (owner, "cadence")
    for path in ("/api/cadences", f"/api/projects/{world.project}/cadences"):
        (listed,) = world.ok("get", path)
        assert "accountable" not in listed


# --- acts that write none ---


def _demote(world: _World, chunk: str) -> None:
    world.ok("post", f"/api/chunks/{chunk}/demote")


def _requeue(world: _World, chunk: str) -> None:
    claim = {"chunk_id": chunk, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"]}
    world.ok("post", "/api/fleet/routes", claim)
    report_lease(world.hub, chunk, epoch=1, seq=1)
    report_escalation(world.hub, chunk, epoch=1, seq=2)
    world.ok("post", f"/api/chunks/{chunk}/requeues", {})


def _restart(world: _World, chunk: str) -> None:
    world.ok("post", f"/api/chunks/{chunk}/restart", {})


def _migrate(world: _World, chunk: str) -> None:
    current = world.ok("get", f"/api/chunks/{chunk}")["graph_id"]
    world.ok("post", f"/api/chunks/{chunk}/restart", {"to_graph": next(g for g in world.graphs if g != current)})


def _edit(world: _World, chunk: str) -> None:
    world.ok("post", f"/api/chunks/{chunk}/demote")
    world.ok("patch", f"/api/chunks/{chunk}", {"graph_id": world.graphs[1]})


def _pause(world: _World, chunk: str) -> None:
    world.ok("post", f"/api/chunks/{chunk}/pause", {})
    world.ok("post", f"/api/chunks/{chunk}/resume", {})


@pytest.mark.parametrize("act", [_demote, _requeue, _restart, _migrate, _edit, _pause])
def test_an_act_that_only_moves_a_chunk_leaves_its_person(world: _World, act: Callable[[_World, str], None]) -> None:
    chunk = world.chunk("1", promote=True)
    before = world.facts(chunk)
    world.sign_in("bob")

    act(world, chunk)

    assert world.facts(chunk) == before


def test_grouping_into_a_chunk_not_promoted_leaves_its_person(world: _World) -> None:
    survivor, merged = world.chunk("1"), world.chunk("2")
    world.sign_in("bob")

    world.ok("post", f"/api/chunks/{survivor}/group", {"merge_chunk_ids": [merged]})

    assert world.facts(survivor) == [("ada", "ingested")]


def test_editing_retiring_and_enabling_a_cadence_leave_its_person(world: _World) -> None:
    cadence = world.cadence()
    url = f"/api/cadences/{cadence['cadence_id']}"
    world.sign_in("bob")

    world.ok("patch", url, {"name": "Renamed"}, etag=cadence["revision"])
    world.ok("post", f"{url}/retire", {})
    world.ok("post", f"{url}/enable", {})

    assert world.facts(cadence["cadence_id"]) == [("ada", "created")]


# --- sign-in off ---


def test_with_sign_in_off_every_read_answers_operator(tmp_path: Path) -> None:
    hub = build_hub(tmp_path)
    chunk = ingest(hub, [{"source": "default", "ref": "1"}])
    cadence = hub.default_adapter(CadenceAuthoring).create(
        CadenceShape(slug="c", spacing="1h", chores=()),
        project=project_record(hub, default_project(hub.engine)),
        ctx=ChangeContext(actor="usr_ada", door=Door.API),
        may_admit=True,
    )
    with hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.update(s.accountable_facts).values(user_id=person("usr_ada").user_id)))

    people = hub.default_adapter(AccountablePeople)

    assert people.person_of(chunk_subject(chunk)) == "operator"
    assert people.person_of(cadence_subject(cadence.cadence_id, cadence.slug)) == "operator"
    assert people.people_of(CADENCE, [cadence.cadence_id]) == {cadence.cadence_id: "operator"}
    operator = {"user_id": "operator", "name": "operator"}
    detail = hub.client.get(f"/api/chunks/{chunk}").json()
    assert detail["accountable"] == operator
    assert detail["awaiting_person"] is None
    assert hub.client.get("/api/chunks?awaiting_person=true").json()["chunks"] == []
    assert hub.client.get("/api/cadences").json()[0]["awaiting_person"] is None
    assert [(fact["person"], fact["cause"]) for fact in detail["accountable_history"]] == [
        ({"user_id": "usr_ada", "name": "usr_ada"}, "promoted"),
        ({"user_id": "usr_ada", "name": "usr_ada"}, "ingested"),
    ]
    assert hub.client.get(f"/api/cadences/{cadence.cadence_id}").json()["accountable"] == operator
