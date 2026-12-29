"""The environment a launched worker and a launched check really see, over a composed runner, and that a judge and a
resumed session are launched under the same mark — each as the hub's answer for the flag leaves it."""

from __future__ import annotations

import sys
import time
from concurrent.futures import Executor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest

from tests.support.child_launch import CHILDREN, wait_for_exit
from tests.support.composed_host import build_host_process, host_runners
from tests.support.config_inputs import load_host_config
from tests.support.host_files import TEST_RUNNER_ID, TEST_WORKSPACE_ID, write_minimal_host
from tests.support.host_seed import seed_runners
from tests.support.hub_request_auth import bearer
from tests.support.hub_tokens import seal_runner_token
from tests.support.loop_roots import stepper_of
from tests.support.runner_fakes import (
    FakeCheckRunner,
    FakeHarness,
    FakeHub,
    FakeProbe,
    FakeProvider,
    claimed_outcome,
    make_context,
    make_envelope,
    make_store,
    make_stores,
)
from tests.support.runner_resume_world import running_chunk
from tests.support.step_grants import ready
from winter_fleet.foundation.chunk_status import ChunkStatus
from winter_fleet.foundation.clock import FixedClock, SystemClock
from winter_fleet.foundation.node_steps import ApplyOutcome
from winter_fleet.runner.environments.provider import AcquiredEnvironment
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.harness.internal.process_launcher import ProcessLauncher
from winter_fleet.runner.harness.session_settings import StepAccess
from winter_fleet.runner.hub.client import HubClientError, QueueEntry
from winter_fleet.runner.hub.identity import RunnerIdentity
from winter_fleet.runner.hub.internal.http_hub import HttpHubClient
from winter_fleet.runner.lifecycle.dormant import DormantSession
from winter_fleet.runner.lifecycle.registration import Registration
from winter_fleet.runner.lifecycle.resume_intents import ResumeIntents
from winter_fleet.runner.lifecycle.spawn import Spawner
from winter_fleet.runner.loop.steps import Advance, Fill
from winter_fleet.runner.loop.tick import tick
from winter_fleet.runner.node_steps.chunk_state import ChunkState
from winter_fleet.runner.node_steps.submissions import ApplyReply
from winter_fleet.runner.process.child_env import ChildEnv
from winter_fleet.runner.process.child_processes import Stream
from winter_fleet.runner.process.internal.linux_process_probe import LinuxProcessProbe
from winter_fleet.runner.store.internal.identity_store import RunnerIdentityStore
from winter_fleet.wire.chunk import PERSON_LEFT
from winter_fleet.wire.hub_access import NO_HUB_ACCESS, ROUTE_LOST

_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
_REMOVED = ("WH_TOKEN", "WH_URL", "WH_TENANT", "BZ_HUB_URL", "BZ_HUB_TENANT")
#: Only a name an operator may state reaches a child today; the hub credential is refused in the worker's own layer.
_STATED = _REMOVED[1:]


def _seen(text: str) -> dict[str, str]:
    lines = (line.partition("=") for line in text.splitlines())
    return {name: value for name, _, value in lines if name in ("WR_FLEET", "KEPT", *_REMOVED)}


