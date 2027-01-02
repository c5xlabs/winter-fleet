"""The view routes over a store holding two projects: a member granted only ``winter`` reads nothing of ``blizzard``'s
from any route that keeps to the request's narrowed reads, finds a hidden record exactly as missing as an unknown one,
and is shown no runner, forge or credential; a guest of the whole tenant reads every row in full, at the statement
counts pinned here."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import sqlalchemy as sa
from fastapi.routing import APIRoute

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.route_classes import HUB_LEVEL, HUMAN, OWED_NARROWING, api_routes
from tests.support.scaffolding import FakeWorkSource, count_queries, hub_scoped, make_ready
from tests.support.sentinel_world import SentinelRunner, definition
from tests.support.step_grants import ACTING
from tests.support.two_projects_garden import CALL_PROJECT_ALIASES, Garden, GardenRows, garden_paths, seed_garden
from tests.support.two_projects_history import History, HistoryRows, history_paths, seed_history
from tests.support.two_projects_world import (
    RUNNER_ID,
    RUNNER_NAME,
    ProjectRows,
    TwoProjects,
    ok,
    submitted,
    two_projects,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.api.access import gate_of
from winter_fleet.hub.domain.chunk.model import WorkRef
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.work_sources.source import WorkItem, WorkSourceError

#: The repository fields every release has answered as strings, and never ``null``.
_REPOSITORY_STRINGS = ("forge_id", "forge_slug", "forge_name", "credential_id", "credential_slug", "credential_name")


@pytest.fixture
def world(tmp_path: Path) -> TwoProjects:
    flags = resolve_flags(
        FLAG_REGISTRY, "hub", {"project-access": True, "access-keys": True, "agent-access": True, "sentinels": True}
    ).flags
    return two_projects(tmp_path, flags=flags)


@pytest.fixture
def garden(world: TwoProjects) -> Garden:
    return seed_garden(world)


@pytest.fixture
def history(world: TwoProjects, garden: Garden) -> History:
    guest = builtin_role(world.hub, Role.GUEST)
    for rows in (world.winter, world.blizzard):
        area = {"kind": "project", "project_id": rows.project}
        body = {"name": rows.project, "role_id": guest, "area": area}
        ok(world.hub.client.post("/api/identities", headers=world.admin, json=body), 201)
        doc = definition(f"{rows.slug}-sentinel", acts_as=rows.project)
        ok(world.hub.client.put("/api/sentinels", headers=world.admin, json=doc))
        _converse(world, rows)
    return seed_history(world, extra_permissions=(Permission.USER_MANAGE, Permission.CHUNK_INGEST))


def _converse(world: TwoProjects, rows: ProjectRows) -> None:
    """Have the tenant's runner hold one conversation of ``rows``' sentinel, in which it names the project."""
    runner = SentinelRunner(world.hub, RUNNER_ID)
    ok(runner.register({"serves": "tenant"}), 201)
    wake = f"/api/sentinels/{rows.slug}-sentinel/wakes"
    ok(world.hub.client.post(wake, headers=world.admin, json={"project": rows.project}))
    conversation = runner.taken()
    ok(runner.start(conversation))
    ok(runner.ship(conversation, 0, f"read {rows.project}"))


def _conversation(world: TwoProjects, rows: ProjectRows) -> str:
    """The id of the one conversation of ``rows``' sentinel."""
    [shown] = ok(world.get(f"/api/sentinels/{rows.slug}-sentinel/conversations", world.admin))
    return shown["conversation_id"]


def _tenant_gated(route: APIRoute) -> bool:
    specs = [spec for each in route.dependant.dependencies if (spec := gate_of(each.call)) is not None]
    return [spec.at for spec in specs] == ["tenant"]


def _views(world: TwoProjects) -> tuple[list[str], list[str]]:
    """The paths of the view routes no list still owes: those gated across the tenant, and the rest."""
    routes = {route.path: route for route in api_routes(world.hub.wired_app) if "GET" in (route.methods or ())}
    # A session cannot read a key's self view.
    session_routes = HUMAN.keys() - HUB_LEVEL - OWED_NARROWING - {("GET", "/api/keys/self")}
    kept = [path for method, path in sorted(session_routes) if method == "GET"]
    gated = [path for path in kept if _tenant_gated(routes[path])]
    return gated, [path for path in kept if path not in gated]


