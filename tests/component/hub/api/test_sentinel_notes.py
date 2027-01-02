"""What a sentinel carries between its events: kept when one finishes, dropped when one is cut short, corrected by a
person, and read by whoever reads all it may have been drawn from."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support.reach_seeds import seed_member_with, seed_role
from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, bearer, definition
from winter_fleet.auth_core import Permission
from winter_fleet.hub.store import schema

_LIMIT = 16 * 1024


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    world = SentinelWorld(tmp_path)
    world.identity()
    world.define()
    return world


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


def _runner(world: SentinelWorld, runner_id: str = "rn-1") -> SentinelRunner:
    return world.runner(runner_id, {"serves": "tenant"}, {"serves": "all-projects"})


def _open(world: SentinelWorld, runner: SentinelRunner, **wake: Any) -> dict[str, Any]:
    """A conversation with its first wake started."""
    world.wake_by_hand(**wake)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return conversation


def _save(world: SentinelWorld, conversation: dict[str, Any], text: str) -> None:
    answer = world.put_notes(text, as_=bearer(conversation), at="~/notes")
    assert answer.status_code == 200, answer.text


def _kept(world: SentinelWorld, runner: SentinelRunner, text: str) -> None:
    """Leave ``text`` as the notes, by an event that finishes."""
    conversation = _open(world, runner)
    _save(world, conversation, text)
    assert runner.close(conversation).status_code == 200
    assert runner.end(conversation).status_code == 204


def _reader(world: SentinelWorld, project_id: str, *verbs: Permission) -> dict[str, str]:
    """Someone with a role of ``verbs`` in one project alone."""
    role = seed_role(world.hub, verbs)
    return seed_member_with(world.hub, f"reader-{project_id[-6:]}", {project_id: role})


def test_a_conversation_cut_short_is_followed_by_one_with_the_notes_of_the_event_before(world: SentinelWorld) -> None:
    runner = _runner(world)
    conversation = _open(world, runner)
    assert conversation["notes"] == {"text": "", "revision": 0}
    wake_id = conversation["wake"]["wake_id"]
    for event in range(1, 6):
        _save(world, conversation, f"after {event}")
        world.wake_by_hand()
        wake_id = runner.close(conversation, wake_id).json()["next"]["wake_id"]
        assert runner.start(conversation, wake_id).status_code == 200
    _save(world, conversation, "after 6")
    assert runner.end(conversation, "runner-stopped").status_code == 204

    followed = _open(world, _runner(world, "rn-2"))

    assert followed["notes"] == {"text": "after 5", "revision": 5}
    assert world.get("/gardener/notes").json() == followed["notes"]


@pytest.mark.parametrize("outcome", ["time-limit", "usage-limit"])
def test_an_event_closed_as_cut_short_keeps_nothing_of_it(world: SentinelWorld, outcome: str) -> None:
    runner = _runner(world)
    _kept(world, runner, "before")
    conversation = _open(world, runner)
    _save(world, conversation, "half done")
    assert runner.close(conversation, outcome=outcome).status_code == 200
    assert world.get("/gardener/notes").json() == {"text": "before", "revision": 1}


def test_the_sentinel_reads_back_what_it_saved_and_nobody_else_does_until_it_finishes(world: SentinelWorld) -> None:
    runner = _runner(world)
    _kept(world, runner, "before")
    conversation = _open(world, runner)
    itself = bearer(conversation)
    assert world.get("/~/notes", as_=itself).json() == {"text": "before", "revision": 1}
    _save(world, conversation, "first")
    _save(world, conversation, "second")
    for name in ("~", "gardener", conversation["sentinel"]["id"]):
        assert world.get(f"/{name}/notes", as_=itself).json() == {"text": "second", "revision": 1}
    assert world.get("/gardener/notes").json()["text"] == "before"
    assert runner.close(conversation).status_code == 200
    assert world.get("/gardener/notes").json() == {"text": "second", "revision": 2}


def test_notes_over_the_limit_are_refused_with_their_size(world: SentinelWorld) -> None:
    conversation = _open(world, _runner(world))
    itself = bearer(conversation)
    _save(world, conversation, "é" * (_LIMIT // 2))
    for answer in (
        world.put_notes("é" * (_LIMIT // 2) + "x", as_=itself, at="~/notes"),
        world.put_notes("x" * (_LIMIT + 1)),
    ):
        assert _problem(answer) == (422, "sentinel-text-too-long")
        assert (answer.json()["size"], answer.json()["limit"]) == (_LIMIT + 1, _LIMIT)
        assert str(_LIMIT + 1) in answer.json()["detail"]
    assert world.get("/~/notes", as_=itself).json()["text"] == "é" * (_LIMIT // 2)


def test_text_no_store_takes_is_kept_without_it(world: SentinelWorld) -> None:
    answer = world.hub.client.put(
        "/api/sentinels/gardener/notes",
        headers={**world.admin, "Content-Type": "application/json"},
        content='{"text": "a\\u0000b\\ud800", "revision": 0}',
    )
    assert answer.json() == {"text": "ab\ufffd", "revision": 1}


def test_a_correction_made_meanwhile_answers_a_conflict_and_closes_nothing(world: SentinelWorld) -> None:
    runner = _runner(world)
    _kept(world, runner, "before")
    conversation = _open(world, runner)
    world.wake_by_hand()
    _save(world, conversation, "mine")
    assert world.put_notes("theirs", revision=1).json() == {"text": "theirs", "revision": 2}
    before = [world.rows(table) for table in (schema.sentinel_notes, schema.sentinel_wakes, schema.sentinel_reports)]

    for _ in range(2):
        refused = runner.close(conversation).json()
        assert refused == {
            "next": None,
            "stop": None,
            "notes_conflict": {"text": "theirs", "revision": 2, "saved_text": "mine"},
        }
    after = [world.rows(table) for table in (schema.sentinel_notes, schema.sentinel_wakes, schema.sentinel_reports)]
    assert after == before

    _save(world, conversation, "both")
    closed = runner.close(conversation, notes_revision=2)
    assert closed.json()["next"] is not None
    assert world.get("/gardener/notes").json() == {"text": "both", "revision": 3}
    assert runner.close(conversation, notes_revision=2).json() == closed.json(), "sent again, it gets its answer"
    assert world.get("/gardener/notes").json()["revision"] == 3


def test_a_close_naming_no_revision_keeps_the_persons_text(world: SentinelWorld) -> None:
    runner = _runner(world)
    conversation = _open(world, runner)
    _save(world, conversation, "mine")
    assert world.put_notes("theirs").status_code == 200
    assert runner.close(conversation).json()["notes_conflict"]["revision"] == 1
    assert runner.close(conversation, notes_revision=None).json()["stop"] == "queue-empty"
    assert world.get("/gardener/notes").json() == {"text": "theirs", "revision": 1}


def test_a_close_naming_a_revision_not_reached_yet_is_a_conflict(world: SentinelWorld) -> None:
    runner = _runner(world)
    conversation = _open(world, runner)
    _save(world, conversation, "mine")
    assert world.put_notes("theirs").status_code == 200
    conflict = runner.close(conversation, notes_revision=99).json()["notes_conflict"]
    assert conflict == {"text": "theirs", "revision": 1, "saved_text": "mine"}
    assert world.get("/gardener/notes").json() == {"text": "theirs", "revision": 1}


def test_a_correction_is_no_conflict_for_an_event_that_saved_nothing(world: SentinelWorld) -> None:
    runner = _runner(world)
    conversation = _open(world, runner)
    assert world.put_notes("theirs").status_code == 200
    assert runner.close(conversation).json()["stop"] == "queue-empty"
    assert world.get("/gardener/notes").json()["text"] == "theirs"


def test_a_correction_over_notes_that_moved_is_answered_with_them(world: SentinelWorld) -> None:
    _kept(world, _runner(world), "before")
    stale = world.put_notes("theirs", revision=0)
    assert _problem(stale) == (409, "notes-revision-conflict")
    assert stale.json()["notes"] == {"text": "before", "revision": 1}
    blind = seed_role(world.hub, [each for each in Permission if each is not Permission.TRANSCRIPT_READ])
    world.identity("plain", role_id=seed_role(world.hub, (Permission.FLEET_VIEW,)))
    world.define("other", acts_as="plain")
    assert world.put_notes("x", at="other/notes").status_code == 200
    editor = seed_member_with(world.hub, "editor", {None: blind})
    withheld = world.put_notes("y", as_=editor, at="other/notes")
    assert _problem(withheld) == (409, "notes-revision-conflict") and withheld.json()["notes"] is None


def test_a_correction_records_its_act_and_one_that_changes_nothing_none(world: SentinelWorld) -> None:
    def acts() -> list[str]:
        return [row["kind"] for row in world.rows(schema.acts) if row["kind"] == "sentinel.notes"]

    assert world.put_notes("theirs").status_code == 200
    assert world.put_notes("theirs", revision=1).json()["revision"] == 1
    assert len(acts()) == 1
    conversation = _open(world, _runner(world))
    _save(world, conversation, "mine")
    _save(world, conversation, "mine")
    assert len(acts()) == 2


def test_only_who_holds_all_its_identity_does_corrects_a_sentinels_notes(world: SentinelWorld) -> None:
    viewer = seed_member_with(world.hub, "viewer", {None: seed_role(world.hub, (Permission.FLEET_VIEW,))})
    assert world.put_notes("x", as_=viewer).status_code == 403
    editing = (Permission.SENTINEL_EDIT, Permission.FLEET_VIEW)
    editor = seed_member_with(world.hub, "editor", {None: seed_role(world.hub, editing)})
    assert world.put_notes("x", as_=editor).status_code == 403
    assert world.rows(schema.sentinel_notes) == []


def test_narrowing_the_identity_opens_no_older_notes(world: SentinelWorld) -> None:
    winter = seed_project(world.hub.engine, "winter")
    runner = _runner(world)
    _kept(world, runner, "about everything")
    reader = _reader(world, winter, Permission.TRANSCRIPT_READ, Permission.FLEET_VIEW)
    assert _problem(world.get("/gardener/notes", as_=reader)) == (404, "sentinel-not-found")

    world.identity("narrow", project=winter)
    version = world.get("/gardener/definition").headers["ETag"]
    assert world.save("gardener", definition(acts_as="narrow"), version).status_code == 200

    assert _problem(world.get("/gardener/notes", as_=reader)) == (404, "notes-not-found")
    conversation = _open(world, runner, project=winter)
    assert conversation["notes"]["text"] == "about everything"
    unread = world.get(f"/conversations/{conversation['conversation_id']}", as_=reader)
    assert _problem(unread) == (404, "sentinel-conversation-not-found"), "it was given the older notes"
    _save(world, conversation, "drawn from them")
    assert runner.close(conversation).status_code == 200
    assert runner.end(conversation).status_code == 204
    assert _problem(world.get("/gardener/notes", as_=reader)) == (404, "notes-not-found")

    assert world.put_notes("only winter", revision=2).status_code == 200
    assert world.get("/gardener/notes", as_=reader).json() == {"text": "only winter", "revision": 3}


def test_a_correction_drawn_from_more_widens_the_conversation_running_there(world: SentinelWorld) -> None:
    winter = seed_project(world.hub.engine, "winter")
    world.identity("narrow", project=winter)
    world.define("small", acts_as="narrow")
    runner = _runner(world)
    world.wake_by_hand("small", project=winter)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    reader = _reader(world, winter, Permission.TRANSCRIPT_READ)
    path = f"/conversations/{conversation['conversation_id']}"
    assert world.get(path, as_=reader).status_code == 200

    world.identity("wide")
    version = world.get("/small/definition").headers["ETag"]
    assert world.save("small", definition("small", acts_as="wide"), version).status_code == 200
    assert world.put_notes("from anywhere", at="small/notes").status_code == 200

    assert _problem(world.get(path, as_=reader)) == (404, "sentinel-conversation-not-found")


def test_after_a_change_of_scope_the_old_seats_notes_stay_and_are_not_merged(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    runner = _runner(world)
    _kept(world, runner, "one for all")
    version = world.get("/gardener/definition").headers["ETag"]
    assert world.save("gardener", definition(lifetime_scope="project"), version).status_code == 200

    conversation = _open(world, runner, project=home)
    assert conversation["notes"] == {"text": "", "revision": 0}
    _save(world, conversation, "for this project")
    assert runner.close(conversation).status_code == 200

    assert world.get("/gardener/notes").json() == {"text": "one for all", "revision": 1}
    assert world.get(f"/gardener/notes?project={home}").json() == {"text": "for this project", "revision": 1}
    assert _problem(world.put_notes("x", revision=1)) == (422, "notes-seat-refused")


def test_notes_are_asked_for_at_a_seat_the_sentinel_has(world: SentinelWorld) -> None:
    home = default_project(world.hub.engine)
    world.define("each", lifetime_scope="project")
    assert world.get(f"/each/notes?project={home}").json() == {"text": "", "revision": 0}
    assert _problem(world.get("/each/notes")) == (422, "notes-seat-refused")
    assert _problem(world.get(f"/gardener/notes?project={home}")) == (422, "notes-seat-refused")
    assert _problem(world.get("/gardener/notes?project=nowhere")) == (422, "unknown-project")
    assert _problem(world.get("/nobody/notes")) == (404, "sentinel-not-found")


def test_notes_are_not_there_while_the_flag_is_off(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, on=False)
    assert _problem(world.get("/gardener/notes")) == (404, "flag-off")
    assert _problem(world.put_notes("x")) == (404, "flag-off")