@pytest.mark.parametrize("marked", [False, True])
def test_a_launched_worker_and_a_launched_check_see_the_step_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marked: bool
) -> None:
    for name in ("WH_URL", "WH_TENANT", "KEPT"):
        monkeypatch.setenv(name, "inherited")
    workdir, binary, url = tmp_path / "work", tmp_path / "worker", f"sqlite:///{tmp_path / 'runner.db'}"
    workdir.mkdir()
    binary.write_text(f"#!/bin/sh\nenv > {workdir}/staged && mv {workdir}/staged {workdir}/captured\n")
    binary.chmod(0o755)
    write_minimal_host(
        tmp_path,
        top=f'db_url = "{url}"',
        workspace=f'root = "{workdir}"',
        runner=f'[runner.claude_code]\nbinary = "{binary}"\n[runner.worker]\n'
        'env_passthrough = ["WH_URL", "WH_TENANT", "KEPT"]\n'
        'env = {BZ_HUB_URL = "overlay", BZ_HUB_TENANT = "overlay"}\n',
    )
    host = load_host_config(tmp_path)
    store = make_store(url, TEST_RUNNER_ID)
    seal_runner_token(tmp_path, url, TEST_RUNNER_ID, "test-token")
    RunnerIdentityStore(store.connections).record_runner_identity(
        RunnerIdentity(TEST_RUNNER_ID, host.runners[0].name, _NOW)
    )
    ready, halted = seed_runners(host, clock=SystemClock())
    assert not halted
    graph = build_host_process(host, ready)
    stepper = stepper_of(host_runners(graph)[0])
    try:
        ctx = stepper._context()  # pyright: ignore[reportPrivateUsage]
        ctx.flags.apply_fleet_answer({"agent-access": marked})
        ctx.stores.environments.record_binding(
            chunk_id="ch_1",
            environment_id="e1",
            workdir=str(workdir),
            workspace_id=TEST_WORKSPACE_ID,
            bound_at=ctx.clock.now(),
        )
        envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")])
        Spawner(ctx).enter_node("ch_1", envelope, [AcquiredEnvironment("e1", str(workdir))], via="test")
        lease = ctx.stores.lease_record.active_lease_for_chunk("ch_1")
        assert lease is not None and lease.pid is not None
        deadline = time.monotonic() + 10
        while not (workdir / "captured").exists():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        wait_for_exit(lease.pid)
        assert ctx.check_runner is not None
        check = ctx.check_runner.run("env", str(workdir), 30)
    finally:
        stepper.close()
        graph.close()

    worker = _seen((workdir / "captured").read_text())
    inherited = {"WH_URL": "inherited", "WH_TENANT": "inherited", "KEPT": "inherited"}
    if marked:
        assert worker == _seen(check.output_tail) == {"WR_FLEET": "1", "KEPT": "inherited"}
    else:
        assert worker == {**inherited, "BZ_HUB_URL": "overlay", "BZ_HUB_TENANT": "overlay"}
        assert _seen(check.output_tail) == inherited


@pytest.mark.parametrize("marked", [False, True])
def test_a_worker_its_resume_and_its_judge_launch_under_the_flag_as_it_stands(tmp_path: Path, marked: bool) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, provider = FakeHub(), FakeProvider({"e1": "/ws/e1"})
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")])
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(
        store,
        hub=hub,
        provider=provider,
        harness=harness,
        probe=FakeProbe(),
        clock=FixedClock(_NOW + timedelta(minutes=1)),
    )
    ctx.flags.apply_fleet_answer({"agent-access": marked})

    Fill(ctx).run()
    lease = store.active_lease_for_chunk("ch_1")
    assert lease is not None
    DormantSession(ctx, lease).resume_on_unmet_produces("continue", store.bindings_for_chunk("ch_1"))
    Advance(ctx).run()

    assert (len(harness.spawns), len(harness.resumed), len(harness.judged)) == (1, 1, 1)
    assert harness.launched_marked == [marked] * 3
    Registration(ctx).run()
    assert hub.registered_access[-1] is marked


@pytest.mark.parametrize("granted", [True, False])
def test_access_is_per_worker_launch_and_never_reaches_judge(tmp_path: Path, granted: bool) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub = FakeHub()
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    hub.grants = [StepAccess(token, "https://hub", "tenant") if granted else None for token in ("first", "second")]
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=FakeProbe())
    ctx.flags.apply_fleet_answer({"agent-access": True})
    Fill(ctx).run()
    lease = store.active_lease_for_chunk("ch_1")
    assert lease is not None
    DormantSession(ctx, lease).resume_on_unmet_produces("continue", store.bindings_for_chunk("ch_1"))
    Advance(ctx).run()
    assert not hub.grants
    assert [env.get("WH_TOKEN") for env in harness.launched_envs] == (
        ["first", "second", None] if granted else [None] * 3
    )
    assert [env.get("WH_URL") for env in harness.launched_envs] == (
        ["https://hub"] * 2 + [None] if granted else [None] * 3
    )


