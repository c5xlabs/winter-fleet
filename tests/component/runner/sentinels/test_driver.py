"""One event carried from launch to close by hand, over a real session, a scripted hub and a clock the test moves."""

from __future__ import annotations

import json
from concurrent.futures import Executor
from datetime import timedelta
from pathlib import Path

import pytest

from tests.support.runner_fakes import record_usage
from tests.support.sentinel_driving import (
    MODEL,
    NOW,
    TOOLS,
    DrivingWorld,
    provider_error,
    reply,
    result,
    wait_until,
)
from tests.support.sentinel_hub import CREDENTIAL, offered, taken
from winter_fleet.foundation.sentinels import ConversationStop
from winter_fleet.runner.harness.usage import UsageSample
from winter_fleet.runner.hub.sentinel_lease import CloseReply, SentinelSession

_FINISHED = [
    ("started", "cv_1", "wk_1"),
    ("closed", "cv_1", "wk_1", "finished"),
    ("ended", "cv_1", "rotated", ""),
]


@pytest.fixture
def world(tmp_path: Path, spawn_executor: Executor) -> DrivingWorld:
    return DrivingWorld(tmp_path, spawn_executor)


def _ended(world: DrivingWorld) -> tuple[str, ...]:
    """The one end the hub was sent: its cause and detail."""
    (end,) = world.calls("ended")
    return end[2:]


def _spend(world: DrivingWorld) -> float:
    return world.stores.usage.usage_since(NOW - timedelta(hours=1)).spend_usd


def test_one_event_goes_from_launch_to_close(world: DrivingWorld) -> None:
    driver = world.driver(taken())
    world.finish(driver)
    assert world.hub.answered == _FINISHED
    (run,) = world.runs()
    assert run.prompt == (
        "Watch the board.\n\n"
        "Wake: Chunk ch_9 escalated\n"
        "Kind: chunk.escalated\n"
        "Project: alpha\n"
        "Subject: chunk ch_9 (Fix it)\n"
        "Queued at: 2027-01-01T00:00:00Z\n"
        "Waiting behind it: 2"
    )
    assert run.cwd == str(world.data / "sentinels" / "cv_1")
    assert not world.leftovers() and not world.alive(run.pid)
    assert world.stores.conversations.open_conversations() == []
    assert not driver.step(), "an ended conversation does nothing more"


def test_the_session_sees_neither_the_credential_nor_a_bypassed_permission(world: DrivingWorld) -> None:
    world.finish(world.driver(taken()))
    (run,) = world.runs()
    assert CREDENTIAL not in json.dumps([run.argv, run.prompt, run.env])
    assert not any("dangerously" in argument for argument in run.argv)
    assert run.argv[run.argv.index("--permission-mode") + 1] == "dontAsk"


def test_the_close_names_why_the_conversation_stops(world: DrivingWorld) -> None:
    world.hub.close_replies = [CloseReply(stop=ConversationStop.PAUSED)]
    world.finish(world.driver(taken()))
    assert _ended(world) == ("paused", "")


def test_the_sessions_settings_are_the_definitions(world: DrivingWorld) -> None:
    session = SentinelSession(
        session_model=("tier:nowhere", "claude-sonnet-5"), session_effort="high", session_compaction_window="200k"
    )
    world.finish(world.driver(taken(session=session)))
    argv = world.runs()[0].argv
    chosen = {flag: argv[argv.index(flag) + 1] for flag in ("--model", "--effort", "--autocompact")}
    assert chosen == {"--model": "claude-sonnet-5", "--effort": "high", "--autocompact": "200k"}


def test_a_session_no_harness_here_can_run_is_a_failed_start(world: DrivingWorld) -> None:
    world.finish(world.driver(taken(session=SentinelSession(session_harnesses=("opencode",)))))
    cause, detail = _ended(world)
    assert cause == "start-failed" and "opencode" in detail
    assert world.runs() == [] and not world.calls("started", "closed")


def test_a_conversation_without_a_credential_is_never_launched(world: DrivingWorld) -> None:
    world.finish(world.driver(taken(access=None)))
    assert _ended(world) == ("start-failed", "the hub gave the conversation no credential")
    assert world.runs() == []