def _paths(path: str, rows: ProjectRows, world: TwoProjects, garden: GardenRows, history: HistoryRows) -> list[str]:
    """``path`` naming each of ``rows``', ``garden``'s and ``history``'s records it can."""
    if paths := garden_paths(path, rows, garden) or history_paths(path, rows, history):
        return paths
    if path == "/api/run-as-choices":
        return [f"{path}?project={rows.project}"]
    if path == "/api/work-items":
        return [f"{path}?chunk_id={world.winter.chunk}&chunk_id={world.blizzard.chunk}"]
    named = {
        "project": rows.project,
        "repository": rows.repository,
        "source": rows.source,
        "graph_id": world.graph,
        "key": world.urgency,
        "digest": world.icon,
        "chunk_id": rows.chunk,
        "submission_id": rows.submission,
        "flow_id": rows.flow,
        "sentinel": f"{rows.slug}-sentinel",
        "conversation_id": _conversation(world, rows),
    }
    if path == "/api/work-sources/{source}/items/{ref}":
        return [f"/api/work-sources/hub/items/{ref}" for ref in (rows.item, rows.fleet_item)]
    if path == "/api/work-sources/{source}/items":
        return ["/api/work-sources/hub/items"]
    if path in ("/api/chunks/{chunk_id}/work-items", "/api/chunks/{chunk_id}/pm-items"):
        return [path.format(chunk_id=chunk) for chunk in (rows.chunk, rows.item_chunk, f"ch_{rows.fleet_item}")]
    return [re.sub(r"\{(\w+)(?::path)?\}", lambda match: named.get(match[1], "any"), path)]


def test_a_member_of_one_project_reads_nothing_of_the_others(
    world: TwoProjects, garden: Garden, history: History
) -> None:
    world = submitted(world)
    gated, shown = _views(world)
    paths = [each for path in shown for each in _paths(path, world.winter, world, garden.winter, history.winter)]
    paths += [f"{path}?include_retired=true" for path in ("/api/work-sources", "/api/repositories")]
    paths += ["/api/urgencies?retired=true", f"/api/chunks/ch_{world.crossing_item}/work-items"]
    paths += [f"/api/work-sources/hub/items/{world.crossing_item}"]
    leaks: dict[str, list[str]] = {}

    for path in paths:
        answer = world.hub.client.get(path, headers=history.reader)
        assert answer.status_code == 200, f"{path}: {answer.text}"
        found = [
            each
            for each in world.blizzard.markers | garden.blizzard.markers | world.tenant_markers
            if each in answer.text
        ]
        if found:
            leaks[path] = found

    assert leaks == {}
    identities = ok(world.get("/api/identities", history.reader))
    assert [identity["name"] for identity in identities] == [world.winter.project]
    sentinels = ok(world.get("/api/sentinels", history.reader))
    assert [sentinel["name"] for sentinel in sentinels] == [f"{world.winter.slug}-sentinel"]
    shown = world.get(f"/api/sentinels/conversations/{_conversation(world, world.winter)}", history.reader)
    assert (ok(shown)["conversation"]["runner"], len(ok(shown)["turns"])) == (None, 1)
    hidden = world.get(f"/api/sentinels/conversations/{_conversation(world, world.blizzard)}", history.reader)
    assert hidden.status_code == 404
    refused = {
        path: world.get(_paths(path, world.winter, world, garden.winter, history.winter)[0], history.reader)
        for path in gated
    }
    assert {path: answer.status_code for path, answer in refused.items()} == dict.fromkeys(gated, 403)
    problems = {path: answer.text.replace("urn:blizzard:problem:", "") for path, answer in refused.items()}
    assert [path for path, text in problems.items() if any(each in text for each in world.blizzard.markers)] == []


@pytest.mark.parametrize("permission", [Permission.CADENCE_EDIT, Permission.CHUNK_INGEST])
def test_run_as_choices_are_scoped_to_the_writable_project(world: TwoProjects, permission: Permission) -> None:
    project = world.winter.project
    role = seed_role(world.hub, [permission])
    editor = seed_member_with(world.hub, "writer", {project: role})
    identity = ok(
        world.hub.client.post(
            "/api/identities",
            headers=world.admin,
            json={"name": "reviewer", "role_id": role, "area": {"kind": "project", "project_id": project}},
        ),
        201,
    )
    assert world.get(f"/api/projects/{project}/cadences", editor).status_code == 403
    choices = ok(world.get("/api/run-as-choices", editor, project=project))
    inferred = world.get("/api/ingest-run-as-choices", editor)
    if permission == Permission.CHUNK_INGEST:
        assert world.get("/api/projects", editor).status_code == 403
        assert ok(inferred) == choices
    else:
        assert inferred.status_code == 403
    assert [row["identity"] for row in choices if row["kind"] == "identity"] == [
        {"name": "reviewer", "identity_id": identity["identity_id"]}
    ]
    assert world.get("/api/run-as-choices", editor, project=world.blizzard.project).status_code == 404
    other = world.blizzard.project
    unrelated = seed_role(world.hub, [Permission.CHUNK_CONTROL])
    scoped = seed_member_with(world.hub, "scoped", {project: role, other: unrelated})
    assert world.get("/api/run-as-choices", scoped, project=other).status_code == 403


