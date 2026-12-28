"""Who changed the tenant's configuration (component tier).

Every kind of configured record writes one act in the change's own transaction, naming the record as it was called
then and never a secret's value; a request that leaves a record as it stood writes none. A configuration file writes
one act for each record it changes, and none for the rest, nor when it fails or only rehearses."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.support.act_story import ActStory, Recorded
from tests.support.scaffolding import default_tenant, graph_yaml
from winter_fleet.hub.domain.config.authoring import ConfigAuthoring
from winter_fleet.hub.domain.projects.authoring import ProjectAuthoring
from winter_fleet.hub.store.internal.act_store import ActStore

_VALUE = "ghp_never_in_an_act"
_CONFIG, _PROJECT, _LINK, _GRAPH = "config:edit", "project:edit", "link:edit", "graph:edit"

_FORGE = {"slug": "gh", "kind": "github", "api_base": "https://api.github.com"}
_CREDENTIAL = {"slug": "bot", "forge": "gh", "binding": "github.token", "secret": "bot-token"}
_SOURCE = {"slug": "issues", "provider": "github", "locator": "acme/demo", "forge": "gh", "credential": "bot"}
_REPOSITORY = {
    "slug": "app",
    "forge": "gh",
    "owner": "acme",
    "repo": "app",
    "base_branch": "main",
    "credential": "bot",
}


@pytest.fixture
def story(tmp_path: Path) -> ActStory:
    return ActStory(tmp_path, repositories=(), link=False)


def _seed(story: ActStory) -> None:
    """One record of each kind the others lean on."""
    story.did("POST", "/api/secrets", {"name": "bot-token", "value": _VALUE})
    story.did("POST", "/api/forges", _FORGE)
    story.did("POST", "/api/credentials", _CREDENTIAL)
    story.did("POST", "/api/work-sources", _SOURCE)
    story.did("POST", "/api/repositories", _REPOSITORY)


def test_a_secret_a_forge_and_a_credential_each_write_their_acts_and_no_value(story: ActStory) -> None:
    secret = "/api/secrets/bot-token"
    assert story.did("POST", "/api/secrets", {"name": "bot-token", "value": "ghp_first"}) == [
        Recorded("secret.create", _CONFIG, "bot-token")
    ]
    assert story.did("PUT", f"{secret}/value", {"value": _VALUE}) == [Recorded("secret.replace", _CONFIG, "bot-token")]
    assert story.did("POST", "/api/forges", _FORGE) == [Recorded("forge.create", _CONFIG, "gh")]
    assert story.did("POST", "/api/credentials", _CREDENTIAL) == [Recorded("credential.create", _CONFIG, "bot")]

    renamed = {"slug": "robot"}
    assert story.did("PATCH", "/api/credentials/bot", renamed) == [Recorded("credential.edit", _CONFIG, "robot")]
    assert story.did("PATCH", "/api/credentials/robot", renamed) == []
    assert story.did("POST", "/api/credentials/robot/retire", {}) == [Recorded("credential.retire", _CONFIG, "robot")]
    assert story.did("POST", "/api/credentials/robot/retire", {}) == []
    assert story.did("POST", "/api/credentials/robot/enable", {}) == [Recorded("credential.enable", _CONFIG, "robot")]
    assert story.did("POST", "/api/credentials/robot/retire", {}) == [Recorded("credential.retire", _CONFIG, "robot")]
    assert story.did("PATCH", "/api/forges/gh", {"name": "GitHub"}) == [Recorded("forge.edit", _CONFIG, "gh")]
    assert story.did("POST", "/api/forges/gh/retire", {}) == [Recorded("forge.retire", _CONFIG, "gh")]
    assert story.did("POST", "/api/forges/gh/enable", {}) == [Recorded("forge.enable", _CONFIG, "gh")]
    assert story.did("POST", f"{secret}/retire", {}) == [Recorded("secret.retire", _CONFIG, "bot-token")]
    assert story.did("POST", f"{secret}/enable", {}) == [Recorded("secret.enable", _CONFIG, "bot-token")]

    created = next(row for row in story.acts() if row.subject_kind == "credential")
    assert created.subject_name == "bot"  # its name as it was then, though it has another now
    everything = repr([tuple(row) for row in story.acts()])
    assert _VALUE not in everything and "ghp_first" not in everything


def test_a_work_source_a_repository_and_checks_each_write_their_acts(story: ActStory) -> None:
    _seed(story)
    source, repository = "/api/work-sources/issues", "/api/repositories/app"

    assert story.did("PATCH", source, {"slug": "bugs"}) == [Recorded("work_source.edit", _CONFIG, "bugs")]
    assert story.did("POST", "/api/work-sources/bugs/retire", {}) == [Recorded("work_source.retire", _CONFIG, "bugs")]
    assert story.did("POST", "/api/work-sources/bugs/enable", {}) == [Recorded("work_source.enable", _CONFIG, "bugs")]
    assert story.did("PATCH", repository, {"base_branch": "trunk"}) == [Recorded("repository.edit", _CONFIG, "app")]
    assert story.did("PATCH", repository, {"base_branch": "trunk"}) == []

    check = {"slug": "lint", "command": "make lint"}
    assert story.did("POST", f"{repository}/checks", check, if_match=0) == [
        Recorded("repository_checks.edit", _CONFIG, "app")
    ]
    assert story.did("PUT", f"{repository}/checks/lint", check, if_match=1) == []
    assert story.did("DELETE", f"{repository}/checks/lint", if_match=1) == [
        Recorded("repository_checks.edit", _CONFIG, "app")
    ]
    assert story.did("POST", f"{repository}/retire", {}) == [Recorded("repository.retire", _CONFIG, "app")]
    assert story.did("POST", f"{repository}/enable", {}) == [Recorded("repository.enable", _CONFIG, "app")]


def test_a_project_its_links_checks_and_landing_order_each_write_their_acts_in_the_project(story: ActStory) -> None:
    _seed(story)
    before = len(story.acts())

    assert story.did("POST", "/api/projects", {"slug": "web"}) == [Recorded("project.create", _PROJECT, "web")]
    project_id = story.answer["project_id"]
    assert story.did("PATCH", "/api/projects/web", {"slug": "site"}) == [Recorded("project.edit", _PROJECT, "site")]
    base = "/api/projects/site"
    assert story.did("PUT", f"{base}/source-links/issues", {}) == [
        Recorded("project_source_link.create", _LINK, "issues")
    ]
    assert story.did("PUT", f"{base}/source-links/issues", {}) == []
    assert story.did("POST", f"{base}/source-links/issues/retire", {}) == [
        Recorded("project_source_link.retire", _LINK, "issues")
    ]
    link = f"{base}/repository-links/app"
    assert story.did("PUT", link, {}) == [Recorded("project_repository_link.create", _LINK, "app")]
    assert story.did("PATCH", link, {"base_branch": "next"}) == [Recorded("project_repository_link.edit", _LINK, "app")]
    check = {"slug": "lint", "command": "make lint"}
    assert story.did("POST", f"{link}/checks", check, if_match=0) == [Recorded("link_checks.edit", _LINK, "app")]
    assert story.did("POST", f"{base}/checks", check, if_match=0) == [
        Recorded("workspace_checks.edit", _PROJECT, "site")
    ]
    assert story.did("PUT", f"{base}/landing-order", {"repositories": ["app"]}) == [
        Recorded("landing_order.edit", _LINK, "site")
    ]
    assert story.did("PUT", f"{base}/landing-order", {"repositories": ["app"]}) == []
    assert story.did("POST", f"{base}/landing-order/position", {"repository": "app", "unranked": True}) == [
        Recorded("landing_order.edit", _LINK, "site")
    ]

    assert {row.project_id for row in story.acts()[before:]} == {project_id}


def test_an_urgency_the_order_and_the_settings_each_write_their_acts(story: ActStory) -> None:
    assert story.did("POST", "/api/urgencies", {"slug": "soon"}) == [Recorded("urgency.create", _CONFIG, "soon")]
    tenant = default_tenant(story.hub.engine)
    order = [each["slug"] for each in story.hub.client.get("/api/urgencies").json()["urgencies"]]
    assert story.did("PUT", "/api/urgencies/order", {"urgencies": order}) == []
    [placed] = story.did("PUT", "/api/urgencies/order", {"urgencies": order[::-1]})
    assert placed == Recorded("urgency_order.edit", _CONFIG, tenant)
    [moved] = story.did("POST", "/api/urgencies/order/position", {"urgency": order[-1], "after": order[0]})
    assert moved == Recorded("urgency_order.edit", _CONFIG, tenant)
    assert story.did("PATCH", "/api/urgencies/soon", {"name": "Later"}) == [Recorded("urgency.edit", _CONFIG, "soon")]

    [settled] = story.did("PATCH", "/api/settings", {"default_urgency": "soon"})
    assert settled == Recorded("tenant_settings.edit", _CONFIG, tenant)
    assert story.did("PATCH", "/api/settings", {"default_urgency": "soon"}) == []
    story.did("PATCH", "/api/settings", {"default_urgency": order[0] if order[0] != "soon" else order[1]})
    assert story.did("POST", "/api/urgencies/soon/retire", {}) == [Recorded("urgency.retire", _CONFIG, "soon")]
    assert story.did("POST", "/api/urgencies/soon/enable", {}) == [Recorded("urgency.enable", _CONFIG, "soon")]


def test_a_graph_writes_an_act_for_its_mint_its_policy_and_its_retirement(story: ActStory) -> None:
    minted = story.did("POST", "/api/graphs", {"definition_yaml": graph_yaml()})
    name, graph = story.answer["name"], f"/api/graphs/{story.answer['graph_id']}"
    assert minted == [Recorded("graph.mint", _GRAPH, name)]

    assert story.did("PATCH", graph, {"follow_latest": True}) == [Recorded("graph.edit", _GRAPH, name)]
    assert story.did("PATCH", graph, {"follow_latest": True}) == []
    assert story.did("POST", f"{graph}/retire", {}) == [Recorded("graph.retire", _GRAPH, name)]
    assert story.did("POST", f"{graph}/retire", {}) == []
    assert story.did("POST", f"{graph}/enable", {}) == [Recorded("graph.enable", _GRAPH, name)]


# -- a configuration file --------------------------------------------------------------------------------------


def _document(**sections: Any) -> dict[str, Any]:
    return {"version": 3, **sections}


def test_a_file_writes_one_act_for_each_record_it_changes_and_none_for_the_rest(story: ActStory) -> None:
    _seed(story)
    story.did("POST", "/api/repositories/app/retire", {})
    web = {"slug": "web", "name": "Web", "sources": ["issues"], "repositories": ["app"], "landing_order": ["app"]}
    document = _document(
        forges=[_FORGE],
        repositories=[{**_REPOSITORY, "base_branch": "trunk"}],  # retired: enabled and edited, one act
        work_sources=[{**_SOURCE, "annotate": True}],
        projects=[web],
        scopes=[{"slug": "docs", "project": "web"}],
    )

    assert story.did("POST", "/api/config/apply?dry_run=true", document) == []
    acts = story.did("POST", "/api/config/apply", document)

    assert sorted((act.kind, act.name) for act in acts) == [
        ("landing_order.edit", "web"),
        ("project.create", "web"),
        ("project_repository_link.create", "app"),
        ("project_source_link.create", "issues"),
        ("repository.enable", "app"),
        ("scope.create", "docs"),
        ("work_source.edit", "issues"),
    ]
    assert {act.kind: act.verb for act in acts} == {
        "landing_order.edit": _LINK,
        "project.create": _PROJECT,
        "project_repository_link.create": _LINK,
        "project_source_link.create": _LINK,
        "repository.enable": _CONFIG,
        "scope.create": "routine:edit",
        "work_source.edit": _CONFIG,
    }
    assert story.did("POST", "/api/config/apply", document) == []


def test_a_file_that_fails_writes_no_act_and_no_change(story: ActStory, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(story)
    before = story.acts()
    refused = _document(forges=[{**_FORGE, "name": "Renamed"}], repositories=[{**_REPOSITORY, "forge": "nope"}])
    assert story.send("POST", "/api/config/apply", refused).status_code == 422
    assert story.acts() == before

    record, written = ActStore.record, iter(range(2))

    def fail_the_second(self: ActStore, act: Any, *, transaction: Any) -> None:
        record(self, act, transaction=transaction)
        if next(written) == 1:
            raise RuntimeError("the unit fails")

    monkeypatch.setattr(ActStore, "record", fail_the_second)
    changed = _document(forges=[{**_FORGE, "name": "Renamed"}], repositories=[{**_REPOSITORY, "base_branch": "trunk"}])
    with pytest.raises(RuntimeError, match="the unit fails"):
        story.send("POST", "/api/config/apply", changed)

    assert story.acts() == before
    assert story.hub.client.get("/api/forges/gh").json()["name"] != "Renamed"
    assert story.hub.client.get("/api/repositories/app").json()["base_branch"] == "main"


def test_landing_order_names_the_project_in_the_write_unit(story: ActStory, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(story)
    story.did("POST", "/api/projects", {"slug": "web"})
    story.did("PUT", "/api/projects/web/repository-links/app", {})
    order = ProjectAuthoring.order_repositories

    def stale(service: ProjectAuthoring, project: Any, repositories: Any, ctx: Any) -> Any:
        return order(service, replace(project, slug="old"), repositories, ctx)

    monkeypatch.setattr(ProjectAuthoring, "order_repositories", stale)
    assert story.did("PUT", "/api/projects/web/landing-order", {"repositories": ["app"]}) == [
        Recorded("landing_order.edit", _LINK, "web")
    ]


@pytest.mark.parametrize(
    ("target", "link", "slug", "renamed", "kind", "operation"),
    [
        ("work-sources", "source-links", "issues", "bugs", "project_source_link", "link_source"),
        ("repositories", "repository-links", "app", "core", "project_repository_link", "link_repository"),
    ],
)
def test_link_act_uses_the_slug_committed_after_route_lookup(
    story: ActStory,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    link: str,
    slug: str,
    renamed: str,
    kind: str,
    operation: str,
) -> None:
    _seed(story)
    story.did("POST", "/api/projects", {"slug": "web"})
    write = getattr(ProjectAuthoring, operation)

    def rename_then_link(*args: Any, **kwargs: Any) -> Any:
        rename = story.send("PATCH", f"/api/{target}/{slug}", {"slug": renamed})
        assert rename.is_success, rename.text
        return write(*args, **kwargs)

    monkeypatch.setattr(ProjectAuthoring, operation, rename_then_link)
    acts = story.did("PUT", f"/api/projects/web/{link}/{slug}", {})
    assert [act for act in acts if act.kind == f"{kind}.create"] == [Recorded(f"{kind}.create", _LINK, renamed)]


def test_apply_names_link_targets_and_order_after_concurrent_renames(
    story: ActStory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(story)
    story.did("POST", "/api/projects", {"slug": "web"})
    apply = ConfigAuthoring.apply

    def rename_then_apply(service: ConfigAuthoring, *args: Any, **kwargs: Any) -> Any:
        for path, slug in (("work-sources/issues", "bugs"), ("repositories/app", "core"), ("projects/web", "site")):
            response = story.send("PATCH", f"/api/{path}", {"slug": slug})
            assert response.is_success, response.text
        return apply(service, *args, **kwargs)

    monkeypatch.setattr(ConfigAuthoring, "apply", rename_then_apply)
    project = {"slug": "web", "sources": ["issues"], "repositories": ["app"], "landing_order": ["app"]}
    acts = story.did("POST", "/api/config/apply", _document(projects=[project]))
    assert sorted((act.kind, act.name) for act in acts if act.verb == _LINK) == [
        ("landing_order.edit", "site"),
        ("project_repository_link.create", "core"),
        ("project_source_link.create", "bugs"),
    ]
