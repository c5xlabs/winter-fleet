"""A runner serving no project and one sentinel, over its built host: what its registrations send and log."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from structlog.testing import capture_logs

import winter_fleet.runner.loop_wiring as loop_wiring
from tests.support.composed_host import build_host_process, host_runners, runner_get
from tests.support.config_inputs import load_host_config
from tests.support.host_files import TEST_RUNNER_ID, write_minimal_host
from tests.support.host_seed import seed_runners
from tests.support.hub_tokens import seal_runner_token
from tests.support.loop_roots import stepper_of
from tests.support.runner_fakes import FakeHub, make_store
from tests.support.runner_units import runner_settings_unit
from winter_fleet.foundation.clock import SystemClock
from winter_fleet.foundation.sentinels import SentinelServes
from winter_fleet.foundation.settings_record.vocabulary import Change
from winter_fleet.runner.hub.sentinels import SentinelDeclaration
from winter_fleet.runner.lifecycle.identity_check import IdentityCheck
from winter_fleet.runner.lifecycle.registration import Registration
from winter_fleet.runner.loop.context import LoopContext
from winter_fleet.runner.loop_wiring import RunnerStepper
from winter_fleet.runner.stores import RunnerStores

_ENTRY = 'sentinels = [{ serves = "project", project = "docs" }]\nsentinel_env = ["TOKEN"]\n'
_DECLARED = (SentinelDeclaration(SentinelServes.PROJECT, "docs"),)
_UNUSED = "sentinel keys are not in use: the hub has its sentinels flag off"
_UNKNOWN = "sentinels entries name projects the tenant does not have"
_REPEATED = "sentinels entries name one project twice; the runner serves no sentinels until one is removed"


@contextmanager
def _started(
    root: Path, hub: FakeHub, monkeypatch: pytest.MonkeyPatch, *, runner: str = _ENTRY
) -> Generator[tuple[RunnerStepper, RunnerStores]]:
    """The runner's stepper, whose tick is the identity check and the registration against ``hub``."""
    url = f"sqlite:///{root / 'host.db'}"
    write_minimal_host(root, top=f'db_url = "{url}"', runner=runner)
    host = load_host_config(root)
    make_store(url, TEST_RUNNER_ID)
    seal_runner_token(root, url, TEST_RUNNER_ID, "test-token")
    ready, halted = seed_runners(host, clock=SystemClock())
    assert not halted
    graph = build_host_process(host, ready)

    def tick(ctx: LoopContext) -> None:
        IdentityCheck(replace(ctx, token_identity=hub)).run()
        Registration(replace(ctx, hub=hub)).run()

    monkeypatch.setattr(loop_wiring, "tick", tick)
    (built,) = host_runners(graph)
    stepper = stepper_of(built)
    try:
        yield stepper, runner_get(built, RunnerStores)
    finally:
        stepper.close()
        graph.close()


def test_with_the_flag_off_the_runner_registers_without_its_entries_and_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = FakeHub(default_runner_id=TEST_RUNNER_ID)
    with _started(tmp_path, hub, monkeypatch) as (stepper, stores), capture_logs() as logs:
        hub.down = True
        stepper.timed_tick()
        assert not [log for log in logs if log["event"] == _UNUSED]  # nothing is known of the flag yet
        hub.down = False
        stepper.timed_tick()
        with runner_settings_unit(stores.settings) as tx:
            stores.settings.write(
                Change("edit", sets={"gates": ["review"]}),
                if_match=stores.settings.snapshot().revision,
                validate=lambda _: {},
                door="api",
                actor="test",
                transaction=tx,
            )
        stepper.timed_tick()

    assert hub.registered_gates == [(), ("review",)]
    assert hub.registered_bindings == [(), ()]
    assert hub.registered_sentinels == [None, None]
    assert [log["keys"] for log in logs if log["event"] == _UNUSED] == [["sentinels", "sentinel_env"]]


def test_the_entries_are_sent_once_the_hub_turns_the_flag_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = FakeHub(default_runner_id=TEST_RUNNER_ID)
    with _started(tmp_path, hub, monkeypatch) as (stepper, _):
        stepper.timed_tick()
        hub.fleet_flags = {"sentinels": True}
        stepper.timed_tick()

    assert hub.registered_sentinels == [None, _DECLARED]


def test_a_runner_setting_neither_key_says_nothing_off_and_declares_none_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = FakeHub(default_runner_id=TEST_RUNNER_ID)
    with _started(tmp_path, hub, monkeypatch, runner="") as (stepper, _), capture_logs() as logs:
        stepper.timed_tick()
        hub.fleet_flags = {"sentinels": True}
        stepper.timed_tick()

    assert hub.registered_sentinels == [None, ()]
    assert not [log for log in logs if log["event"] == _UNUSED]


def test_a_project_the_tenant_lacks_is_named_once_per_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = FakeHub(default_runner_id=TEST_RUNNER_ID)
    hub.fleet_flags = {"sentinels": True}
    with _started(tmp_path, hub, monkeypatch) as (stepper, _), capture_logs() as logs:
        for unknown in (("docs",), ("docs",), (), ("docs",)):
            hub.unknown_sentinel_projects = unknown
            stepper.timed_tick()

    assert [log["projects"] for log in logs if log["event"] == _UNKNOWN] == [["docs"], ["docs"]]


def test_entries_for_one_project_are_named_once_per_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = FakeHub(default_runner_id=TEST_RUNNER_ID)
    hub.fleet_flags = {"sentinels": True}
    with _started(tmp_path, hub, monkeypatch) as (stepper, _), capture_logs() as logs:
        for repeated in (("docs", "proj_1"), ("docs", "proj_1"), (), ("docs", "proj_1")):
            hub.repeated_sentinel_projects = repeated
            stepper.timed_tick()

    assert [log["projects"] for log in logs if log["event"] == _REPEATED] == [["docs", "proj_1"]] * 2