def test_pull_access_refusal_waits_for_another_tick(tmp_path: Path) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, probe = FakeHub(), FakeProbe()
    hub.fleet_flags = {"agent-access": True}
    initial = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")])
    review = make_envelope("ch_1", "review", node_id="nd_review", choices=[("pass", "ok")], acts_on_hub=True)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", initial)
    hub.envelopes["ch_1"] = initial
    hub.chunks["ch_1"] = running_chunk()
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe)
    Fill(ctx).run()
    hub.queue.clear()
    Advance(ctx).run()
    Advance(ctx).run()
    hub.apply_responses = [ApplyReply(outcome=ApplyOutcome.NEXT, next_envelope=review)]
    hub.envelopes["ch_1"] = review
    hub.get_envelope_calls.clear()
    hub.grants = [HubClientError("person-left"), StepAccess("replacement", "https://hub", "tenant")]
    tick(ctx)
    assert len(harness.spawns) == 1 and len(hub.grants) == 1
    assert not hub.get_envelope_calls
    probe.alive.add((100, "t100"))
    tick(ctx)
    assert hub.get_envelope_calls == ["ch_1"]
    assert len(harness.spawns) == 2 and not hub.grants


@pytest.mark.parametrize("acts_on_hub", [False, True])
def test_flag_off_restart_waits_for_an_unverified_group(tmp_path: Path, acts_on_hub: bool) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, probe = FakeHub(), FakeProbe({(100, "t100")})
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=acts_on_hub)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    hub.chunks["ch_1"] = running_chunk()
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(
        store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, clock=FixedClock(_NOW)
    )
    tick(ctx)
    hub.queue.clear()
    ResumeIntents(make_stores(store)).mark_graceful(now=_NOW)
    probe.alive.clear()
    probe.groups_alive.add(100)
    tick(ctx)
    assert not harness.resumed and not probe.killed_groups and store.resume_intent_lease_ids()
    probe.groups_alive.clear()
    tick(ctx)
    assert len(harness.resumed) == 1 and not store.resume_intent_lease_ids()