def test_an_event_past_its_limit_is_killed_with_everything_it_started(world: DrivingWorld) -> None:
    world.plan(held=True, descendant=True, transcript=[reply(), reply(message_id="msg_2")])
    driver = world.driver(taken(limit=timedelta(minutes=1)))
    run = world.start(driver)
    descendant = world.stub / "descendant"
    wait_until(lambda: descendant.exists() and descendant.read_text() != "")
    for _ in range(59):
        world.stepped.advance(1)
        driver.step()
    assert world.alive(run.pid)
    world.stepped.advance(1)
    world.finish(driver)
    assert not world.alive(run.pid) and not world.alive(int(descendant.read_text()))
    assert world.calls("closed") == [("closed", "cv_1", "wk_1", "time-limit")]
    assert _ended(world) == ("time-limit", "")
    assert world.stores.usage.usage_since(NOW).output_tokens == 200, "a killed run is charged from its transcript"
    assert not world.leftovers()


def test_the_lease_is_renewed_every_twenty_seconds(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    world.start(driver)
    for _ in range(100):
        world.stepped.advance(1)
        driver.step()
    assert len(world.calls("renew")) == 5
    world.release()
    world.finish(driver)


def test_a_silent_hub_stops_the_session_a_hundred_seconds_after_the_last_renewal(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    run = world.start(driver)
    world.stepped.advance(20)
    driver.step()
    world.hub.silent = True
    for _ in range(99):
        world.stepped.advance(1)
        assert driver.step()
    assert world.alive(run.pid)
    world.stepped.advance(1)
    assert not driver.step()
    assert not world.alive(run.pid) and not world.leftovers()
    assert not world.calls("closed", "ended") and {"closed", "ended"}.isdisjoint(world.hub.unanswered)
    assert world.stores.conversations.open_conversations() == []


def test_a_lost_seat_stops_the_session_at_once(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    run = world.start(driver)
    world.hub.lost = True
    world.stepped.advance(20)
    assert not driver.step()
    assert not world.alive(run.pid) and world.hub.unanswered == ["renew"]


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("authentication_failed", "OAuth token has expired · Please run /login"),
        ("model_not_found", "There's an issue with the selected model (claude-nowhere)"),
    ],
)
def test_a_provider_that_refuses_the_turn_is_a_failed_start(world: DrivingWorld, kind: str, text: str) -> None:
    refusal = provider_error(kind, text)
    world.plan(says=[refusal], transcript=[refusal], result=result(0, error=True), exit=1)
    world.finish(world.driver(taken()))
    assert _ended(world) == ("start-failed", text)
    assert not world.calls("started", "closed"), "the wake was never started, so the hub still has it queued"


def test_a_model_that_never_replies_is_a_failed_start_after_five_minutes(world: DrivingWorld) -> None:
    world.plan(says=[], held=True, transcript=[])
    driver = world.driver(taken())
    world.step_until(driver, lambda: bool(world.runs()))
    for _ in range(299):
        world.stepped.advance(1)
        driver.step()
    assert not world.calls("ended") and world.alive(world.runs()[0].pid)
    world.stepped.advance(1)
    world.finish(driver)
    assert _ended(world) == ("start-failed", "the model made no reply in 5 minutes")
    assert not world.alive(world.runs()[0].pid)


@pytest.mark.parametrize("replied", [True, False])
def test_a_usage_limit_closes_the_event_and_marks_the_runner(world: DrivingWorld, replied: bool) -> None:
    limit = provider_error("rate_limit", "You've hit your session limit · resets 3pm (UTC)")
    said = [reply(), limit] if replied else [limit]
    world.plan(says=said, transcript=said, result=result(0, error=True), exit=1)
    world.finish(world.driver(taken()))
    assert _ended(world)[0] == "usage-limit"
    closes = [("closed", "cv_1", "wk_1", "usage-limit")] if replied else []
    assert world.calls("closed") == closes
    mark = world.stores.usage_limits.latest_usage_limit_mark()
    assert mark is not None and "session limit" in mark.detail


@pytest.mark.parametrize("tools", [[*TOOLS, "Bash"], TOOLS[:2], [*TOOLS, "WebSearch"]], ids=["more", "fewer", "twice"])
def test_other_tools_end_the_conversation_with_no_command_answered(world: DrivingWorld, tools: list[str]) -> None:
    world.plan(tools=tools, asks=True, held=True)
    world.finish(world.driver(taken()))
    assert _ended(world)[0] == "start-failed"
    assert not world.calls("started", "closed")
    grant = world.stub / "grant"
    assert not grant.exists() or grant.read_bytes() == b""


def test_a_command_waits_for_the_hub_to_know_the_wake_started(world: DrivingWorld) -> None:
    world.plan(asks=True, held=True)
    world.hub.silent = True
    driver = world.driver(taken())
    world.step_until(driver, lambda: "started" in world.hub.unanswered)
    grant = world.stub / "grant"
    assert not grant.exists()
    world.hub.silent = False
    world.stepped.advance(5)
    world.start(driver)
    wait_until(lambda: grant.exists() and grant.read_bytes() != b"")
    assert CREDENTIAL in grant.read_text()
    world.release()
    world.finish(driver)


def test_two_events_run_in_two_conversations_one_after_the_other(world: DrivingWorld) -> None:
    world.hub.close_replies = [CloseReply(next=offered("wk_2"))]
    world.finish(world.driver(taken("cv_1", wake_id="wk_1")))
    (first,) = world.runs()
    assert not world.alive(first.pid) and not world.leftovers()
    assert _ended(world) == ("rotated", "")
    world.finish(world.driver(taken("cv_2", wake_id="wk_2")))
    _, second = world.runs()
    assert first.argv[first.argv.index("--session-id") + 1] not in second.argv
    assert [call[:3] for call in world.calls("started", "ended")] == [
        ("started", "cv_1", "wk_1"),
        ("ended", "cv_1", "rotated"),
        ("started", "cv_2", "wk_2"),
        ("ended", "cv_2", "rotated"),
    ]


def test_an_unanswered_close_is_sent_again_and_the_end_follows_once(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    world.start(driver)
    world.hub.silent = True
    world.release()
    world.step_until(driver, lambda: "closed" in world.hub.unanswered)
    world.hub.silent = False
    world.stepped.advance(5)
    world.finish(driver)
    assert world.hub.answered == _FINISHED


def test_a_stopped_runner_kills_the_turn_and_says_so(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    run = world.start(driver)
    driver.request_stop()
    world.finish(driver)
    assert not world.alive(run.pid) and not world.leftovers()
    assert not world.calls("closed") and _ended(world) == ("runner-stopped", "")


def test_a_stop_the_hub_never_heard_is_left_for_the_next_tick(world: DrivingWorld) -> None:
    world.plan(held=True)
    driver = world.driver(taken())
    world.start(driver)
    world.hub.silent = True
    driver.request_stop()
    world.finish(driver)
    (held,) = world.stores.conversations.open_conversations()
    assert held.end_cause == "runner-stopped"


def test_a_conversation_raises_the_runners_spend_and_no_chunks(world: DrivingWorld) -> None:
    usage = world.stores.usage
    sample = UsageSample(
        kind="spawn",
        model=MODEL,
        input_tokens=1,
        output_tokens=1,
        cache_read_tokens=0,
        cache_create_tokens=0,
        cost_usd=1.0,
    )
    record_usage(
        usage,
        lease_id="lease_1",
        chunk_id="ch_1",
        node_id="nd_1",
        epoch=1,
        generation=1,
        sample=sample,
        recorded_at=NOW,
    )
    figures = (usage.lease_usage_facts("lease_1"), usage.invocations_for_chunk("ch_1", limit=10, offset=0))
    queued = len(world.stores.outbound.pending_outbound())
    world.finish(world.driver(taken()))
    assert _spend(world) == pytest.approx(1.25)
    assert (
        usage.lease_usage_facts("lease_1"),
        usage.invocations_for_chunk("ch_1", limit=10, offset=0),
    ) == figures
    assert len(world.stores.outbound.pending_outbound()) == queued, "nothing is queued for the hub's chunk usage"
