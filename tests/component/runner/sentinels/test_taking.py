"""The tick takes sentinels behind the gate Fill asks, for the agents Fill counts, and only with a way to run them."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Executor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from structlog.testing import capture_logs

from tests.support.child_launch import CHILDREN
from tests.support.runner_fakes import (
    FIXTURE_PROJECT_ID,
    FIXTURE_RUNNER_ID,
    TEST_WORKSPACE_ID,
    FakeHarness,
    FakeHub,
    FakeProbe,
    FakeProvider,
    claimed_outcome,
    fleet_flags,
    make_context,
    make_envelope,
    serving,
)
from tests.support.runner_mint import new_mint
from tests.support.sentinel_driving import NOW, DrivingWorld, wait_until
from tests.support.sentinel_hub import offered, taken
from winter_fleet import __version__
from winter_fleet.foundation.clock import SystemMonotonicClock
from winter_fleet.foundation.sentinels import SentinelServes
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.harness.binding_selection import BindingSelection
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability, TickCapabilities
from winter_fleet.runner.harness.claude_code.declaration import CLAUDE_CODE_DECLARATION
from winter_fleet.runner.harness.claude_code.section import CLAUDE_CODE_HARNESS_ID
from winter_fleet.runner.harness.opencode.declaration import OPENCODE_DECLARATION
from winter_fleet.runner.harness.usage import UsageLimit, UsageSample
from winter_fleet.runner.hub.client import ClaimRequest, QueueEntry, RouteClaimOutcome
from winter_fleet.runner.hub.sentinel_lease import CloseReply
from winter_fleet.runner.hub.sentinels import SentinelDeclaration
from winter_fleet.runner.leases.model import NewLease
from winter_fleet.runner.loop.context import LoopConfig, LoopContext
from winter_fleet.runner.loop.steps import Fill, Sentinels
from winter_fleet.runner.sentinels.drivers import SentinelDrivers
from winter_fleet.runner.sentinels.hub_client import HubClientCheck
from winter_fleet.runner.sentinels.taking import SentinelOutfit, SentinelSeats, counts
from winter_fleet.runner.throttle.acted_by import ActedBy
from winter_fleet.runner.throttle.marking import LimitedInvocation
from winter_fleet.runner.throttle.settings import BudgetSettings, HoldOrRelease, ScheduleSettings, ThrottleSettings
from winter_fleet.runner.usage.repository import InvocationCost

_DECLARATIONS = BindingSelection({CLAUDE_CODE_HARNESS_ID: CLAUDE_CODE_DECLARATION, "opencode": OPENCODE_DECLARATION})
_TENANT = SentinelDeclaration(SentinelServes.TENANT)
_EVERYWHERE = SentinelDeclaration(SentinelServes.ALL_PROJECTS)
_HANDLE = WorkerHandle(session_id="sess-a", pid=100, process_start_time="start-100", pgid=100)
_CLAUDE = HarnessCapability(harness_id=CLAUDE_CODE_HARNESS_ID, version="2.1.400", default=True)


class _Reported:
    """A tick's capabilities as a test names them, with no binary probed."""

    def __init__(self, *harnesses: HarnessCapability) -> None:
        self._harnesses = harnesses

    def get(self) -> tuple[HarnessCapability, ...]:
        return self._harnesses


class _Hub(FakeHub):
    """Wins every claim."""

    def claim_route(self, claim: ClaimRequest) -> RouteClaimOutcome:
        envelope = make_envelope(claim.chunk_id, "build", node_id="nd_build", choices=[("pass", "done")])
        self.claim_outcome = claimed_outcome(claim.chunk_id, envelope)
        return super().claim_route(claim)