@pytest.mark.parametrize("filtered", [True, False])
def test_restart_renews_a_real_descendant_then_stops_it_before_retry(
    tmp_path: Path, spawn_executor: Executor, filtered: bool
) -> None:
    linux = LinuxProcessProbe()
    launcher = ProcessLauncher(linux, executor=spawn_executor, children=CHILDREN)
    child = "import time; time.sleep(60)"
    leader = """
import subprocess,sys,pathlib
p = subprocess.Popen([sys.executable, '-c', sys.argv[1]], env={} if sys.argv[2] == 'filtered' else None)
pathlib.Path('pid').write_text(str(p.pid))
"""
    launched = launcher.launch(
        [sys.executable, "-c", leader, child, "filtered" if filtered else "inherited"],
        cwd=str(tmp_path),
        env=ChildEnv((("WINTER_GROUP_WITNESS", "1"),)),
        stdout=Stream.DEVNULL,
        stderr=Stream.DEVNULL,
        defer_disarm=True,
    )

    class Probe(FakeProbe):
        def owned_group_alive(self, pgid: int, process_start_time: str) -> bool | None:
            assert pgid == launched.pgid
            return linux.owned_group_alive(pgid, process_start_time)

        def kill_group(self, pgid: int) -> None:
            assert pgid == launched.pgid
            super().kill_group(pgid)
            linux.kill_group(pgid)

    try:
        launched.confirm_durable()
        wait_for_exit(launched.pid)
        pid = int((tmp_path / "pid").read_text())
        stamp = linux.start_time(pid)
        assert stamp is not None
        store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
        hub, probe, clock = FakeHub(), Probe(), FixedClock(_NOW)
        hub.fleet_flags = {"agent-access": True}
        envelope = make_envelope(
            "ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True, time_limit_seconds=300
        )
        hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
        hub.claim_outcome = claimed_outcome("ch_1", envelope)
        hub.envelopes["ch_1"] = envelope
        hub.chunks["ch_1"] = running_chunk()
        hub.grants = [StepAccess("first", "https://hub", "tenant"), StepAccess("second", "https://hub", "tenant")]
        harness = FakeHarness(
            handle=WorkerHandle("sess-1", launched.pid, launched.process_start_time, launched.pgid), verdict="pass"
        )
        ctx = make_context(
            store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, clock=clock
        )
        ctx.flags.apply_fleet_answer(hub.fleet_flags)
        Fill(ctx).run()
        hub.queue.clear()
        ResumeIntents(make_stores(store)).mark_graceful(now=_NOW)
        clock.advance(timedelta(minutes=5))
        tick(ctx)
        assert hub.renewed == ["ch_1"] and not harness.resumed and not probe.killed_groups
        assert store.resume_intent_lease_ids()
        clock.advance(timedelta(seconds=1))
        assert linux.is_alive(pid, stamp)
        tick(ctx)
        assert probe.killed_groups == [launched.pgid]
        deadline = time.monotonic() + 5
        while linux.is_alive(pid, stamp) and time.monotonic() < deadline:
            assert len(harness.spawns) == 1
            time.sleep(0.01)
        assert not linux.is_alive(pid, stamp)
        if len(harness.spawns) == 1:
            tick(ctx)
        assert len(harness.spawns) == 2 and not harness.resumed and hub.renewed == ["ch_1"]
    finally:
        if linux.owned_group_alive(launched.pgid, launched.process_start_time):
            linux.kill_group(launched.pgid)