def test_project_viewer_sees_acting_steps_of_the_configured_mint(world: TwoProjects) -> None:
    definition = ACTING.replace("name: default", "name: custom")
    ok(world.hub.client.post("/api/graphs", headers=world.admin, json={"definition_yaml": definition}), 201)
    ok(world.hub.client.patch("/api/settings", headers=world.admin, json={"default_graph": "custom"}))
    preview = ok(world.get(f"/api/projects/{world.winter.project}/run-as-default-graph", world.member))
    assert preview == {"name": "custom", "steps": ["build", "review"], "targets": []}


def test_project_viewer_can_preview_an_unminted_default_without_tenant_settings(world: TwoProjects) -> None:
    assert world.get("/api/settings", world.member).status_code == 403
    ok(world.hub.client.patch("/api/settings", headers=world.admin, json={"default_graph": "first-item"}))
    before = ok(world.get("/api/graphs", world.member))
    assert all(graph["name"] != "first-item" for graph in before)
    preview = ok(world.get(f"/api/projects/{world.winter.project}/run-as-default-graph", world.member))
    assert preview == {"name": "first-item", "steps": [], "targets": ["bas-dwf", "adv-dwf", "bas-hwf"]}
    assert ok(world.get("/api/graphs", world.member)) == before
    assert world.get(f"/api/projects/{world.blizzard.project}/run-as-default-graph", world.member).status_code == 404


def test_the_tenants_own_records_take_the_tenants_gate(world: TwoProjects) -> None:
    gated, _ = _views(world)

    assert set(gated) >= {
        "/api/hosts",
        "/api/runners",
        "/api/runners/{runner_id}",
        "/api/runners/{runner_id}/next-claim",
        "/api/forges",
        "/api/credentials",
        "/api/secrets",
        "/api/subscriptions",
        "/api/settings",
        "/api/env-timeline",
    }


@pytest.mark.parametrize(
    "path",
    [
        "/api/projects/{project}",
        "/api/projects/{project}/source-links",
        "/api/projects/{project}/repository-links",
        "/api/projects/{project}/checks",
        "/api/projects/{project}/repository-links/blizzard-blizzard-code/checks",
        "/api/repositories/{repository}",
        "/api/repositories/{repository}/checks",
        "/api/work-sources/{source}",
        "/api/work-sources/{source}/items",
        "/api/work-sources/hub/items/{ref}",
        "/api/chunks/{chunk}/work-items",
        "/api/chunks/{chunk}",
        "/api/chunks/{chunk}/close-diagnostic",
        "/api/chunks/{chunk}/landing-facts",
        "/api/chunks/{chunk}/flow-submissions",
        "/api/flows/{flow}",
        "/api/flows/{flow}/record",
    ],
)
def test_a_hidden_record_answers_as_an_unknown_one(world: TwoProjects, path: str) -> None:
    hidden = submitted(world).blizzard
    [name] = re.findall(r"\{(\w+)\}", path)
    value = {
        "project": hidden.project,
        "repository": hidden.repository,
        "source": hidden.source,
        "ref": hidden.item,
        "chunk": hidden.chunk,
        "flow": hidden.flow,
    }[name]

    answer = world.get(path.format(**{name: value}), world.member)
    unknown = world.get(path.format(**{name: "777"}), world.member)

    assert answer.status_code == unknown.status_code == 404, answer.text
    assert answer.text.replace(value, "777") == unknown.text
    assert world.get(path.format(**{name: value}), world.guest).status_code != 404


def test_a_hidden_project_filter_answers_as_an_unknown_one(world: TwoProjects) -> None:
    for path in (
        "/api/chunks",
        "/api/queue",
        "/api/backlog",
        "/api/chunk-counts",
        "/api/findings",
        "/api/findings/classes",
        "/api/garden-proposals",
        "/api/routines",
        "/api/scopes",
        "/api/cadences",
        "/api/runs",
        "/api/events",
        "/api/events/actors",
        "/api/activity",
        "/api/config/changes",
    ):
        hidden = world.get(path, world.member, project=world.blizzard.project)
        unknown = world.get(path, world.member, project="777")

        assert hidden.status_code == unknown.status_code == 422, hidden.text
        assert hidden.text.replace(world.blizzard.project, "777") == unknown.text


