"""Cadences as configured records over HTTP (component tier): each verb's status and body, the refusals naming the
field, ``If-Match`` conflicts, retire and enable that change nothing writing nothing, the list filters, the admission
a promoting write needs, and a list whose queries stay flat as its cadences grow — a real hub app driven through
``TestClient``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.packaged_graphs import packaged_default_yaml
from tests.support.reach_seeds import builtin_role, seed_member_with, seed_role
from tests.support.refusal_observation import app_spec, declared_refusal_mismatches
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    capture_statements,
    count_queries,
    default_project,
    hub_scoped,
    project_record,
    seed_session,
    seed_user,
    stamp,
)
from tests.support.step_grants import ACCESS_FLAGS
from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.api.held import Held
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.cadence.model import Cadence, CadenceEdit
from winter_fleet.hub.domain.cadence.services import CadenceAuthoring
from winter_fleet.hub.domain.config.changes import ChangeContext, Door
from winter_fleet.hub.domain.garden.routines import RoutineAuthoring
from winter_fleet.hub.domain.garden.scopes import ScopeRegistry, ScopeSlug
from winter_fleet.hub.domain.graph.authoring import DefaultGraphService
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.sweeps.roster import SweepRoster
from winter_fleet.hub.graphs import PACKAGED as PACKAGED_GRAPHS
from winter_fleet.hub.store import schema
from winter_fleet.wire.cadence import REVISION_CONFLICT, RevisionConflictProblem
from winter_fleet.wire.run_as import MAY_NOT_RUN_AS

_CTX = ChangeContext(actor="operator", door=Door.API)


@pytest.fixture
def hub(tmp_path: Path) -> HubHarness:
    return build_hub(tmp_path)


def _project(hub: HubHarness) -> str:
    return default_project(hub.engine)


def _routine(hub: HubHarness, slug: str, scope: str = "blizzard") -> None:
    graph = hub.default_adapter(DefaultGraphService).ensure_default(
        PACKAGED_GRAPHS.default.doc, definition_yaml=packaged_default_yaml()
    )
    hub.default_adapter(RoutineAuthoring).create(
        project=project_record(hub, _project(hub)),
        ctx=_CTX,
        slug=slug,
        graph_name=graph.name,
        default_scope_slug=ScopeSlug.parse(scope),
    )


def _post(hub: HubHarness, body: dict[str, Any]) -> Any:
    return hub.client.post(f"/api/projects/{_project(hub)}/cadences", json=body)


def _create(hub: HubHarness, slug: str = "evening", **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"slug": slug, "spacing": "10d", **fields}
    resp = _post(hub, body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _changes(hub: HubHarness) -> list[dict[str, Any]]:
    resp = hub.client.get("/api/config/changes", params={"record_kind": "cadence"})
    assert resp.status_code == 200, resp.text
    return list(reversed(resp.json()["changes"]))


def test_create_answers_201_with_the_view_its_chores_and_attention(hub: HubHarness) -> None:
    _routine(hub, "arch")

    body = _create(
        hub,
        name="Evening sweep",
        schedule={"cron": "0 20 * * *", "zone": "America/Chicago"},
        chores=[
            {"key": "arch", "routine": "arch", "scopes": "all", "mode": "delta"},
            {"key": "ghost", "routine": "nope"},
        ],
    )

    assert body["cadence_id"].startswith("cad_")
    assert (body["slug"], body["name"], body["revision"], body["retired"]) == ("evening", "Evening sweep", 1, False)
    assert body["schedule"] == {"cron": "0 20 * * *", "zone": "America/Chicago"}
    assert (body["spacing_minutes"], body["anchor"]) == (10 * 24 * 60, "started")
    assert [(c["key"], c["scopes"], c["mode"], c["promote"]) for c in body["chores"]] == [
        ("arch", "all", "delta", True),
        ("ghost", None, "full", True),
    ]
    assert all(c["chore_id"].startswith("chr_") for c in body["chores"])
    assert body["attention"] == [{"reason": "routine_unknown", "chore": "ghost", "scope": None}]
    assert body["project_id"] == _project(hub)
    [row] = _changes(hub)
    assert (row["record_key"], row["op"], row["project_id"]) == ("evening", "create", _project(hub))


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"spacing": None}, "schedule"),
        ({"schedule": {"cron": "0 0 * * * *", "zone": "UTC"}}, "schedule.cron"),
        ({"schedule": {"cron": "0 20 * * *", "zone": "Mars/Base"}}, "schedule.zone"),
        ({"spacing": "0m"}, "spacing"),
        ({"anchor": "whenever"}, "anchor"),
        ({"chores": [{"key": "a", "routine": "r"}, {"key": "a", "routine": "r"}]}, "chores[1].key"),
    ],
)
def test_a_create_that_cannot_mean_anything_is_422_naming_the_field(
    hub: HubHarness, fields: dict[str, Any], field: str
) -> None:
    resp = _post(hub, {"slug": "evening", "spacing": "1d", **fields})

    assert resp.status_code == 422, resp.text
    if field == "anchor":
        assert resp.json()["detail"][0]["loc"] == ["body", field]
    else:
        assert resp.json()["type"] == "urn:blizzard:problem:config-field-invalid"
        assert resp.json()["errors"][0]["loc"] == ["body", field]
    assert _changes(hub) == []


def test_a_create_naming_an_unknown_anchor_is_the_validation_422(hub: HubHarness) -> None:
    resp = _post(hub, {"slug": "evening", "spacing": "1d", "anchor": "whenever"})

    assert resp.status_code == 422, resp.text
    assert (resp.json()["detail"][0]["loc"], resp.json()["detail"][0]["type"]) == (["body", "anchor"], "enum")


def test_a_slug_its_project_holds_is_422(hub: HubHarness) -> None:
    _create(hub)

    resp = _post(hub, {"slug": "evening", "spacing": "1d"})

    assert resp.status_code == 422, resp.text


def test_an_edit_naming_an_unknown_anchor_is_422_at_the_body_and_changes_nothing(hub: HubHarness) -> None:
    created = _create(hub, anchor="finished")

    resp = hub.client.patch(
        f"/api/cadences/{created['cadence_id']}", json={"anchor": "whenever"}, headers={"If-Match": "1"}
    )

    assert resp.status_code == 422, resp.text
    assert (resp.json()["detail"][0]["loc"], resp.json()["detail"][0]["type"]) == (["body", "anchor"], "enum")
    reread = hub.client.get(f"/api/cadences/{created['cadence_id']}")
    assert (reread.json()["anchor"], reread.json()["revision"]) == ("finished", 1)


def test_a_patch_edits_only_its_fields_keeps_a_kept_chores_id_and_409s_on_a_stale_if_match(hub: HubHarness) -> None:
    created = _create(hub, chores=[{"key": "arch", "routine": "arch"}])
    [chore] = created["chores"]
    url = f"/api/cadences/{created['cadence_id']}"

    edited = hub.client.patch(
        url, json={"chores": [{"key": "arch", "routine": "arch", "promote": False}]}, headers={"If-Match": "1"}
    )

    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert (body["revision"], body["spacing_minutes"]) == (2, 10 * 24 * 60)
    assert [(c["chore_id"], c["promote"]) for c in body["chores"]] == [(chore["chore_id"], False)]
    assert [d["field"] for d in _changes(hub)[-1]["diff"]] == ["chores.arch"]
    stale = hub.client.patch(url, json={"name": "late"}, headers={"If-Match": "1"})
    spec = app_spec(hub.client)
    assert (
        declared_refusal_mismatches(spec, stale, "patch", "/api/cadences/{cadence_id}", 409, RevisionConflictProblem)
        == []
    )
    assert stale.json().get("type") == REVISION_CONFLICT


def test_a_create_or_edit_whose_chores_name_no_urgency_reads_urgencies_only_for_its_view(hub: HubHarness) -> None:
    with capture_statements(hub.engine) as statements:
        created = _create(hub, chores=[{"key": "arch", "routine": "arch"}])
        edited = hub.client.patch(
            f"/api/cadences/{created['cadence_id']}",
            json={"chores": [{"key": "arch", "routine": "arch", "promote": False}]},
            headers={"If-Match": "1"},
        )
        assert edited.status_code == 200, edited.text

    # Each response's view joins the tenant's urgencies once; resolving the chores' urgencies adds no read.
    assert len([sql for sql, _ in statements if "FROM urgencies" in sql]) == 2


def test_a_patch_clears_a_field_with_null_and_refuses_a_null_name(hub: HubHarness) -> None:
    created = _create(hub, schedule={"cron": "0 20 * * *", "zone": "UTC"})
    url = f"/api/cadences/{created['cadence_id']}"

    cleared = hub.client.patch(url, json={"spacing": None})
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["spacing_minutes"], cleared.json()["anchor"]) == (None, None)

    refused = hub.client.patch(url, json={"name": None})
    assert refused.status_code == 422, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:config-field-invalid"
    assert refused.json()["errors"][0]["loc"] == ["body", "name"]
    emptied = hub.client.patch(url, json={"schedule": None})
    assert emptied.status_code == 422, emptied.text
    assert emptied.json()["type"] == "urn:blizzard:problem:config-field-invalid"
    assert emptied.json()["errors"][0]["loc"] == ["body", "schedule"]


def test_a_null_chores_is_422_on_chores_and_changes_nothing(hub: HubHarness) -> None:
    created = _create(hub, chores=[{"key": "arch", "routine": "arch"}])
    url = f"/api/cadences/{created['cadence_id']}"

    refused = hub.client.patch(url, json={"chores": None})

    assert refused.status_code == 422, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:config-field-invalid"
    assert [(d["loc"], d["msg"]) for d in refused.json()["errors"]] == [(["body", "chores"], "must not be null")]
    reread = hub.client.get(url).json()
    assert (reread["revision"], reread["chores"]) == (created["revision"], created["chores"])


def test_an_unknown_cadence_is_404(hub: HubHarness) -> None:
    assert hub.client.get("/api/cadences/cad_nope").status_code == 404
    assert hub.client.patch("/api/cadences/cad_nope", json={"name": "x"}).status_code == 404
    assert hub.client.post("/api/cadences/cad_nope/retire", json={}).status_code == 404


def test_retire_and_enable_are_idempotent_and_write_nothing_when_redundant(hub: HubHarness) -> None:
    created = _create(hub)
    url = f"/api/cadences/{created['cadence_id']}"

    first = hub.client.post(f"{url}/retire", json={"by": "paul"})
    again = hub.client.post(f"{url}/retire", json={"by": "paul"})

    assert (first.status_code, again.status_code) == (202, 202)
    assert (first.json()["retired"], again.json()["revision"]) == (True, 2)
    assert first.json()["attention"] == []
    enabled = hub.client.post(f"{url}/enable", json={})
    enabled_again = hub.client.post(f"{url}/enable", json={})
    assert (enabled.json()["retired"], enabled_again.json()["revision"]) == (False, 3)
    assert [row["op"] for row in _changes(hub)] == ["create", "retire", "enable"]


def test_the_lists_filter_by_project_and_hide_a_retired_cadence_unless_asked(hub: HubHarness) -> None:
    kept = _create(hub, "kept")
    gone = _create(hub, "gone")
    assert hub.client.post(f"/api/cadences/{gone['cadence_id']}/retire", json={}).status_code == 202

    def slugs(url: str, **params: Any) -> list[str]:
        resp = hub.client.get(url, params=params)
        assert resp.status_code == 200, resp.text
        return sorted(c["slug"] for c in resp.json())

    project = _project(hub)
    assert slugs("/api/cadences") == ["kept"]
    assert slugs("/api/cadences", include_retired=True) == ["gone", "kept"]
    assert slugs("/api/cadences", project=project) == ["kept"]
    assert slugs(f"/api/projects/{project}/cadences", include_retired=True) == ["gone", "kept"]
    assert hub.client.get(f"/api/cadences/{kept['cadence_id']}").json()["slug"] == "kept"
    assert hub.client.get("/api/cadences", params={"project": "nowhere"}).status_code == 422
    assert hub.client.get("/api/projects/nowhere/cadences").status_code == 404


def test_a_promoting_write_needs_chunk_control_and_retire_never_asks_it(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)
    project = _project(hub)
    admin = {"Cookie": f"bz_session={seed_session(hub, seed_user(hub, username='root', role=Role.SUPERUSER))}"}
    editor = seed_member_with(hub, "editor", {project: seed_role(hub, [Permission.CADENCE_EDIT])})
    promoting = {"chores": [{"key": "arch", "routine": "arch"}]}
    create_url = f"/api/projects/{project}/cadences"
    created = {"slug": "evening", "spacing": "1d", **promoting}
    assert hub.client.post(create_url, json=created, headers=editor).status_code == 403
    held_body = {"slug": "held", "spacing": "1d", "chores": [{"key": "arch", "routine": "arch", "promote": False}]}
    held = hub.client.post(create_url, json=held_body, headers=admin).json()
    url = f"/api/cadences/{held['cadence_id']}"

    assert hub.client.patch(url, json=promoting, headers=editor).status_code == 403
    assert hub.client.post(f"{url}/retire", json={}, headers=editor).status_code == 202
    assert hub.client.patch(url, json=promoting, headers=editor).status_code == 200
    assert hub.client.post(f"{url}/enable", json={}, headers=editor).status_code == 403
    assert hub.client.post(f"{url}/retire", json={}, headers=editor).status_code == 202


def _identity_choice(hub: HubHarness, name: str) -> dict[str, str]:
    identity = hub.client.post(
        "/api/identities",
        json={
            "name": name,
            "role_id": builtin_role(hub, Role.ADMIN),
            "area": {"kind": "project", "project_id": _project(hub)},
        },
    )
    assert identity.status_code == 201, identity.text
    return {"kind": "identity", "identity_id": identity.json()["identity_id"]}


def _seed(hub: HubHarness, count: int, kind: str) -> None:
    for scope in ("blizzard", "other"):
        hub.default_adapter(ScopeRegistry).ensure(project_record(hub, _project(hub)), ScopeSlug.parse(scope), _CTX)
    for index in range(count):
        if kind != "builder":
            owner = seed_user(hub, username=f"owner-{index}", role=Role.ADMIN)
            hub.client.headers.update({"Authorization": f"Bearer {seed_session(hub, owner)}"})
        _routine(hub, f"routine-{index}")
        _create(
            hub,
            f"cadence-{index}",
            run_as=_identity_choice(hub, f"identity-{index}") if kind == "identity" else {"kind": kind},
            chores=[
                {"key": "all", "routine": f"routine-{index}", "scopes": "all"},
                {"key": "listed", "routine": f"routine-{index}", "scopes": ["blizzard", "other", "missing"]},
                {"key": "ghost", "routine": "nope"},
            ],
        )


@pytest.mark.parametrize("kind", ["builder", "person", "identity"])
def test_the_list_reads_attention_in_a_flat_number_of_queries(tmp_path: Path, kind: str) -> None:
    def seeded(count: int) -> HubHarness:
        path = tmp_path / str(count)
        path.mkdir()
        hub = build_hub(path) if kind == "builder" else build_hub(path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
        _seed(hub, count, kind)
        return hub

    few, many = seeded(1), seeded(5)

    def listed(hub: HubHarness, count: int) -> None:
        resp = hub.client.get("/api/cadences")
        assert resp.status_code == 200, resp.text
        assert len(resp.json()) == count
        assert all(c["attention"] for c in resp.json())
        if kind != "builder":
            assert all(c["run_as_editable"] and c["run_as"]["kind"] == kind for c in resp.json())

    assert count_queries(few.engine, lambda: listed(few, 1)) == count_queries(many.engine, lambda: listed(many, 5))


def test_run_as_edit_judges_the_person_the_locked_cadence_answers_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    client = hub.client
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    as_admin = {"Authorization": f"Bearer {seed_session(hub, admin)}"}
    grant = seed_role(hub, [Permission.FLEET_VIEW, Permission.CADENCE_EDIT])
    client.headers.update(seed_member_with(hub, "editor", {None: grant}))
    path = "/api/cadences/" + _create(hub)["cadence_id"]
    editor_id = client.get(path).json()["accountable"]["user_id"]
    original = CadenceAuthoring.edit

    def hand_over_before_lock(
        self: CadenceAuthoring, cadence: Cadence, edit: CadenceEdit, ctx: ChangeContext, **kwargs: Any
    ) -> Cadence:
        monkeypatch.setattr(CadenceAuthoring, "edit", original)
        body = {"from_user_id": editor_id, "to_user_id": admin.user_id}
        assert client.post("/api/handovers", json=body, headers=as_admin).json() == {
            "chunks": 0,
            "cadences": 1,
            "sentinels": 0,
        }
        return original(self, cadence, edit, ctx, **kwargs)

    monkeypatch.setattr(CadenceAuthoring, "edit", hand_over_before_lock)
    refused = client.patch(path, json={"run_as": {"kind": "person"}})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == MAY_NOT_RUN_AS
    detail = client.get(path).json()
    assert detail["accountable"]["user_id"] == admin.user_id
    assert detail["run_as"]["kind"] == "builder"


def test_demotion_blocks_steering_but_not_minting_or_retirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    owner = seed_user(hub, username="owner", role=Role.ADMIN)
    client = hub.client
    client.headers.update({"Authorization": f"Bearer {seed_session(hub, owner)}"})
    project = _project(hub)
    choice = _identity_choice(hub, "powerful")
    _routine(hub, "arch")
    created = _create(hub, run_as=choice, chores=[{"key": "one", "routine": "arch"}])
    assert created["run_as_editable"]
    path = "/api/cadences/" + created["cadence_id"]
    role = seed_role(hub, [Permission.FLEET_VIEW, Permission.CADENCE_EDIT])
    facts = schema.grant_facts
    row = stamp(
        facts,
        holder_kind="user",
        holder_id=owner.user_id,
        project_id=None,
        role_id=role,
        set_at=hub.clock.now(),
        set_by="test",
    )
    original = Held.cadence

    def demote(self: Held, work: Cadence, *, transaction: LockedTransaction | None = None) -> None:
        original(self, work, transaction=transaction)
        monkeypatch.setattr(Held, "cadence", original)
        with hub.engine.begin() as conn:
            conn.execute(hub_scoped(sa.insert(facts).values(row)))

    monkeypatch.setattr(Held, "cadence", demote)
    refused = client.patch(path, json={"name": "changed"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    assert client.get(path).json()["revision"] == created["revision"]
    assert not client.get(path).json()["run_as_editable"]
    assert not client.get("/api/cadences").json()[0]["run_as_editable"]
    for edit in ({"name": "changed"}, {"run_as": {"kind": "builder"}}):
        refused = client.patch(path, json=edit)
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"] == "urn:blizzard:problem:outranked-by-work"
        assert refused.json()["area"] == project
    assert hub.resolve_hub(SweepRoster).pass_every_tenant("cadence").error is None
    assert client.get(path + "/errands").json()[0]["last_run"]["chunk_id"]
    retired = client.post(path + "/retire", json={})
    assert retired.status_code == 202, retired.text
    assert not retired.json()["run_as_editable"]
    assert client.post(path + "/enable", json={}).status_code == 403
    assert client.get(path).json()["retired"]


@pytest.mark.parametrize("selection", [None, "all", ["blizzard"]])
def test_only_held_cadences_protect_their_routine_and_scope(tmp_path: Path, selection: str | list[str] | None) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    client = hub.client
    client.headers.update({"Authorization": f"Bearer {seed_session(hub, admin)}"})
    editor = seed_member_with(hub, "editor", {None: seed_role(hub, [Permission.FLEET_VIEW, Permission.ROUTINE_EDIT])})
    _routine(hub, "arch")
    routine = "/api/routines/" + client.get("/api/routines").json()[0]["routine_id"]
    scope = f"/api/projects/{_project(hub)}/scopes/blizzard"
    chores = [{"key": "one", "routine": "arch", "scopes": selection}]
    _create(hub, chores=chores)
    assert client.patch(routine, headers=editor, json={"default_effort": "high"}).status_code == 200
    assert client.patch(scope, headers=editor, json={"description": "updated"}).status_code == 200
    _create(hub, slug="daily", run_as={"kind": "person"}, chores=chores)
    for path, edit in (
        (routine, {"default_effort": None}),
        (scope, {"description": "changed"}),
        ("/api/scopes/blizzard", {"description": "changed"}),
    ):
        refused = client.patch(path, headers=editor, json=edit)
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"] == "urn:blizzard:problem:outranked-by-work"


@pytest.mark.parametrize("operation", ["edit", "enable", "routine", "scope", "link", "unlink"])
def test_steering_rechecks_after_preflight(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    admin = seed_user(hub, username="admin", role=Role.ADMIN)
    client = hub.client
    client.headers.update({"Authorization": f"Bearer {seed_session(hub, admin)}"})
    role = seed_role(hub, [Permission.FLEET_VIEW, Permission.ROUTINE_EDIT, Permission.CADENCE_EDIT])
    editor = seed_member_with(hub, "editor", {None: role})
    _routine(hub, "arch")
    routine = "/api/routines/" + client.get("/api/routines").json()[0]["routine_id"]
    scopes = f"/api/projects/{_project(hub)}/scopes"
    assert client.post(scopes, json={"slug": "other"}).is_success
    link = routine + "/scopes/other"
    if operation == "unlink":
        assert client.put(link).is_success
    chores = [{"key": "one", "routine": "arch", "promote": False}]
    cadence = "/api/cadences/" + _create(hub, chores=chores)["cadence_id"]
    if operation == "enable":
        assert client.post(cadence + "/retire", json={}).is_success
    target = cadence if operation in ("edit", "enable") else scopes + "/blizzard" if operation == "scope" else routine
    original = Held.cadence
    locked: list[bool] = []

    def race(self: Held, work: Cadence, *, transaction: LockedTransaction | None = None) -> None:
        if transaction is not None:
            locked.append(transaction.locked)
        original(self, work, transaction=transaction)
        if transaction is None and self.by.user_id != admin.user_id:
            if target == cadence:
                changed = client.patch(cadence, json={"run_as": {"kind": "person"}})
                assert changed.is_success, changed.text
            else:
                _create(hub, slug="daily", run_as={"kind": "person"}, chores=chores)

    before = client.get(target).json()["revision"]
    monkeypatch.setattr(Held, "cadence", race)
    if operation == "enable":
        response = client.post(cadence + "/enable", headers=editor, json={})
    elif operation == "link":
        response = client.put(link, headers=editor)
    elif operation == "unlink":
        response = client.delete(link, headers=editor)
    else:
        field = "description" if operation == "scope" else "name"
        response = client.patch(target, headers=editor, json={field: "changed"})
    assert response.status_code == 403, response.text
    assert response.json()["type"] == "urn:blizzard:problem:outranked-by-work"
    assert locked and all(locked)
    assert client.get(target).json()["revision"] == before + int(target == cadence)
