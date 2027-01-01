"""Which sentinels a runner registers that it serves, as the hub holds them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support.scaffolding import added_runner, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld
from winter_fleet.foundation.sentinels import SentinelServes
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.runners.registration import SentinelEntry


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    return SentinelWorld(tmp_path)


def _held(world: SentinelWorld) -> tuple[SentinelEntry, ...]:
    return added_runner(world.hub, "rn-1").sentinels


def _view(serves: str, project: str | None = None, **changes: Any) -> dict[str, Any]:
    return {
        "serves": serves,
        "project": project,
        "counts": False,
        "project_unknown": False,
        "project_repeated": False,
    } | changes


def test_each_entry_is_held_with_the_project_it_names_and_answered(world: SentinelWorld) -> None:
    winter = seed_project(world.hub.engine, "winter")
    runner = SentinelRunner(world.hub, "rn-1")
    answer = runner.register(
        {"serves": "tenant"},
        {"serves": "project", "project": "winter", "counts": True},
        {"serves": "project", "project": "later"},
        {"serves": "all-projects"},
    )
    assert answer.json()["sentinels"] == [
        _view("tenant"),
        _view("project", "winter", counts=True),
        _view("project", "later", project_unknown=True),
        _view("all-projects"),
    ]
    assert _held(world) == (
        SentinelEntry(SentinelServes.TENANT),
        SentinelEntry(SentinelServes.PROJECT, "winter", winter, counts=True),
        SentinelEntry(SentinelServes.PROJECT, "later"),
        SentinelEntry(SentinelServes.ALL_PROJECTS),
    )
    later = seed_project(world.hub.engine, "later")
    runner.register({"serves": "project", "project": "later"})
    assert _held(world) == (SentinelEntry(SentinelServes.PROJECT, "later", later),)


def test_entries_naming_one_project_by_slug_and_id_serve_no_sentinel_until_one_is_removed(world: SentinelWorld) -> None:
    winter = seed_project(world.hub.engine, "winter")
    world.identity()
    world.define()
    wake = world.wake_by_hand()
    tenant, slug = {"serves": "tenant"}, {"serves": "project", "project": "winter", "counts": True}
    by_id = {"serves": "project", "project": winter}
    runner = SentinelRunner(world.hub, "rn-1")
    for entries in ((tenant, slug, by_id), (tenant, by_id, slug)):
        answer = runner.register(*entries)
        assert answer.status_code == 201
        assert {e["project"]: e["project_repeated"] for e in answer.json()["sentinels"]} == {
            None: False,
            "winter": True,
            winter: True,
        }
        assert added_runner(world.hub, "rn-1").sentinel_entry(winter) is None
        assert runner.reasons() == [("gardener", "not-served")]
    runner.register(tenant, slug)
    assert runner.taken()["wake"]["wake_id"] == wake


def test_a_registration_that_leaves_them_out_serves_none(world: SentinelWorld) -> None:
    runner = world.runner()
    answer = runner.register(sentinels=None)
    assert (answer.status_code, answer.json()["sentinels"], _held(world)) == (201, None, ())


def test_an_entry_kind_this_hub_does_not_know_is_kept_and_serves_nothing(world: SentinelWorld) -> None:
    world.runner("rn-1", {"serves": "everything"})
    assert _held(world) == (SentinelEntry(Unrecognized("everything")),)
    assert added_runner(world.hub, "rn-1").sentinel_entry(None) is None


def test_with_the_flag_off_they_are_neither_held_nor_answered(tmp_path: Path) -> None:
    world = SentinelWorld(tmp_path, on=False)
    answer = SentinelRunner(world.hub, "rn-1").register({"serves": "tenant"})
    assert (answer.status_code, answer.json()["sentinels"], _held(world)) == (201, None, ())