def test_a_member_lists_what_its_project_links_and_every_graph_and_urgency(world: TwoProjects) -> None:
    sources = ok(world.get("/api/work-sources", world.member))["sources"]
    repositories = ok(world.get("/api/repositories", world.member))["repositories"]

    assert [source["slug"] for source in sources] == ["hub", world.winter.source]
    assert [sources[1][key] for key in _REPOSITORY_STRINGS] == [None] * 6
    assert [repository["repository_id"] for repository in repositories] == [world.winter.repository]
    assert [repositories[0][key] for key in _REPOSITORY_STRINGS] == [""] * 6
    assert repositories == [ok(world.get(f"/api/repositories/{world.winter.repository}", world.member))]
    assert ok(world.get("/api/graphs", world.member)) == ok(world.get("/api/graphs", world.guest))
    # Every urgency, each counting the open chunks of `winter` alone.
    listed = {view["slug"]: view["open_chunks"] for view in ok(world.get("/api/urgencies", world.member))["urgencies"]}
    every = {view["slug"]: view["open_chunks"] for view in ok(world.get("/api/urgencies", world.guest))["urgencies"]}
    assert listed.keys() == every.keys() == {"standard", "now"}
    assert 0 < listed["standard"] < every["standard"]


def test_no_work_item_names_a_runner_to_a_member_of_one_project(world: TwoProjects) -> None:
    items = ok(world.get("/api/work-sources/hub/items", world.member))["items"]
    authors = {item["ref"]: item["author"] for item in items}

    assert authors.keys() == {world.winter.item, world.winter.fleet_item, world.crossing_item}
    assert {(author["runner_id"], author["runner_name"]) for author in authors.values()} == {(None, None)}
    # The fleet stays the author, and the chunk that filed the item is named when the member sees it.
    assert authors[world.winter.fleet_item]["kind"] == "fleet"
    assert authors[world.winter.fleet_item]["chunk_id"] == world.winter.chunk
    assert authors[world.crossing_item]["chunk_id"] is None
    [entry] = ok(world.get(f"/api/chunks/ch_{world.crossing_item}/work-items", world.member))["items"]
    assert (entry["author"]["runner_id"], entry["author"]["runner_name"], entry["author"]["chunk_id"]) == (None,) * 3


def test_an_edited_or_withdrawn_item_names_no_runner_to_a_member_of_one_project(world: TwoProjects) -> None:
    editor = seed_role(world.hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])
    headers = seed_member_with(world.hub, "editor", {world.winter.project: editor})
    path = f"/api/work-sources/hub/items/{world.crossing_item}"

    edited = world.hub.client.patch(path, json={"title": "winter item renamed"}, headers=headers)
    withdrawn = world.hub.client.delete(path, headers=headers)

    for answer in (edited, withdrawn):
        author = ok(answer)["author"]
        assert (author["kind"], author["runner_id"], author["runner_name"], author["chunk_id"]) == (
            "fleet",
            None,
            None,
            None,
        )


_REASON = "the forge refused the credential at https://forge.internal/api"


class _RefusedSource(FakeWorkSource):
    """A source every read of which fails with a message naming the forge."""

    def fetch(self, pointer: WorkRef) -> WorkItem:
        raise WorkSourceError(_REASON)


class _RefusedBatchSource(_RefusedSource):
    """A :class:`_RefusedSource` read in batches."""

    def fetch_many(
        self, pointers: Sequence[WorkRef], *, include_comments: bool
    ) -> Mapping[WorkRef, WorkItem | WorkSourceError]:
        return {pointer: WorkSourceError(_REASON) for pointer in pointers}


@pytest.mark.parametrize(
    ("failure", "shown"),
    [
        ("build", "work source winter-issues could not be read"),
        ("fetch", "winter-issues#1 could not be read"),
        ("batch", "winter-issues#1 could not be read"),
    ],
)
def test_a_failed_source_read_gives_its_reason_only_to_a_tenant_wide_reader(
    world: TwoProjects, monkeypatch: pytest.MonkeyPatch, failure: str, shown: str
) -> None:
    source = world.winter.source
    if failure == "build":
        monkeypatch.setattr(world.hub.work_sources, "get", Mock(side_effect=WorkSourceError(_REASON)))
    else:
        failing = _RefusedSource(name=source) if failure == "fetch" else _RefusedBatchSource(name=source)
        monkeypatch.setattr(world.hub.work_sources, "get", {source: failing}.get)

    for path in (f"/api/chunks/{world.winter.chunk}/work-items", f"/api/work-items?chunk_id={world.winter.chunk}"):
        limited = world.hub.client.get(path, headers=world.member)
        full = world.hub.client.get(path, headers=world.guest)

        [entry] = _entries(ok(limited), world.winter.chunk)
        assert (entry["error"], entry["title"]) == (shown, None)
        assert _REASON not in limited.text
        assert [each["error"] for each in _entries(ok(full), world.winter.chunk)] == [_REASON]


