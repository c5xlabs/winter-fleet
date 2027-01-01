"""A token an agent prints reaches neither the runner's store nor its log, whichever text carried it."""

from __future__ import annotations

import io
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.support.runner_fakes import (
    FIXTURE_RUNNER_ID,
    FakeArtifactChecker,
    FakeHarness,
    FakeHub,
    FakeProbe,
    FakeProvider,
    SqlAlchemyRunnerStore,
    make_context,
    make_envelope,
    make_store,
    serving,
)
from tests.support.runner_mint import new_mint
from tests.support.runner_units import bound_runner_id
from tests.support.token_samples import ACCESS_KEY, STEP_TOKEN
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.foundation.fact_kinds import EVENT_RECORDED
from winter_fleet.foundation.logging import LiveStderr
from winter_fleet.runner.harness.adapter import WorkerHandle
from winter_fleet.runner.harness.claude_code.section import CLAUDE_CODE_HARNESS_ID
from winter_fleet.runner.harness.identity import SessionReference
from winter_fleet.runner.hub.outbound import OutboundFacts
from winter_fleet.runner.hub.outbound_buffer import COMPLETION_KIND
from winter_fleet.runner.leases.asks import AskService
from winter_fleet.runner.leases.model import NewLease
from winter_fleet.runner.leases.worker_lease import WorkerLease
from winter_fleet.runner.loop.context import LoopConfig
from winter_fleet.runner.loop.steps import Advance
from winter_fleet.runner.operator.attachments import AttachmentService

_NOW = datetime(2026, 7, 17, 12, 0, 0, tzinfo=UTC)
_HANDLE = WorkerHandle(session_id="sess-a", pid=100, process_start_time="start-100", pgid=100)
_TOKENS = pytest.mark.parametrize("token", [ACCESS_KEY, STEP_TOKEN])


def _seeded(tmp_path: Path) -> tuple[SqlAlchemyRunnerStore, WorkerLease]:
    store = make_store(f"sqlite:///{tmp_path / 'runner.db'}")
    store.record_mint(new_mint(NewLease("lease_1", "ch_1", "gr_1", "nd_build", "build", 1, 2, _NOW)))
    store.record_spawn(
        "lease_1",
        pid=100,
        process_start_time="start-100",
        session=SessionReference(CLAUDE_CODE_HARNESS_ID, "sess-a"),
        spawned_at=_NOW,
    )
    store.record_binding(chunk_id="ch_1", environment_id="e1", workdir="/ws/e1", bound_at=_NOW, workspace_id="ws1")
    lease = store.active_lease("lease_1")
    assert lease is not None
    return store, WorkerLease(lease=lease, active=True)


def _stored(tmp_path: Path) -> bytes:
    """Every byte the store holds, its write-ahead log included."""
    return b"".join(path.read_bytes() for path in sorted(tmp_path.glob("runner.db*")))


@_TOKENS
def test_a_submitted_artifact_is_cleaned_before_the_hub_or_the_store_sees_it(tmp_path: Path, token: str) -> None:
    store, worker = _seeded(tmp_path)
    checker = FakeArtifactChecker()
    service = AttachmentService(store, FixedClock(_NOW), store, store, stage_check=checker)
    service.attach(worker, name="notes", content=f"ran with {token}\n")
    assert store.attachments_for_lease("lease_1") == {"notes": "ran with [redacted]\n"}
    assert checker.calls == [("ch_1", "notes", "ran with [redacted]\n")]
    assert token.encode() not in _stored(tmp_path)


@_TOKENS
def test_a_question_and_its_options_are_cleaned(tmp_path: Path, token: str) -> None:
    store, worker = _seeded(tmp_path)
    service = AskService(store, store, store, bound_runner_id(store), FixedClock(_NOW))
    service.record_ask(worker, question=f"is {token} yours?", options=[f"yes {token}", "no"])
    (ask,) = store.open_asks()
    assert (ask.question, ask.options) == ("is [redacted] yours?", ["yes [redacted]", "no"])
    assert token.encode() not in _stored(tmp_path)


@_TOKENS
@pytest.mark.parametrize("after", [10, 1980], ids=["whole", "cut by the tail"])
def test_a_failed_attempts_tail_is_cleaned(tmp_path: Path, token: str, after: int) -> None:
    store, _ = _seeded(tmp_path)
    output = tmp_path / "output"
    output.mkdir()
    (output / "lease_1.1.stderr").write_text(f"fatal: {token}" + "." * after)
    config = LoopConfig(runner_name="r1", runner_id=FIXTURE_RUNNER_ID, bindings=serving(), agents=1)
    hub = FakeHub()
    hub.envelopes = {"ch_1": make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")])}
    ctx = make_context(
        store,
        hub=hub,
        provider=FakeProvider({"e1": "/ws/e1"}),
        harness=FakeHarness(handle=_HANDLE, verdict=None),
        probe=FakeProbe(),
        config=replace(config, worker_stdout_dir=str(output)),
    )
    Advance(ctx).run()
    Advance(ctx).run()

    (event,) = [json.loads(fact.payload) for fact in store.pending_outbound() if fact.kind == EVENT_RECORDED]
    assert event["kind"] == "attempt-failed"
    assert event["detail"]["stderr_tail"] == ("fatal: [redacted]" if after == 10 else "") + "." * after
    assert token[-20:].encode() not in _stored(tmp_path)


@_TOKENS
def test_a_failed_commands_event_is_cleaned(tmp_path: Path, token: str) -> None:
    store, _ = _seeded(tmp_path)
    ctx = make_context(
        store,
        hub=FakeHub(),
        provider=FakeProvider({}),
        harness=FakeHarness(handle=_HANDLE, verdict=None),
        probe=FakeProbe(),
    )
    OutboundFacts(ctx).command_failed(
        chunk_id="ch_1", lease_id="lease_1", node_name="build", command=f"git push {token}", stderr_tail=f"no {token}"
    )
    (event,) = [json.loads(fact.payload) for fact in store.pending_outbound() if fact.kind == EVENT_RECORDED]
    assert event["message"] == "command failed: git push [redacted]"
    assert event["detail"] == {"command": "git push [redacted]", "stderr_tail": "no [redacted]"}
    assert token.encode() not in _stored(tmp_path)


@_TOKENS
def test_a_verdicts_assessment_is_cleaned(tmp_path: Path, token: str) -> None:
    store, _ = _seeded(tmp_path)
    hub = FakeHub()
    hub.envelopes = {"ch_1": make_envelope("ch_1", "build", node_id="nd_build", choices=[("pass", "ok")])}
    ctx = make_context(
        store,
        hub=hub,
        provider=FakeProvider({"e1": "/ws/e1"}),
        harness=FakeHarness(handle=_HANDLE, verdict="pass", assessment=f"done with {token}"),
        probe=FakeProbe(),
    )
    Advance(ctx).run()
    Advance(ctx).run()
    (completion,) = [json.loads(fact.payload) for fact in store.pending_outbound() if fact.kind == COMPLETION_KIND]
    assert completion["submission"]["reason"] == "done with [redacted]"
    assert token.encode() not in _stored(tmp_path)


@_TOKENS
def test_a_log_line_is_cleaned(token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    output = io.StringIO()
    monkeypatch.setattr(sys, "stderr", output)
    LiveStderr().write(f"\x1b[31m{token}\x1b[0m " + json.dumps({"detail": f"a\n{token}"}))
    assert output.getvalue() == '\x1b[31m[redacted]\x1b[0m {"detail": "a\\n[redacted]"}'