@pytest.mark.parametrize(
    "case",
    ["healthy", "filtered", "filtered-deadline", "filtered-stale", "deadline", "stale", "reused", "reused-orphan"],
)
def test_restart_renews_only_a_healthy_owned_group(tmp_path: Path, case: str) -> None:
    limit = 60 if case in {"filtered-deadline", "deadline", "reused", "reused-orphan"} else None
    world, chunk = ready(tmp_path)
    route = world.claim(chunk).json()["route_token"]
    clock = world.hub.clock
    requests: list[str] = []

    def forward(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.path)
        reply = world.hub.client.post(
            request.url.path, content=request.content, headers={"Content-Type": "application/json"}
        )
        return httpx2.Response(reply.status_code, content=reply.content)

    class AccessHub(FakeHub):
        def step_access(self, chunk_id: str, route_token: str) -> StepAccess | None:
            return adapter.step_access(chunk_id, route_token)

        def renew_step_access(self, chunk_id: str, route_token: str) -> bool:
            return adapter.renew_step_access(chunk_id, route_token)

    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, probe = AccessHub(), FakeProbe({(100, "t100")})
    hub.fleet_flags = {"agent-access": True}
    envelope = make_envelope(
        chunk, "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True, time_limit_seconds=limit
    )
    hub.queue = [QueueEntry(chunk_id=chunk, graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome(chunk, envelope, route_token=route)
    hub.envelopes[chunk] = envelope
    hub.chunks[chunk] = running_chunk(chunk)
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(
        store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, clock=clock
    )
    with httpx2.Client(transport=httpx2.MockTransport(forward), base_url="http://hub") as client:
        adapter = HttpHubClient(client)
        tick(ctx)
        hub.queue.clear()
        lease = store.active_lease_for_chunk(chunk)
        assert lease is not None
        original = bearer(harness.launched_envs[0]["WH_TOKEN"])
        status = world.hub.client.get("/api/projects", headers=original).status_code
        assert status == 200
        ResumeIntents(make_stores(store)).mark_graceful(now=clock.now())
        probe.alive.clear()
        probe.groups_alive.add(100)
        if not case.startswith("filtered"):
            probe.group_generations[100] = "replacement" if case.startswith("reused") else "t100"
        path = f"/api/fleet/chunks/{chunk}/hub-access"
        if case == "reused":
            probe.alive.add((100, "replacement"))
        if case == "filtered-deadline":
            clock.advance(timedelta(seconds=60))
            store.record_heartbeat(lease_id=lease.lease_id, beat_at=clock.now())
            tick(ctx)
            assert store.active_lease_for_chunk(chunk) == lease
        for _ in range(4):
            if case.endswith("stale"):
                clock.advance(timedelta(seconds=ctx.config.hung_after_seconds + 1))
            else:
                clock.advance(timedelta(seconds=1) if case == "filtered-deadline" else timedelta(minutes=5))
                store.record_heartbeat(lease_id=lease.lease_id, beat_at=clock.now())
            tick(ctx)
            if case in {"filtered-deadline", "filtered-stale"}:
                assert requests == [path]
                assert lease.lease_id in store.resume_intent_lease_ids()
                # A late heartbeat and a new loop context must not undo the cutoff.
                clock.advance(timedelta(minutes=5))
                store.record_heartbeat(lease_id=lease.lease_id, beat_at=clock.now())
                store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
                ctx = make_context(
                    store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, clock=clock
                )
                tick(ctx)
                assert requests == [path]
                assert not probe.killed_groups and not harness.resumed and len(harness.spawns) == 1
                probe.groups_alive.clear()
                tick(ctx)
                assert requests == [path, path]
                assert not harness.resumed and len(harness.spawns) == 2
                assert lease.lease_id not in store.resume_intent_lease_ids()
                return
            if case in {"reused", "reused-orphan"}:
                assert not probe.killed_groups and not probe.killed
                assert len(harness.resumed) == 1
                assert requests == [path, path]
                return
            if case in {"deadline", "stale"}:
                assert probe.killed_groups == [100]
                assert lease.lease_id not in store.resume_intent_lease_ids()
                assert lease.lease_id not in {active.lease_id for active in store.list_active_leases()}
                assert f"{path}/renewals" not in requests
                return
            status = world.hub.client.get("/api/projects", headers=original).status_code
            assert status == 200
        assert requests == [path] + [f"{path}/renewals"] * 4
        assert not harness.resumed and not probe.killed_groups
        assert lease.lease_id in store.resume_intent_lease_ids()
        probe.groups_alive.clear()
        tick(ctx)
        assert len(harness.resumed) == 1
        assert requests[-1] == path
        assert lease.lease_id not in store.resume_intent_lease_ids()


@pytest.mark.parametrize("failure", ["lost-reply", "stale", "moved", "malformed"])
def test_restart_preserves_survivor_until_access_recovers(tmp_path: Path, failure: str) -> None:
    class AccessHub(FakeHub):
        current = ""

        def step_access(self, chunk_id: str, route_token: str) -> StepAccess | None:
            if failure == "lost-reply" and self.current == "first":
                self.current = "undelivered"
                raise HubClientError("reply dropped after commit")
            if route_token == "stale":
                if failure == "moved":
                    self.chunks[chunk_id] = replace(running_chunk(runner_id="r2"), route_id="rt_2")

                def refuse(request: httpx2.Request) -> httpx2.Response:
                    return httpx2.Response(409, json={"type": ROUTE_LOST})

                with httpx2.Client(transport=httpx2.MockTransport(refuse), base_url="http://hub") as client:
                    return HttpHubClient(client).step_access(chunk_id, route_token)
            grant = super().step_access(chunk_id, route_token)
            assert grant is not None
            self.current = grant.token
            return grant

        def rekey_route_token_for_recovery(self, chunk_id: str, *, route_id: str) -> str:
            if failure == "malformed" and not self.rekey_calls:
                self.rekey_calls.append(chunk_id)
                transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json={}))
                with httpx2.Client(transport=transport, base_url="http://hub") as client:
                    return HttpHubClient(client).rekey_route_token_for_recovery(chunk_id, route_id=route_id)
            return super().rekey_route_token_for_recovery(chunk_id, route_id=route_id)

    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, probe, clock = AccessHub(), FakeProbe({(100, "t100")}), FixedClock(_NOW)
    hub.fleet_flags = {"agent-access": True}
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    hub.chunks["ch_1"] = replace(running_chunk(), route_id="rt_1")
    hub.grants = [StepAccess("first", "https://hub", "tenant")]
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(
        store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, clock=clock
    )
    tick(ctx)
    hub.queue.clear()
    ResumeIntents(make_stores(store)).mark_graceful(now=_NOW)
    hub.grants.append(StepAccess("replacement", "https://hub", "tenant"))
    clock.advance(timedelta(minutes=5))
    tick(ctx)
    assert not probe.killed_groups and not probe.killed and not harness.resumed
    assert store.resume_intent_lease_ids()
    assert hub.renewed == ["ch_1"]
    assert hub.current == harness.launched_envs[0]["WH_TOKEN"] == "first"
    probe.alive.clear()
    if failure != "lost-reply":
        store.set_route_token("ch_1", token="stale", at=_NOW)
    tick(ctx)
    assert not harness.resumed
    if failure == "moved":
        assert hub.chunks["ch_1"].route_runner_id == "r2"
        assert not hub.rekey_calls
        return
    assert store.resume_intent_lease_ids()
    assert hub.rekey_calls == ([] if failure == "lost-reply" else ["ch_1"])
    if failure == "lost-reply":
        assert hub.current == "undelivered"
    if failure == "malformed":
        tick(ctx)
        assert len(hub.rekey_calls) == 2
    probe.alive.add((harness.resume_pid, harness.resume_process_start_time))
    tick(ctx)
    assert len(harness.resumed) == 1
    assert harness.launched_envs[-1]["WH_TOKEN"] == "replacement"
    assert not store.resume_intent_lease_ids()