class _Runner:
    """A runner with one counted seat to fill and the real drivers, over a real store and stub sessions."""

    def __init__(self, root: Path, executor: Executor) -> None:
        self.hub = _Hub()
        self.world = DrivingWorld(root / "host", executor, monotonic=SystemMonotonicClock(), hub=self.hub)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.installs(__version__)
        self.drivers = SentinelDrivers(SystemMonotonicClock(), step_seconds=0.02)
        ports = self.world.ports
        self.client = HubClientCheck(self.world.data, CHILDREN, {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": "/"})
        self.seats = SentinelSeats(
            drivers=self.drivers,
            client=self.client,
            hub=self.hub,
            conversations=ports.conversations,
            usage=self.world.stores.usage,
            launcher=ports.launcher,
            process=ports.process,
            clock=ports.clock,
            monotonic=ports.monotonic,
            runner_data=ports.runner_data,
        )

    def installs(self, version: str | None) -> None:
        """A hub client of ``version`` the launcher finds; ``None`` installs none."""
        client = self.bin / "winter-hub"
        client.write_text(f"#!/bin/sh\necho winter-hub {version}\n")
        client.chmod(0o700)
        launcher = self.bin / "winter"
        launcher.write_text(f"#!/bin/sh\n{f'echo {client}' if version else 'exit 1'}\n")
        launcher.chmod(0o700)

    def context(
        self,
        *entries: SentinelDeclaration,
        on: bool = True,
        agents: int = 1,
        harnesses: tuple[HarnessCapability, ...] = (_CLAUDE,),
        **config: Any,
    ) -> LoopContext:
        ports = self.world.ports
        made = make_context(
            self.world.store,
            hub=self.hub,
            provider=FakeProvider({f"e{n}": f"/root/e{n}" for n in range(4)}),
            harness=FakeHarness(handle=_HANDLE, verdict="pass"),
            probe=FakeProbe(),
            clock=self.world.clock,
            config=LoopConfig(
                runner_name="r1",
                runner_id=FIXTURE_RUNNER_ID,
                bindings=serving(),
                agents=agents,
                sentinels=entries,
                **config,
            ),
        )
        return replace(
            made,
            flags=fleet_flags(sentinels=on),
            sentinel_seats=self.seats,
            sentinel_outfit=SentinelOutfit(replace(ports.bindings, declarations=_DECLARATIONS), ports.marks),
            capabilities=cast(TickCapabilities, _Reported(*harnesses)),
        )

    def holds(self, *chunk_ids: str) -> None:
        for n, chunk_id in enumerate(chunk_ids):
            self.world.store.record_mint(
                new_mint(
                    NewLease(
                        lease_id=f"lease_{chunk_id}",
                        chunk_id=chunk_id,
                        graph_id="gr_1",
                        node_id="nd_build",
                        node_name="build",
                        epoch=1,
                        retries_max=2,
                        created_at=NOW,
                    )
                )
            )
            self.world.store.record_binding(
                chunk_id=chunk_id,
                environment_id=f"e{n}",
                workdir=f"/root/e{n}",
                bound_at=NOW,
                workspace_id=TEST_WORKSPACE_ID,
                project_id=FIXTURE_PROJECT_ID,
            )

    def queues(self, *chunk_ids: str) -> None:
        self.hub.queue = [
            QueueEntry(chunk_id=each, graph_id="gr_1", position=n, project_id=FIXTURE_PROJECT_ID)
            for n, each in enumerate(chunk_ids)
        ]

    def drained(self) -> None:
        self.world.release()
        wait_until(lambda: self.drivers.running() == ())


@pytest.fixture
def runner(tmp_path: Path, spawn_executor: Executor) -> Iterator[_Runner]:
    made = _Runner(tmp_path, spawn_executor)
    yield made
    made.world.release()
    made.drivers.drain(made.drivers.stop_by(10))


def test_each_waiting_sentinel_is_taken_in_one_tick_until_none_is_offered(runner: _Runner) -> None:
    runner.hub.offers = [taken("cv_1"), taken("cv_2", project=None)]
    Sentinels(runner.context(_TENANT, _EVERYWHERE)).run()
    assert [each for each, _ in runner.hub.takes] == [(CLAUDE_CODE_HARNESS_ID,)] * 3
    wait_until(lambda: len(runner.world.calls("ended")) == 2)
    assert {call[1] for call in runner.world.calls("closed")} == {"cv_1", "cv_2"}


@pytest.mark.parametrize("held", ["paused", "subscription", "schedule", "budget"])
def test_a_runner_held_back_takes_none(runner: _Runner, held: str) -> None:
    runner.hub.offers = [taken()]
    sunday = ThrottleSettings(schedule=ScheduleSettings(days=(6,)))
    spent = ThrottleSettings(budget=BudgetSettings(usd=5.0, window_hours=24))
    ctx = runner.context(_EVERYWHERE, throttle={"schedule": sunday, "budget": spent}.get(held))
    if held == "paused":
        ctx.pause.set_local_pause(paused=True, by=ActedBy("operator"))
    elif held == "subscription":
        limit = UsageLimit(detail="You have hit your limit", resets_at=NOW + timedelta(hours=2))
        met = LimitedInvocation("cv_0", 1, 1, "worker")
        runner.world.ports.marks.mark(limit, harness_id=CLAUDE_CODE_HARNESS_ID, invocation=met, at=NOW)
    elif held == "budget":
        sample = UsageSample("sentinel", "m", 1, 1, 0, 0, 7.0)
        runner.world.stores.usage.record_conversation_usage(
            conversation_id="cv_0", generation=1, sample=sample, cost=InvocationCost(7.0, None), recorded_at=NOW
        )
    Sentinels(ctx).run()
    assert runner.hub.takes == [] and runner.drivers.running() == ()


def test_a_runner_over_its_pace_finishes_the_event_and_gives_the_seat_up(runner: _Runner) -> None:
    spent = ThrottleSettings(budget=BudgetSettings(usd=0.2, window_hours=24), on_decline=HoldOrRelease.HOLD)
    runner.hub.offers = [taken()]
    runner.hub.close_replies = [CloseReply(next=offered("wk_2"))]
    runner.world.plan(held=True)
    ctx = runner.context(_EVERYWHERE, throttle=spent)
    Sentinels(ctx).run()
    wait_until(lambda: bool(runner.world.calls("started")))
    runner.world.stores.usage.record_conversation_usage(
        conversation_id="cv_0",
        generation=1,
        sample=UsageSample("sentinel", "m", 1, 1, 0, 0, 7.0),
        cost=InvocationCost(7.0, None),
        recorded_at=NOW,
    )
    Sentinels(ctx).run()
    assert runner.world.calls("closed", "ended") == [], "the event in hand goes on"
    runner.drained()
    assert runner.world.calls("closed", "ended") == [
        ("closed", "cv_1", "wk_1", "finished"),
        ("ended", "cv_1", "held-back", ""),
    ]
    assert len(runner.world.runs()) == 1 and runner.hub.offers == []


def test_no_counted_sentinel_is_asked_for_while_chunks_use_every_agent(runner: _Runner) -> None:
    runner.holds("ch_1", "ch_2")
    Sentinels(runner.context(replace(_EVERYWHERE, counts=True), agents=2)).run()
    assert runner.hub.takes == [((CLAUDE_CODE_HARNESS_ID,), False)]


def test_a_counted_sentinel_leaves_one_agent_fewer_for_chunks(runner: _Runner) -> None:
    ctx = runner.context(replace(_EVERYWHERE, counts=True), agents=2)
    runner.hub.offers = [taken()]
    runner.world.plan(held=True)
    Sentinels(ctx).run()
    assert [free for _, free in runner.hub.takes] == [True, True], "one agent is still free beside it"
    wait_until(lambda: bool(runner.world.calls("started")))
    assert ctx.free_agents() == 1, "a session is counted once, running and on record"
    runner.queues("ch_3", "ch_4")
    Fill(ctx).run()
    assert [claim.chunk_id for claim in runner.hub.claims] == ["ch_3"]
    runner.drained()
    assert ctx.free_agents() == 1, "the chunk keeps its own"


def test_an_uncounted_sentinel_runs_beside_every_chunk(runner: _Runner) -> None:
    ctx = runner.context(_EVERYWHERE, agents=2)
    runner.holds("ch_1", "ch_2")
    runner.hub.offers = [taken()]
    runner.world.plan(held=True)
    Sentinels(ctx).run()
    wait_until(lambda: bool(runner.world.calls("started")))
    assert ctx.free_agents() == 0 and runner.drivers.counted() == ()
    runner.drained()


def test_an_agent_is_used_from_the_instant_the_driver_starts(runner: _Runner) -> None:
    class Waiting:
        conversation_id = "cv_early"
        counts = True

        def __init__(self) -> None:
            self.stopped = False

        def step(self) -> bool:
            return not self.stopped

        def request_stop(self) -> None:
            self.stopped = True

        def abandon(self) -> None: ...

    early = Waiting()
    assert runner.drivers.start(early)
    assert runner.context(_EVERYWHERE).free_agents() == 0, "no row is written yet"
    early.request_stop()


@pytest.mark.parametrize(("entries", "on"), [((), True), ((_EVERYWHERE,), False)])
def test_a_runner_with_no_entry_or_the_flag_off_never_asks(
    runner: _Runner, entries: tuple[SentinelDeclaration, ...], on: bool
) -> None:
    runner.installs(None)
    runner.hub.offers = [taken()]
    Sentinels(runner.context(*entries, on=on)).run()
    assert runner.hub.answered == [] and runner.client.refusal is None


def test_only_harnesses_held_to_the_tools_are_listed(runner: _Runner) -> None:
    other = HarnessCapability(harness_id="opencode", version="1.0.0")
    down = replace(_CLAUDE, available=False)
    unread = replace(_CLAUDE, version=None)
    for harnesses in ((other,), (down,), (unread,)):
        Sentinels(runner.context(_EVERYWHERE, harnesses=harnesses)).run()
    assert runner.hub.takes == []
    Sentinels(runner.context(_EVERYWHERE, harnesses=(other, _CLAUDE))).run()
    assert runner.hub.takes == [((CLAUDE_CODE_HARNESS_ID,), True)]


@pytest.mark.parametrize(("version", "reason"), [(None, "is not installed"), ("0.0.1", "is older than the runner")])
def test_a_host_with_no_client_to_trust_takes_none_and_says_why_once(
    runner: _Runner, version: str | None, reason: str
) -> None:
    runner.installs(version)
    runner.hub.offers = [taken()]
    ctx = runner.context(_EVERYWHERE)
    with capture_logs() as logs:
        Sentinels(ctx).run()
        Sentinels(ctx).run()
    assert runner.hub.takes == []
    assert runner.client.refusal is not None and reason in runner.client.refusal
    assert [log["reason"] for log in logs] == [runner.client.refusal]
    runner.installs(__version__)
    Sentinels(ctx).run()
    assert runner.hub.takes != [] and runner.client.refusal is None


def test_a_hub_that_does_not_answer_costs_this_ticks_takes_alone(runner: _Runner) -> None:
    runner.hub.failing = {"take"}
    Sentinels(runner.context(_EVERYWHERE)).run()
    runner.hub.failing = set()
    runner.hub.offers = [taken()]
    Sentinels(runner.context(_EVERYWHERE)).run()
    wait_until(lambda: bool(runner.world.calls("ended")))


def test_a_runner_that_is_stopping_takes_none(runner: _Runner) -> None:
    runner.hub.offers = [taken()]
    runner.drivers.refuse_more()
    Sentinels(runner.context(_EVERYWHERE)).run()
    assert runner.hub.takes == []


def test_a_seat_taken_as_the_runner_stops_is_given_back(runner: _Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    runner.hub.offers = [taken()]
    monkeypatch.setattr(runner.drivers, "accepting", lambda: True)
    runner.drivers.refuse_more()
    Sentinels(runner.context(_EVERYWHERE)).run()
    assert runner.world.calls("ended") == [("ended", "cv_1", "runner-stopped", "")]


@pytest.mark.parametrize(
    ("entries", "project", "expected"),
    [
        ((replace(_TENANT, counts=True), _EVERYWHERE), None, True),
        ((replace(_TENANT, counts=True), _EVERYWHERE), "alpha", False),
        ((SentinelDeclaration(SentinelServes.PROJECT, "alpha"), replace(_EVERYWHERE, counts=True)), "alpha", False),
        ((SentinelDeclaration(SentinelServes.PROJECT, "pj_alpha", counts=True), _EVERYWHERE), "alpha", True),
        ((SentinelDeclaration(SentinelServes.PROJECT, "beta"), replace(_EVERYWHERE, counts=True)), "alpha", True),
    ],
)
def test_a_conversation_counts_as_the_entry_it_came_through_says(
    entries: tuple[SentinelDeclaration, ...], project: str | None, expected: bool
) -> None:
    assert counts(entries, taken(project=project)) is expected
