"""Whom a runner's own page names (component tier).

A signed-in person's chunk pause and resume, requeue note, runner pause and floor clear carry the hub user id their
session holds, and name them by username whatever the client sent. A session from before sessions held an id names no
id, and a caller no sign-in was asked of keeps the name it sent."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from tests.support.config_inputs import create_runner_app
from tests.support.host_files import one_workspace
from tests.support.registry_overrides import owned_ref
from tests.support.runner_client import runner_client
from tests.support.runner_fakes import (
    FIXTURE_RUNNER_ID,
    FakeProvider,
    SqlAlchemyRunnerStore,
    make_host_stores,
    make_store,
    no_retry_clock,
    registered_identity,
    single_workspace,
)
from tests.support.runner_mint import new_mint
from tests.support.runner_sign_in import SignIn
from tests.support.runner_units import bound_runner_id
from tests.support.status_settings import fixed_status_settings
from winter_fleet.foundation.clock import IClock, SystemClock
from winter_fleet.foundation.fact_kinds import REQUEUE_NOTED, RUNNER_LOCALLY_PAUSED, RUNNER_LOCALLY_RESUMED
from winter_fleet.foundation.registry.internal.overrides import OverrideSet
from winter_fleet.foundation.registry.internal.recording import RecordingRegistry
from winter_fleet.runner.auth.roles import Role
from winter_fleet.runner.auth.session import RunnerSession, SessionCookie
from winter_fleet.runner.config import RunnerConfig, SubscriptionDeclaration
from winter_fleet.runner.harness.claude_code.section import CLAUDE_CODE_HARNESS_ID
from winter_fleet.runner.harness.identity import SessionReference
from winter_fleet.runner.harness.registry import HarnessRegistry
from winter_fleet.runner.leases.model import NewLease
from winter_fleet.runner.operator.requeue import RequeueService
from winter_fleet.runner.status.view import RunnerStatusService
from winter_fleet.runner.subscriptions.subscription_sampler import PROVIDER_ANTHROPIC

_ALICE = "usr_alice"
_PLAN = SubscriptionDeclaration(slug="team-plan", name="Team plan", provider=PROVIDER_ANTHROPIC)
_SUMMARY: dict[str, object] = {
    "chunk_id": "ch_1",
    "graph_id": "gr_1",
    "status": "paused",
    "current_node_id": "nd_build",
    "current_node_name": "build",
    "runner_id": None,
    "environment_count": 0,
}


class _World:
    def __init__(self, client: TestClient, store: SqlAlchemyRunnerStore, db_url: str) -> None:
        self.client = client
        self.store = store
        self.db_url = db_url
        #: The body of each chunk pause and resume the hub was sent, ``None`` for an empty one.
        self.sent: list[object] = []

    def ok(self, method: str, path: str, body: dict[str, object] | None = None) -> Any:
        resp = self.client.request(method, path, json=body)
        assert resp.status_code in (200, 202), resp.text
        return resp.json()

    def reported(self, *kinds: str) -> list[dict[str, Any]]:
        return [json.loads(fact.payload) for fact in self.store.pending_outbound() if fact.kind in kinds]


def _status(store: SqlAlchemyRunnerStore, config: RunnerConfig, clock: IClock) -> RunnerStatusService:
    return RunnerStatusService(
        clock,
        pause=store,
        daemon_liveness=store,
        lease_record=store,
        outbound=store,
        environments=store,
        asks=store,
        takeover=store,
        escalations=store,
        identity=registered_identity(FIXTURE_RUNNER_ID, config.name),
        identity_verdict=None,
        runner_name=config.name,
        home_workspace=lambda: config.home_workspace.id,
        settings=fixed_status_settings(bindings=(), agents=config.agents, gates=()),
        hub_url=config.hub_url,
        workspaces=single_workspace(FakeProvider({}), workspace_id="ws-1"),
        runner_dir="",
        harnesses=HarnessRegistry({}),
    )


@contextmanager
def _world(tmp_path: Path, *, gated: bool = True, user_id: str | None = _ALICE) -> Generator[_World]:
    """A runner spending no subscription, with ``alice`` signed in to its pages when the hub offers sign-in."""
    db_url = f"sqlite:///{tmp_path / 'runner.db'}"
    store = make_store(db_url)
    sent: list[object] = []

    def hub(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content) if request.content else None)
        return httpx2.Response(202, json=_SUMMARY)

    sign_in = SignIn("rn_client", gated=gated)
    config = RunnerConfig(root=tmp_path, db_url=db_url, hub_url="http://hub.local", workspaces=one_workspace(id="ws-1"))
    clock = SystemClock()

    def overrides(registry: RecordingRegistry) -> OverrideSet:
        replaced = sign_in.overrides(registry)
        requeues = RequeueService(store, store, store, store, bound_runner_id(store), clock)
        replaced.replace_value(owned_ref(registry, RequeueService), requeues)
        return replaced

    app = create_runner_app(
        config,
        subscriptions=(_PLAN,),
        overrides=overrides,
        store=store,
        services={RunnerStatusService | None: _status(store, config, clock)},
        hub_proxy_client=httpx2.Client(transport=httpx2.MockTransport(hub)),
        hub_retry_clock=no_retry_clock(),
    )
    now = datetime.now(UTC)
    with runner_client(app) as client:
        if gated:
            session = RunnerSession("alice", Role.CONTRIBUTOR, now, now + timedelta(hours=1), user_id=user_id)
            client.cookies.set(sign_in.names.session, SessionCookie(sign_in.secret).mint(session))
        world = _World(client, store, db_url)
        world.sent = sent
        yield world


def _escalate(store: SqlAlchemyRunnerStore) -> None:
    now = datetime.now(UTC)
    store.record_mint(
        new_mint(
            NewLease(
                lease_id="lease_1",
                chunk_id="ch_1",
                graph_id="gr_1",
                node_id="nd_build",
                node_name="build",
                epoch=1,
                retries_max=2,
                created_at=now,
            )
        )
    )
    store.record_spawn(
        "lease_1",
        pid=100,
        process_start_time="start-100",
        session=SessionReference(CLAUDE_CODE_HARNESS_ID, "sess-a"),
        spawned_at=now,
    )
    store.record_binding(chunk_id="ch_1", environment_id="e1", workdir="/ws/e1", bound_at=now)
    store.record_closure(lease_id="lease_1", chunk_id="ch_1", node_id="nd_build", reason="escalated", closed_at=now)


@pytest.mark.parametrize(
    ("gated", "user_id", "body"),
    [(True, _ALICE, {"by_user_id": _ALICE}), (True, None, None), (False, None, None)],
    ids=["signed-in", "session-without-an-id", "sign-in-off"],
)
def test_a_chunk_pause_and_resume_send_the_id_the_session_holds(
    tmp_path: Path, gated: bool, user_id: str | None, body: object
) -> None:
    with _world(tmp_path, gated=gated, user_id=user_id) as world:
        world.ok("POST", "/api/chunks/ch_1/pause")
        world.ok("POST", "/api/chunks/ch_1/resume")

        assert world.sent == [body, body]


@pytest.mark.parametrize("user_id", [_ALICE, None], ids=["signed-in", "session-without-an-id"])
def test_a_requeue_note_names_the_id_the_session_holds(tmp_path: Path, user_id: str | None) -> None:
    with _world(tmp_path, user_id=user_id) as world:
        _escalate(world.store)
        world.ok("POST", "/api/chunks/ch_1/requeues", {"note": "use the v2 schema"})

        [noted] = world.reported(REQUEUE_NOTED)
        assert (noted["note"], noted["by_user_id"]) == ("use the v2 schema", user_id)


@pytest.mark.parametrize(
    ("gated", "user_id", "by"),
    [(True, _ALICE, "alice"), (True, None, "alice"), (False, None, "mallory")],
    ids=["signed-in", "session-without-an-id", "sign-in-off"],
)
def test_a_runner_pause_and_start_name_the_signed_in_person_over_the_client_s_word(
    tmp_path: Path, gated: bool, user_id: str | None, by: str
) -> None:
    with _world(tmp_path, gated=gated, user_id=user_id) as world:
        world.ok("PATCH", "/api/runner", {"paused": True, "by": "mallory"})
        world.ok("PATCH", "/api/runner", {"paused": False, "by": "mallory"})

        assert [
            (fact["by"], fact.get("by_user_id"))
            for fact in world.reported(RUNNER_LOCALLY_PAUSED, RUNNER_LOCALLY_RESUMED)
        ] == [(by, user_id)] * 2


@pytest.mark.parametrize(
    ("gated", "user_id", "by"),
    [(True, _ALICE, "alice"), (True, None, "alice"), (False, None, "mallory")],
    ids=["signed-in", "session-without-an-id", "sign-in-off"],
)
def test_a_floor_clear_shows_the_username_and_keeps_the_id(
    tmp_path: Path, gated: bool, user_id: str | None, by: str
) -> None:
    with _world(tmp_path, gated=gated, user_id=user_id) as world:
        runner = world.ok("POST", "/api/runner/floor/clear", {"by": "mallory"})
        host = world.ok("POST", "http://testserver/api/host/subscriptions/team-plan/floor/clear", {"by": "mallory"})

        assert (runner["by"], host["by"]) == (by, by)
        assert _ALICE not in json.dumps([runner, host])
        kept = [
            world.store.latest_floor_clear(),
            make_host_stores(world.store).usage_limits.latest_floor_clear("team-plan"),
        ]
        assert [(clear.by, clear.by_user_id) for clear in kept if clear is not None] == [(by, user_id)] * 2
