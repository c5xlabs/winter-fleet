"""What a sentinel spends: each run of its model counted once, over all its seats, and a limit that pauses it between
events."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.scaffolding import default_project, seed_project
from tests.support.sentinel_world import SentinelRunner, SentinelWorld, definition
from winter_fleet.hub.store import schema


@pytest.fixture
def world(tmp_path: Path) -> SentinelWorld:
    made = SentinelWorld(tmp_path)
    made.identity()
    return made


def _started(world: SentinelWorld, runner: SentinelRunner, wakes: int = 1, **wake: Any) -> dict[str, Any]:
    """A conversation with its first of ``wakes`` started."""
    for _ in range(wakes):
        world.wake_by_hand(**wake)
    conversation = runner.taken()
    assert runner.start(conversation).status_code == 200
    return conversation


def _closed(runner: SentinelRunner, conversation: dict[str, Any], wake_id: str | None = None) -> dict[str, Any]:
    answer = runner.close(conversation, wake_id)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _view(world: SentinelWorld) -> dict[str, Any]:
    return world.get("/gardener").json()


def _problem(answer: Any) -> tuple[int, str]:
    return answer.status_code, answer.json()["type"].rsplit(":", 1)[-1]


def test_a_sentinel_at_its_limit_closes_its_wake_pauses_with_the_amount_and_goes_on_queuing(
    world: SentinelWorld,
) -> None:
    assert world.define(spend_limit_usd_per_day=10)["spend_limit_usd"] == 10
    runner = world.runner()
    conversation = _started(world, runner, wakes=3)
    assert runner.spend(conversation, 9.5, "i-1").status_code == 204
    second = _closed(runner, conversation)["next"]["wake_id"]
    assert runner.start(conversation, second).status_code == 200
    assert runner.spend(conversation, 0.5, "i-2", wake_id=second).status_code == 204

    answer = _closed(runner, conversation, second)
    assert (answer["stop"], answer["next"]) == ("paused", None)
    assert _closed(runner, conversation, second) == answer, "a close sent again is answered the same"
    assert runner.end(conversation, "paused").status_code == 204

    shown = _view(world)
    assert shown["standing"] == {
        "paused": True,
        "cause": "spend-limit",
        "by": None,
        "at": world.hub.clock.now().isoformat(),
        "spent_usd": 10.0,
    }
    assert (shown["spent_last_day_usd"], shown["spend_limit_usd"]) == (10.0, 10.0)
    assert len(world.rows(schema.sentinel_standing_facts)) == 1
    world.wake_by_hand()
    assert len(world.queue("gardener")) == 2
    assert runner.reasons() == [("gardener", "paused")]


def test_resuming_starts_the_count_again(world: SentinelWorld) -> None:
    world.define(spend_limit_usd_per_day=10)
    runner = world.runner()
    conversation = _started(world, runner, wakes=3)
    runner.spend(conversation, 12.0)
    assert _closed(runner, conversation)["stop"] == "paused"
    runner.end(conversation, "paused")

    world.hub.clock.advance(timedelta(minutes=1))
    assert world.post("/gardener/resume").json()["standing"]["paused"] is False
    world.hub.clock.advance(timedelta(seconds=1))
    again = runner.taken()
    runner.start(again)
    runner.spend(again, 9.0)
    last = _closed(runner, again)["next"]["wake_id"]
    assert _view(world)["spent_last_day_usd"] == 21.0, "the day's spending is told whole"

    # A pause by a person and its end leave the count where it was.
    world.post("/gardener/pause")
    world.hub.clock.advance(timedelta(minutes=1))
    world.post("/gardener/resume")
    runner.start(again, last)
    runner.spend(again, 1.0, "i-2", wake_id=last)
    assert _closed(runner, again, last)["stop"] == "paused"
    assert _view(world)["standing"]["spent_usd"] == 10.0


def test_two_runners_and_two_projects_count_together_and_each_seat_stops_after_its_event(world: SentinelWorld) -> None:
    world.define(lifetime_scope="project", spend_limit_usd_per_day=10)
    alpha, beta = default_project(world.hub.engine), seed_project(world.hub.engine, "beta")
    first, second = (world.runner(each, {"serves": "all-projects"}) for each in ("rn-1", "rn-2"))
    here = _started(world, first, wakes=2, project=alpha)
    there = _started(world, second, wakes=2, project=beta)
    first.spend(here, 6.0)
    second.spend(there, 6.0)
    assert _closed(first, here)["stop"] == "paused"
    shown = _view(world)
    assert (shown["spent_last_day_usd"], shown["standing"]["spent_usd"]) == (12.0, 12.0)
    assert second.renew(there).status_code == 200, "the other seat finishes its event"
    assert _closed(second, there)["stop"] == "paused"
    assert _view(world)["standing"] == shown["standing"]


def test_an_invocation_sent_twice_or_after_the_end_counts_once_for_a_day(world: SentinelWorld) -> None:
    world.define()
    runner, other = world.runner(), world.runner("rn-2")
    conversation = _started(world, runner)
    assert runner.spend(conversation, 1.0).status_code == 204
    assert runner.spend(conversation, 5.0).status_code == 204
    assert _view(world)["spent_last_day_usd"] == 1.0, "it keeps what it first was"
    assert _problem(other.spend(conversation, 1.0, "i-9")) == (404, "conversation-not-found")

    world.hub.clock.advance(timedelta(seconds=121))
    world.sweep()
    assert _problem(runner.renew(conversation)) == (409, "lease-lost")
    world.hub.clock.advance(timedelta(hours=23, minutes=59))
    world.admin = world.signed_in(world.ada)
    assert runner.spend(conversation, 2.0, "i-2").status_code == 204, "an event cut short still counts"
    assert _view(world)["spent_last_day_usd"] == 2.0, "from when the conversation ended"
    world.hub.clock.advance(timedelta(minutes=1))
    assert _problem(runner.spend(conversation, 2.0, "i-3")) == (409, "invocation-too-late")


def test_a_cost_never_billed_counts_as_estimated_and_an_unknown_one_as_nothing(world: SentinelWorld) -> None:
    world.define(spend_limit_usd_per_day=0.3)
    runner = world.runner()
    conversation = _started(world, runner, wakes=2)
    runner.spend(conversation, None, "i-1", estimated_cost_usd=0.1)
    runner.spend(conversation, 0.1, "i-2", estimated_cost_usd=0.1)
    runner.spend(conversation, None, "i-3")
    assert _view(world)["spent_last_day_usd"] == 0.3
    assert _closed(runner, conversation)["stop"] == "paused", "three dimes reach thirty cents"


def test_what_was_spent_more_than_a_day_ago_no_longer_counts(world: SentinelWorld) -> None:
    world.define(spend_limit_usd_per_day=10)
    runner = world.runner()
    conversation = _started(world, runner)
    runner.spend(conversation, 9.0)
    assert _closed(runner, conversation)["stop"] == "queue-empty"
    runner.end(conversation)
    world.hub.clock.advance(timedelta(hours=24))
    world.admin = world.signed_in(world.ada)
    again = _started(world, runner)
    runner.spend(again, 9.0)
    assert _closed(runner, again)["stop"] == "queue-empty"
    assert _view(world)["spent_last_day_usd"] == 9.0


def test_a_sentinel_without_a_limit_is_never_paused_and_a_new_limit_holds_at_the_next_close(
    world: SentinelWorld,
) -> None:
    made = world.define()
    assert made["spend_limit_usd"] is None
    runner = world.runner()
    conversation = _started(world, runner, wakes=3)
    runner.spend(conversation, 10_000.0)
    second = _closed(runner, conversation)["next"]["wake_id"]
    runner.start(conversation, second)
    version = world.get("/gardener/definition").headers["ETag"]
    assert world.save("gardener", definition(spend_limit_usd_per_day=5), version).status_code == 200
    assert _closed(runner, conversation, second)["stop"] == "paused"


def test_figures_no_store_could_add_up_are_refused(world: SentinelWorld) -> None:
    world.define()
    runner = world.runner()
    conversation = _started(world, runner)
    run: dict[str, Any] = {
        "invocation_id": "i-1",
        "wake_id": conversation["wake"]["wake_id"],
        "model": "m",
        "output_tokens": 1,
    }
    for wrong in ({"input_tokens": 1, "cost_usd": -1}, {"input_tokens": -1}, {"input_tokens": 2**40}, {}):
        assert runner.on(conversation, "invocations", **(run | wrong)).status_code == 422, wrong
    assert world.rows(schema.sentinel_invocations) == []
