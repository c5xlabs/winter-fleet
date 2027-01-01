"""``access.start_check`` changed on a running hub: a claim, a runner's next step, a hub step and a cadence's mint each
hold once it enforces and start once it logs again, with no restart. A hub that enforced with sign-in off starts all its
work once sign-in is on."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.support.claim_world import ClaimWorld, running_claim
from tests.support.config_inputs import build_hosted_hub_app
from tests.support.flow_driver_world import World
from tests.support.hub_request_auth import bearer
from tests.support.scaffolding import (
    TEST_HUB_ACTIONS,
    HubHarness,
    default_project,
    seed_runner,
    seed_session,
    seed_user,
)
from tests.support.step_start_rows import starts
from winter_fleet.auth_core import Role
from winter_fleet.foundation.settings_record.vocabulary import Change
from winter_fleet.hub import app as hub_app
from winter_fleet.hub.api.auth_session import in_tenant
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.service import principal
from winter_fleet.hub.config import AUTH_MODE_OAUTH, AuthConfig
from winter_fleet.hub.delivery.action_registry import HubActions
from winter_fleet.hub.domain.accountability.enforcement import StartEnforcement
from winter_fleet.hub.domain.actions.effects import Pass
from winter_fleet.hub.domain.cadence.sweep import TenantCadence
from winter_fleet.hub.domain.delivery.flows import RECONCILE_FLOOR

_GRAPH = """
name: default
entry: build
nodes:
  build:
    executor: runner
    prompt: Build it.
    judgement:
      prompt: Check the build.
      choices:
        pass: {description: Built, to: done}