def _entries(answer: dict[str, Any], chunk: str) -> list[dict[str, Any]]:
    return answer["items"] if "items" in answer else answer["chunks"][chunk]


def test_a_guest_of_the_tenant_reads_every_row_in_full(world: TwoProjects, garden: Garden, history: History) -> None:
    world = submitted(world)
    projects = ok(world.get("/api/projects", world.guest))["projects"]
    sources = ok(world.get("/api/work-sources", world.guest))["sources"][1:]
    repositories = ok(world.get("/api/repositories", world.guest))["repositories"]
    items = ok(world.get("/api/work-sources/hub/items", world.guest))["items"]

    assert {project["slug"] for project in projects} == {"winter", "blizzard"}
    assert {source["slug"] for source in sources} == {world.winter.source, world.blizzard.source}
    assert {repository["repository_id"] for repository in repositories} == {
        world.winter.repository,
        world.blizzard.repository,
    }
    assert all(record[key] for record in (*sources, *repositories) for key in _REPOSITORY_STRINGS)
    fleet = {item["ref"]: item["author"] for item in items if item["author"]["kind"] == "fleet"}
    assert fleet.keys() == {world.winter.fleet_item, world.blizzard.fleet_item, world.crossing_item}
    assert {(author["runner_id"], author["runner_name"]) for author in fleet.values()} == {(RUNNER_ID, RUNNER_NAME)}
    assert fleet[world.crossing_item]["chunk_id"] == world.blizzard.chunk
    identities = ok(world.get("/api/identities", history.everywhere))
    assert {identity["name"] for identity in identities} == {world.winter.project, world.blizzard.project}
    sentinels = ok(world.get("/api/sentinels", history.everywhere))
    assert len(sentinels) == 2
    for path in set(_views(world)[1]) - CALL_PROJECT_ALIASES:
        for rows, planted, happened in (
            (world.winter, garden.winter, history.winter),
            (world.blizzard, garden.blizzard, history.blizzard),
        ):
            each = _paths(path, rows, world, planted, happened)[0]
            assert world.hub.client.get(each, headers=history.everywhere).status_code == 200, each


def test_awaiting_person_filter_keeps_only_visible_marked_chunks(world: TwoProjects) -> None:
    table = s.accountable_facts
    marked = {world.winter.chunk, world.blizzard.chunk}
    with world.hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.update(table).where(table.c.subject_id.in_(marked)).values(user_id="operator")))
    for caller, visible in ((world.guest, marked), (world.member, {world.winter.chunk})):
        rows = ok(world.get("/api/chunks", caller))["chunks"]
        expected = {row["chunk_id"] for row in rows if row["awaiting_person"] is not None}
        assert expected & marked == visible
        page = ok(world.get("/api/chunks", caller, awaiting_person="true"))
        assert {row["chunk_id"] for row in page["chunks"]} == expected


@pytest.mark.parametrize(("path", "statements"), [("/api/chunks", 92), ("/api/queue", 42), ("/api/backlog", 41)])
def test_a_tenant_wide_members_listing_costs_the_same_however_many_chunks(
    world: TwoProjects, path: str, statements: int
) -> None:
    rows = "chunks" if path == "/api/chunks" else "entries"

    def listed() -> int:
        return len(ok(world.get(path, world.guest))[rows])

    # Half of what is added is promoted, so the queue and the backlog both hold chunks at each count, and both grow.
    def add(refs: range) -> None:
        for ref in refs:
            body = {"tokens": [f"{world.winter.source}:{ref}"], "project": world.winter.project}
            chunk = ok(world.hub.client.post("/api/chunks", json=body, headers=world.admin), 201)["chunk_id"]
            if ref % 2:
                make_ready(world.hub, chunk)

    add(range(2, 6))
    few = listed()
    before = count_queries(world.hub.engine, listed)
    add(range(6, 16))

    assert 0 < few < listed()
    assert (before, count_queries(world.hub.engine, listed)) == (statements, statements)
