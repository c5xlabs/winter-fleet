"""The lease survives the mint boundary; the agent credential does not."""

import multiprocessing
import signal
from pathlib import Path

import pytest

from tests.crash.support import CrashEnv
from tests.support.runner_fakes import (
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
from winter_fleet.foundation.chunk_status import ChunkStatus
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.harness.session_settings import StepAccess
from winter_fleet.runner.hub.client import QueueEntry
from winter_fleet.runner.lifecycle.resume_intents import ResumeIntents
from winter_fleet.runner.loop.steps import Fill, Reap
from winter_fleet.runner.loop.tick import tick
from winter_fleet.runner.node_steps.chunk_state import ChunkState

pytestmark = pytest.mark.crash_sweep


def _survivor(root: Path, *, start: bool) -> None:
    store = make_store(f"sqlite:///{root / 'runner.db'}")
    hub = FakeHub()
    hub.fleet_flags = {"agent-access": True}
    hub.chunks["ch_1"] = running_chunk()
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.envelopes["ch_1"] = envelope
    probe = FakeProbe({(100, "t100")})
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(store, hub=hub, provider=FakeProvider({"e1": str(root)}), harness=harness, probe=probe)
    if start:
        hub.grants = [StepAccess("original", "https://hub", "tenant")]
        hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
        hub.claim_outcome = claimed_outcome("ch_1", envelope)
        tick(ctx)
        hub.queue.clear()
        ResumeIntents(make_stores(store)).mark_graceful(now=ctx.clock.now())
    # An empty issuance script fails on any request that would revoke the survivor.
    tick(ctx)
    assert store.resume_intent_lease_ids()
    assert hub.renewed == ["ch_1"]
    assert not probe.killed_groups and not probe.killed and not harness.resumed


def test_crash_before_survivor_shutdown_keeps_renewing(
    crash_env: CrashEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as env:
        env.setenv("BLIZZARD_CRASH_POINT", "resume.before-reattach")
        env.setenv("BLIZZARD_CRASH_FENCE", "1")
        child = multiprocessing.get_context("spawn").Process(target=_survivor, args=(tmp_path,), kwargs={"start": True})
        child.start()
        child.join(60)
        if child.is_alive():
            child.kill()
            child.join()
            pytest.fail("resume did not finish")
    assert child.exitcode == -signal.SIGKILL
    _survivor(tmp_path, start=False)


def _run(root: Path, token: str, *, restart: bool = False) -> None:
    store = make_store(f"sqlite:///{root / 'runner.db'}")
    hub = FakeHub()
    envelope = make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")], acts_on_hub=True)
    hub.envelopes["ch_1"] = envelope
    hub.grants = [StepAccess(token, "https://hub", "tenant")]
    harness = FakeHarness(handle=WorkerHandle("sess-1", 100, "t100", 100), verdict="pass")
    ctx = make_context(store, hub=hub, provider=FakeProvider({"e1": str(root)}), harness=harness, probe=FakeProbe())
    ctx.flags.apply_fleet_answer({"agent-access": True})
    if not restart:
        hub.queue = [QueueEntry(chunk_id="ch_1", graph_id="gr_1", position=0)]
        hub.claim_outcome = claimed_outcome("ch_1", envelope)
        Fill(ctx).run()
        pytest.fail("missed lease mint")
    hub.chunks["ch_1"] = ChunkState(
        chunk_id="ch_1",
        status=ChunkStatus.RUNNING,
        route_id="route",
        route_runner_id="r1",
        route_workspace_id="ws1",
        route_environment_ids=["e1"],
        latest_epoch=1,
    )
    assert store.active_lease_for_chunk("ch_1") is not None
    Reap(ctx).run()
    Fill(ctx).run()
    assert not hub.grants
    assert harness.launched_envs[0]["WH_TOKEN"] == token


def test_restart_requests_access_again(crash_env: CrashEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as env:
        env.setenv("BLIZZARD_CRASH_POINT", "spawn.after-lease-mint.before-spawn")
        env.setenv("BLIZZARD_CRASH_FENCE", "1")
        child = multiprocessing.get_context("spawn").Process(target=_run, args=(tmp_path, "first-step-secret"))
        child.start()
        child.join(60)
        if child.is_alive():
            child.kill()
            child.join()
            pytest.fail("mint did not finish")
    assert child.exitcode == -signal.SIGKILL
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"first-step-secret" not in path.read_bytes()
    _run(tmp_path, "replacement-step-secret", restart=True)