def test_unavailable_access_leaves_the_only_nudge_for_the_next_tick(tmp_path: Path) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, probe, checks = FakeHub(), FakeProbe({(100, "t100")}), FakeCheckRunner()
    envelope = make_envelope(
        "ch_1",
        "build",
        node_id="nd_build",
        choices=[("pass", "ok")],
        acts_on_hub=True,
        produces=["required"],
        nudges=1,
        checks=["true"],
    )
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    hub.grants = [
        StepAccess("first", "https://hub", "tenant"),
        HubClientError("access endpoint unreachable"),
        StepAccess("replacement", "https://hub", "tenant"),
    ]
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(
        store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=probe, check_runner=checks
    )
    ctx.flags.apply_fleet_answer({"agent-access": True})
    Fill(ctx).run()
    lease = store.active_lease_for_chunk("ch_1")
    assert lease is not None
    probe.alive.clear()
    Advance(ctx).run()
    spent = store.nudged_generations(lease.lease_id, lease.epoch)
    assert not harness.resumed and not harness.judged and not checks.calls
    Advance(ctx).run()
    assert (len(hub.grants), len(harness.resumed), len(harness.judged)) == (0, 1, 0)
    assert not spent and not checks.calls
    assert store.nudged_generations(lease.lease_id, lease.epoch) == [1]
    assert harness.launched_envs[-1]["WH_TOKEN"] == "replacement"