"""


def _choose(hub: HubHarness, mode: StartEnforcement) -> None:
    assert hub.settings is not None
    change = Change("edit", sets={"access.start_check": mode.value})
    revision = hub.settings.reader.snapshot().revision
    hub.settings.authoring.apply(change, if_match=revision, door="api", actor="test")


@pytest.fixture
def world(tmp_path: Path) -> ClaimWorld:
    return ClaimWorld(tmp_path, with_settings=True)


def _nightly(hub: HubHarness, project: str, *, author: Any = None) -> None:
    """An hourly cadence of one chore, due at once. ``author`` signs in to create it."""
    client = hub.client
    assert client.post("/api/graphs", json={"definition_yaml": _GRAPH}).status_code == 201
    routine = {"slug": "sweep", "graph_name": "default", "default_scope_slug": "sweep"}
    created = client.post(f"/api/projects/{project}/routines", json=routine)
    assert created.status_code == 201, created.text
    if author is not None:
        client.cookies.set("bz_session", seed_session(hub, author))
    cadence = {"slug": "nightly", "spacing": "1h", "chores": [{"routine": "sweep", "key": "plain"}]}
    created = client.post(f"/api/projects/{project}/cadences", json=cadence)
    assert created.status_code == 201, created.text


def test_a_claim_follows_the_setting(world: ClaimWorld) -> None:
    chunk = world.chunk("1")
    world.ada_leaves()
    assert world.legacy() == world.matched() == [chunk]

    _choose(world.hub, StartEnforcement.ENFORCE)
    assert world.legacy() == world.matched() == []
    assert world.claim(chunk).status_code == 409

    _choose(world.hub, StartEnforcement.LOG)
    assert world.matched() == [chunk]
    assert world.claim(chunk).status_code == 201


@pytest.mark.parametrize("shell", [False, True])
def test_a_running_step_finishes_and_the_next_one_follows_the_setting(world: ClaimWorld, shell: bool) -> None:
    hub = world.hub
    chunk, submission = running_claim(world, shell=shell)
    path, headers = f"/api/fleet/chunks/{chunk}", bearer(world.token)
    world.ada_leaves()
    _choose(hub, StartEnforcement.ENFORCE)
    assert [row.live for row in starts(hub, chunk)] == [True]
    assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200

    reply = hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.json()["outcome"] == ("next" if shell else "migrated"), reply.text
    assert reply.json().get("next_envelope") is None
    hub.take_turns()
    assert [row.live for row in starts(hub, chunk)] == [False]

    _choose(hub, StartEnforcement.LOG)
    if shell:
        hub.take_turns()
        assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
    else:
        assert world.claim(chunk).status_code == 201
    assert [row.live for row in starts(hub, chunk)] == [False, True]


def test_a_hub_step_follows_the_setting_on_the_next_tick(tmp_path: Path) -> None:
    world = World(tmp_path, auth_mode=AUTH_MODE_OAUTH, with_settings=True)
    hub = world.hub
    root = seed_user(hub, username="root", role=Role.ADMIN)
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    seed_runner(hub, "r1")
    hub.client.cookies.set("bz_session", seed_session(hub, ada))
    waiting = world.at_merge()
    members = hub.resolve_hub(TenantMembers)
    held = hub.resolve_hub(IReadTenantGrants).grants_of(world.tenant, root.user_id)
    acting = in_tenant(principal(root, tenant=None, role=None, hub_admin=False), world.tenant, held)
    members.change(actor=acting, subject=members.member(ada, tenant=world.tenant), to_role=None)
    hub.client.cookies.set("bz_session", seed_session(hub, root))

    _choose(hub, StartEnforcement.ENFORCE)
    world.tick()
    assert world.submissions(waiting) == []
    # The line has converged, so without a wake the next ticks would pass the tenant over until the floor.
    hub.clock.advance(RECONCILE_FLOOR / 2)
    assert world.tick().skipped == (world.tenant,)

    _choose(hub, StartEnforcement.LOG)
    world.tick()
    assert world.action.passes == [waiting]


def test_a_mint_follows_the_setting(world: ClaimWorld) -> None:
    hub = world.hub
    world.sign_in("root")
    assert hub.client.put(f"/api/members/{world.ada.user_id}", json={"role": "admin"}).is_success
    _nightly(hub, default_project(hub.engine, hub.tenant), author=world.ada)
    world.ada_leaves()
    cadence = hub.default_adapter(TenantCadence)
    assert len(cadence.due()) == 1

    _choose(hub, StartEnforcement.ENFORCE)
    assert cadence.due() == []

    _choose(hub, StartEnforcement.LOG)
    assert len(cadence.due()) == 1


@pytest.mark.parametrize("mode", list(StartEnforcement))
def test_a_removal_withdraws_a_paused_start_only_while_enforcing(world: ClaimWorld, mode: StartEnforcement) -> None:
    hub = world.hub
    chunk = world.chunk("1")
    assert world.claim(chunk).status_code == 201
    # Enforced first either way, so the log case shows the removal reads the setting as it now stands.
    _choose(hub, StartEnforcement.ENFORCE)
    if mode is StartEnforcement.LOG:
        _choose(hub, mode)
    world.sign_in("root")
    assert hub.client.post(f"/api/chunks/{chunk}/pause", json={}).is_success
    hub.clock.advance(timedelta(seconds=1))
    assert hub.client.delete(f"/api/members/{world.ada.user_id}").is_success
    assert hub.client.post(f"/api/chunks/{chunk}/resume", json={}).is_success
    path, headers = f"/api/fleet/chunks/{chunk}/envelope", bearer(world.token)
    if mode is StartEnforcement.LOG:
        # Read before any tick: a tick under log would start a withdrawn visit afresh.
        assert [row.live for row in starts(hub, chunk)] == [True]
        assert hub.client.get(path, headers=headers).status_code == 200
        return
    hub.take_turns()
    assert [row.live for row in starts(hub, chunk)] == [False]
    assert hub.client.get(path, headers=headers).status_code == 409

    _choose(hub, StartEnforcement.LOG)
    hub.take_turns()
    assert hub.client.get(path, headers=headers).status_code == 200
    assert [row.live for row in starts(hub, chunk)] == [False, True]


def test_work_made_with_sign_in_off_starts_once_sign_in_is_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = World(tmp_path, enforcement=StartEnforcement.ENFORCE)
    hub = before.hub
    ready, _ = before.mint(ref="1")
    assert hub.client.post(f"/api/chunks/{ready}/detach").is_success
    running, build = before.mint(ref="2")
    delivering = before.at_merge(ref="3")
    _nightly(hub, default_project(hub.engine, before.tenant))
    root = seed_user(hub, username="root", role=Role.ADMIN)
    assert hub.config is not None

    # The hosted boot is what adopts the operator's work; it must know the graph's action to keep the delivery in line.
    actions = HubActions.of([*TEST_HUB_ACTIONS.implementations.values(), before.action])

    def with_landing(_environ: Mapping[str, str]) -> HubActions:
        return actions

    monkeypatch.setattr(hub_app, "build_hub_actions", with_landing)
    oauth = replace(hub.config, auth=AuthConfig(mode=AUTH_MODE_OAUTH))
    hosted = build_hosted_hub_app(oauth, clock=hub.clock)
    hosted.state.hosted_cleanup.close()

    after = World(tmp_path, auth_mode=AUTH_MODE_OAUTH, enforcement=StartEnforcement.ENFORCE)
    client = after.hub.client
    client.cookies.set("bz_session", seed_session(after.hub, root))
    assert client.get("/api/chunks?awaiting_person=true").json()["chunks"] == []
    body = {"chunk_id": ready, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["env-1"]}
    assert client.post("/api/fleet/routes", json=body).status_code == 201
    after.complete(running, build)
    after.action.answer = Pass(choice="landed")
    after.hub.take_turns(ticks=3)
    assert sorted(after.action.passes) == sorted([running, delivering])
    assert len(after.hub.default_adapter(TenantCadence).due()) == 1
