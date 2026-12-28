"""Who changed the garden (component tier).

Every finding, proposal, routine, scope and cadence a request changes writes one act naming it as it was called then,
and a request that changes nothing writes none. A routine's run and a proposal accepted into a chunk each write one act
that names the chunk, so the chunk's own acts begin with whoever ran or accepted it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support.act_story import ActStory, Recorded
from tests.support.scaffolding import graph_yaml, hub_store_connections
from winter_fleet.hub.domain.garden.proposals.closure import GardenProposalClosureService
from winter_fleet.hub.store.internal.finding_store import FindingStore

_ROUTINE, _CADENCE, _TRIAGE, _RUN = "routine:edit", "cadence:edit", "garden:triage", "chunk:control"


@pytest.fixture
def story(tmp_path: Path) -> ActStory:
    story = ActStory(tmp_path)
    story.did("POST", "/api/graphs", {"definition_yaml": graph_yaml()})
    story.graph = story.answer["name"]
    return story


def _routine(story: ActStory, slug: str = "sweep") -> list[Recorded]:
    """Create the routine ``slug`` over the scope ``docs``; its answer holds its id."""
    body = {"slug": slug, "graph_name": story.graph, "default_scope_slug": "docs"}
    return story.did("POST", f"/api/projects/{story.project}/routines", body)


def _finding(story: ActStory, finding_id: str, summary: str) -> None:
    FindingStore(hub_store_connections(story.hub.engine)).add(
        finding_id,
        project_id=story.project,
        routine_name="sweep",
        scope_slug="docs",
        class_="stale-docstring",
        locus="a.py:1",
        summary=summary,
        introduced=None,
        at=story.hub.clock.now(),
    )


def _proposal(story: ActStory, title: str) -> str:
    body = {"class": "fix-the-source", "title": title, "body": "the case"}
    story.did("POST", f"/api/projects/{story.project}/garden-proposals", body)
    return f"/api/garden-proposals/{story.answer['proposal_id']}"


def _chunk_acts(story: ActStory, chunk_id: str) -> list[tuple[str, dict[str, Any], str]]:
    """The chunk's acts as its own page lists them, oldest first: kind, subject and person's name."""
    entries = story.hub.client.get(f"/api/chunks/{chunk_id}/acts").json()["entries"]
    return [(each["kind"], each["subject"], each["person"]["name"]) for each in reversed(entries)]


def test_a_scope_and_a_routine_each_write_their_acts(story: ActStory) -> None:
    scopes = f"/api/projects/{story.project}/scopes"
    assert story.did("POST", scopes, {"slug": "docs"}) == [Recorded("scope.create", _ROUTINE, "docs")]
    assert story.did("PATCH", f"{scopes}/docs", {"description": "the docs"}) == [
        Recorded("scope.edit", _ROUTINE, "docs")
    ]
    assert story.did("PATCH", f"{scopes}/docs", {"description": "the docs"}) == []
    assert story.did("POST", f"{scopes}/docs/retire", {}) == [Recorded("scope.retire", _ROUTINE, "docs")]
    assert story.did("POST", f"{scopes}/docs/retire", {}) == []
    assert story.did("POST", f"{scopes}/docs/enable", {}) == [Recorded("scope.enable", _ROUTINE, "docs")]

    assert _routine(story) == [Recorded("routine.create", _ROUTINE, "sweep")]
    routine = f"/api/routines/{story.answer['routine_id']}"
    assert story.did("PATCH", routine, {"name": "Broom"}) == [Recorded("routine.edit", _ROUTINE, "sweep")]
    assert story.did("PATCH", routine, {"name": "Broom"}) == []
    story.did("POST", scopes, {"slug": "api"})
    assert story.did("PUT", f"{routine}/scopes/api") == [Recorded("routine.edit", _ROUTINE, "sweep")]
    assert story.did("PUT", f"{routine}/scopes/api") == []
    assert story.did("DELETE", f"{routine}/scopes/api") == [Recorded("routine.edit", _ROUTINE, "sweep")]
    assert story.did("POST", f"{routine}/retire", {}) == [Recorded("routine.retire", _ROUTINE, "sweep")]
    assert story.did("POST", f"{routine}/retire", {}) == []
    assert story.did("POST", f"{routine}/enable", {}) == [Recorded("routine.enable", _ROUTINE, "sweep")]


def test_a_routine_minting_its_scope_writes_an_act_for_each(story: ActStory) -> None:
    acts = _routine(story)
    assert sorted(acts, key=lambda act: act.kind) == [
        Recorded("routine.create", _ROUTINE, "sweep"),
        Recorded("scope.create", _ROUTINE, "docs"),
    ]


def test_a_cadence_writes_its_acts(story: ActStory) -> None:
    path = f"/api/projects/{story.project}/cadences"
    assert story.did("POST", path, {"slug": "evening", "spacing": "10d"}) == [
        Recorded("cadence.create", _CADENCE, "evening")
    ]
    cadence = f"/api/cadences/{story.answer['cadence_id']}"
    assert story.did("PATCH", cadence, {"spacing": "5d"}) == [Recorded("cadence.edit", _CADENCE, "evening")]
    assert story.did("PATCH", cadence, {"spacing": "5d"}) == []
    assert story.did("POST", f"{cadence}/retire", {}) == [Recorded("cadence.retire", _CADENCE, "evening")]
    assert story.did("POST", f"{cadence}/retire", {}) == []
    assert story.did("POST", f"{cadence}/enable", {}) == [Recorded("cadence.enable", _CADENCE, "evening")]


def test_each_exit_of_a_finding_writes_an_act_for_each_finding(story: ActStory) -> None:
    _routine(story)
    exits = {
        "resolve": "finding.resolve",
        "confirm-gone": "finding.confirm_gone",
        "wont-fix": "finding.wont_fix",
        "not-a-finding": "finding.not_a_finding",
    }
    for verb, kind in exits.items():
        ids = [f"fin_{verb}_1", f"fin_{verb}_2"]
        for finding_id in ids:
            _finding(story, finding_id, f"{finding_id} is stale")
        exited = {"finding_ids": ids, "note": "seen to"}
        acts = story.did("POST", f"/api/findings/{verb}", exited)  # all at one instant, so in no order
        assert sorted(acts, key=lambda act: act.name) == [
            Recorded(kind, _TRIAGE, f"{finding_id} is stale") for finding_id in ids
        ]
        before = story.acts()
        assert story.send("POST", f"/api/findings/{verb}", exited).status_code == 409
        assert story.acts() == before

    reopened = {"finding_ids": ["fin_wont-fix_1"], "note": "it is back"}
    assert story.did("POST", "/api/findings/reopen", reopened) == [
        Recorded("finding.reopen", _TRIAGE, "fin_wont-fix_1 is stale")
    ]
    before = story.acts()
    assert story.send("POST", "/api/findings/reopen", reopened).status_code == 409  # live already
    assert story.acts() == before
    _finding(story, "fin_same", "the same defect")
    superseded = {"finding_ids": ["fin_same"], "superseded_by": "fin_wont-fix_1", "note": "same"}
    assert story.did("POST", "/api/findings/supersede", superseded) == [
        Recorded("finding.supersede", _TRIAGE, "the same defect")
    ]
    assert {row.project_id for row in story.acts() if row.subject_kind == "finding"} == {story.project}


def test_a_proposal_writes_its_acts(story: ActStory) -> None:
    _routine(story)
    _finding(story, "fin_1", "stale")
    body = {"class": "fix-the-source", "title": "Write a standard", "body": "the case"}
    assert story.did("POST", f"/api/projects/{story.project}/garden-proposals", body) == [
        Recorded("garden_proposal.create", _TRIAGE, "Write a standard")
    ]
    proposal = f"/api/garden-proposals/{story.answer['proposal_id']}"
    titled = {"title": "Write the standard"}
    assert story.did("PATCH", proposal, titled) == [Recorded("garden_proposal.edit", _TRIAGE, "Write the standard")]
    assert story.did("PATCH", proposal, titled) == []
    cited = {"findings": ["fin_1"]}
    assert [act.kind for act in story.did("POST", f"{proposal}/attach", cited)] == ["garden_proposal.attach"]
    before = story.acts()
    assert story.send("POST", f"{proposal}/attach", cited).status_code == 422
    assert story.acts() == before
    assert [act.kind for act in story.did("POST", f"{proposal}/detach", cited)] == ["garden_proposal.detach"]
    before = story.acts()
    assert story.send("POST", f"{proposal}/detach", cited).status_code == 422
    assert story.acts() == before
    assert story.did("POST", f"{proposal}/pass", {"reason": "not now"}) == [
        Recorded("garden_proposal.pass", _TRIAGE, "Write the standard")
    ]

    before = story.acts()
    assert story.send("POST", f"{proposal}/pass", {"reason": "not now"}).status_code == 409
    assert story.acts() == before
    created = next(row for row in before if row.kind == "garden_proposal.create")
    assert created.subject_name == "Write a standard"  # its title as it was then, though it has another now


def test_a_chunk_a_run_minted_begins_its_acts_with_who_ran_the_routine(story: ActStory) -> None:
    _routine(story)
    routine_id = story.answer["routine_id"]

    assert story.did("POST", f"/api/routines/{routine_id}/run", {}) == [Recorded("routine.run", _RUN, "sweep")]
    chunk_id = story.answer["chunk_id"]
    story.did("POST", f"/api/chunks/{chunk_id}/promote", {})

    ran, promoted = _chunk_acts(story, chunk_id)
    assert ran == ("routine.run", {"kind": "routine", "id": routine_id, "name": "sweep"}, "ada")
    assert promoted[0] == "chunk.promote"


def test_a_chunk_an_accepted_proposal_minted_begins_its_acts_with_who_accepted_it(
    story: ActStory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _routine(story)
    _finding(story, "fin_old", "old")
    _finding(story, "fin_new", "new")
    proposal = _proposal(story, "Old title")
    story.did("POST", f"{proposal}/attach", {"findings": ["fin_old"]})
    accept = GardenProposalClosureService.accept

    def edit_then_accept(service: GardenProposalClosureService, *args: Any, **kwargs: Any) -> Any:
        story.did("PATCH", proposal, {"title": "Write a standard", "body": "New body"})
        story.did("POST", f"{proposal}/attach", {"findings": ["fin_new"]})
        story.did("POST", f"{proposal}/detach", {"findings": ["fin_old"]})
        return accept(service, *args, **kwargs)

    monkeypatch.setattr(GardenProposalClosureService, "accept", edit_then_accept)
    acts = story.did("POST", f"{proposal}/accept", {})
    accepted = Recorded("garden_proposal.accept", _TRIAGE, "Write a standard")
    assert [act for act in acts if act.kind == accepted.kind] == [accepted]
    chunk_id = story.answer["chunk_id"]
    closure = story.answer["closure"]
    item = story.hub.client.get(f"/api/work-sources/{closure['source']}/items/{closure['ref']}").json()
    assert item["title"] == "Write a standard"
    assert item["body"].startswith("New body")
    assert "fin_new" in item["body"] and "fin_old" not in item["body"]
    assert story.answer["title"] == item["title"]
    assert story.answer["body"] == "New body"
    assert story.answer["findings"] == ["fin_new"]

    [(kind, subject, person)] = _chunk_acts(story, chunk_id)
    assert (kind, subject["kind"], subject["name"], person) == (
        "garden_proposal.accept",
        "garden_proposal",
        "Write a standard",
        "ada",
    )


def test_a_proposal_accepted_without_a_chunk_writes_an_act_naming_none(story: ActStory) -> None:
    proposal = _proposal(story, "Write a standard")

    declined = {"mint_work_item": False, "reason": "done by hand"}
    assert [act.kind for act in story.did("POST", f"{proposal}/accept", declined)] == ["garden_proposal.accept"]

    assert story.acts()[-1].chunk_id is None