@pytest.mark.parametrize("refusal", [PERSON_LEFT, ROUTE_LOST, NO_HUB_ACCESS])
def test_only_no_access_allows_a_builder(tmp_path: Path, refusal: str) -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/api/fleet/chunks/ch_1/hub-access"
        return httpx2.Response(404 if refusal == NO_HUB_ACCESS else 409, json={"type": refusal})

    class RefusingHub(FakeHub):
        def step_access(self, chunk_id: str, route_token: str) -> StepAccess | None:
            with httpx2.Client(transport=httpx2.MockTransport(respond), base_url="http://hub") as client:
                return HttpHubClient(client).step_access(chunk_id, route_token)

    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub = RefusingHub()
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(store, hub=hub, provider=FakeProvider({"e1": "/ws/e1"}), harness=harness, probe=FakeProbe())
    ctx.flags.apply_fleet_answer({"agent-access": True})
    Fill(ctx).run()
    if refusal == NO_HUB_ACCESS:
        assert len(harness.spawns) == 1
        assert not set(_REMOVED).intersection(harness.launched_envs[0])
        return
    assert store.active_lease_for_chunk("ch_1") is None and not harness.spawns
    hub.queue.clear()
    hub.chunks["ch_1"] = ChunkState(
        chunk_id="ch_1",
        status=ChunkStatus.RUNNING,
        route_id="rt_1",
        route_runner_id="r2" if refusal == ROUTE_LOST else "r1",
        route_workspace_id="ws1",
        route_environment_ids=["e1"],
        latest_epoch=1,
    )
    hub.get_envelope_calls.clear()
    Fill(ctx).run()
    if refusal == ROUTE_LOST:
        assert not store.bindings_for_chunk("ch_1")
    else:
        assert hub.get_envelope_calls == ["ch_1"]
    assert not harness.spawns


@pytest.mark.parametrize("exit_worker", [True, False])
def test_access_failure_spends_no_attempt_and_renewals_follow_live_worker(tmp_path: Path, exit_worker: bool) -> None:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    hub, clock, probe = FakeHub(), FixedClock(_NOW), FakeProbe({(100, "t100")})
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
    hub.claim_outcome = claimed_outcome("ch_1", envelope)
    hub.envelopes["ch_1"] = envelope
    hub.grants = [HubClientError("offline"), StepAccess("issued", "https://hub", "tenant")]
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    provider = FakeProvider({"e1": "/ws/e1"})
    ctx = make_context(store, hub=hub, provider=provider, harness=harness, probe=probe, clock=clock)
    ctx.flags.apply_fleet_answer({"agent-access": True})
    Fill(ctx).run()
    assert store.active_lease_for_chunk("ch_1") is None and not harness.spawns
    hub.chunks["ch_1"] = ChunkState(
        chunk_id="ch_1",
        status=ChunkStatus.RUNNING,
        route_runner_id="r1",
        route_workspace_id="ws1",
        route_environment_ids=["e1"],
        latest_epoch=1,
    )
    hub.queue.clear()
    Fill(ctx).run()
    assert len(harness.spawns) == 1
    clock.advance(timedelta(minutes=4))
    Advance(ctx).run()
    assert not hub.renewed
    clock.advance(timedelta(minutes=1))
    Advance(ctx).run()
    assert hub.renewed == ["ch_1"]
    hub.down = True
    for _ in range(4):
        clock.advance(timedelta(minutes=5))
        Advance(ctx).run()
    hub.down = False
    clock.advance(timedelta(minutes=5))
    Advance(ctx).run()
    assert hub.renewed == ["ch_1"] * 6
    restarted = make_context(store, hub=hub, provider=provider, harness=harness, probe=probe, clock=clock)
    restarted.flags.apply_fleet_answer({"agent-access": True})
    if exit_worker:
        probe.alive.clear()
        Advance(restarted).run()
        assert hub.renewed == ["ch_1"] * 6
        assert harness.judged
        return
    hub.refuse_renewal = True
    Advance(restarted).run()
    clock.advance(timedelta(minutes=5))
    Advance(restarted).run()
    assert hub.renewed == ["ch_1"] * 7
