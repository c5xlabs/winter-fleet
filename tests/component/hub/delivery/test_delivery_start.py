"""Delivery starts are checked once per visit, including a visit already in the line."""

from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import select

from tests.support.flow_driver_world import World
from tests.support.scaffolding import (
    flow_unit,
    hub_scoped,
    hub_store_connections,
    seed_membership,
    seed_runner,
    seed_session,
    seed_user,
)
from tests.support.step_start_rows import starts
from winter_fleet.auth_core import Role
from winter_fleet.hub.api.auth_session import in_tenant
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.service import principal
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.enforcement import StartEnforcement
from winter_fleet.hub.domain.accountability.model import chunk_subject
from winter_fleet.hub.domain.accountability.start_check import StartCheck
from winter_fleet.hub.domain.actions.effects import Pass
from winter_fleet.hub.domain.delivery.flows import FlowLine, Submission
from winter_fleet.hub.domain.delivery.ports.flows import IWriteFlows
from winter_fleet.hub.store import schema as s


@pytest.mark.parametrize("mode", [StartEnforcement.ENFORCE, StartEnforcement.LOG])
def test_departure_before_submission_before_turn_and_after_turn(tmp_path: Path, mode: StartEnforcement) -> None:
    world = World(tmp_path, auth_mode=AUTH_MODE_OAUTH, enforcement=mode)
    hub, tenant = world.hub, world.tenant
    root = seed_user(hub, username="root", role=Role.ADMIN)
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    seed_runner(hub, "r1")
    hub.client.cookies.set("bz_session", seed_session(hub, ada))
    started = world.at_merge(ref="1")
    world.tick()
    waiting = world.at_merge(ref="2")
    world.lines(tenant).reconcile(0)
    hub.clock.advance(timedelta(seconds=1))
    new = world.at_merge(ref="3")
    hub.client.cookies.set("bz_session", seed_session(hub, root))
    behind = world.at_merge(ref="4")
    members = hub.resolve_hub(TenantMembers)
    held = hub.resolve_hub(IReadTenantGrants).grants_of(tenant, root.user_id)
    actor = in_tenant(principal(root, tenant=None, role=None, hub_admin=False), tenant, held)
    members.change(actor=actor, subject=members.member(ada, tenant=tenant), to_role=None)
    world.lines(tenant).reconcile(0)
    [place] = world.detail(waiting)["flow_places"]
    enforce = mode is StartEnforcement.ENFORCE
    assert place["state"] == ("passed-over" if enforce else "next")
    assert place["in_line"] is not enforce
    assert bool(world.submissions(new)) is not enforce
    world.action.answer = Pass(choice="landed")
    world.driver.wake()
    world.tick()
    assert world.action.passes == [started, behind if enforce else waiting]
    if enforce:
        # Replacement submissions inherit the visit's start, even after its person leaves.
        [original] = world.submissions(started)
        with flow_unit(hub_store_connections(hub.engine), original) as locked:
            hub.default_adapter(IWriteFlows).close(
                original.submission_id, outcome="superseded", at=hub.clock.now(), transaction=locked
            )
    world.poll_due()
    world.tick()
    latest = world.submissions(started)[-1]
    assert latest.generation == (1 if enforce else 0)
    assert latest.closed == "landed"
    with hub.engine.connect() as conn:
        warnings = conn.scalars(
            hub_scoped(select(s.event_log.c.chunk_id).where(s.event_log.c.kind == "start-unattributed"))
        ).all()
    assert warnings == ([] if enforce else [waiting])
    if enforce:
        seed_membership(hub.engine, tenant, ada.user_id, Role.CONTRIBUTOR, at=hub.clock.now())
        world.driver.wake()
        world.tick()
        assert world.action.passes[-1] == waiting


def test_refusal_and_queue_priority_follow_membership_at_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, auth_mode=AUTH_MODE_OAUTH, enforcement=StartEnforcement.ENFORCE)
    hub, tenant = world.hub, world.tenant
    root = seed_user(hub, username="root", role=Role.ADMIN)
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    seed_runner(hub, "r1")
    hub.client.cookies.set("bz_session", seed_session(hub, ada))
    older = world.at_merge(ref="1")
    lines = world.lines(tenant)
    lines.reconcile(0)
    unresolved, build = world.mint(ref="2")
    world.complete(unresolved, build, repo="acme/unknown")
    hub.client.cookies.set("bz_session", seed_session(hub, root))
    younger = world.at_merge(ref="3")
    members = hub.resolve_hub(TenantMembers)
    held = hub.resolve_hub(IReadTenantGrants).grants_of(tenant, root.user_id)
    actor = in_tenant(principal(root, tenant=None, role=None, hub_admin=False), tenant, held)
    members.change(actor=actor, subject=members.member(ada, tenant=tenant), to_role=None)
    lines.reconcile(0)
    assert world.detail(unresolved)["status"] == "delivering"
    assert not world.submissions(unresolved)
    [candidate] = world.submissions(younger)
    original = FlowLine.is_next

    def restore_after_selection(line: FlowLine, submission: Submission, *, now: datetime) -> bool:
        selected = original(line, submission, now=now)
        if selected and submission == candidate:
            seed_membership(hub.engine, tenant, ada.user_id, Role.CONTRIBUTOR, at=now)
        return selected

    with monkeypatch.context() as patch:
        patch.setattr(FlowLine, "is_next", restore_after_selection)
        assert lines.admit(0, hub.clock.now()) == []
    [turn] = lines.admit(0, hub.clock.now())
    assert turn.submission.chunk_id == older
    lines.reconcile(0)
    assert world.detail(unresolved)["current_node_name"] == "build"


def test_passing_a_visit_between_polls_does_not_judge_it_again(tmp_path: Path) -> None:
    world = World(tmp_path, auth_mode=AUTH_MODE_OAUTH, enforcement=StartEnforcement.ENFORCE)
    hub = world.hub
    ada = seed_user(hub, username="ada", role=Role.ADMIN)
    seed_runner(hub, "r1")
    hub.client.cookies.set("bz_session", seed_session(hub, ada))
    older = world.at_merge(ref="1")
    world.tick()
    younger = world.at_merge(ref="2")
    lines = world.lines(world.tenant)
    lines.reconcile(0)
    assert any(row.live for row in starts(hub, older))
    assert not any(row.live for row in starts(hub, younger))
    with patch.object(StartCheck, "judge", autospec=True, side_effect=StartCheck.judge) as judge:
        [turn] = lines.admit(0, hub.clock.now())
    assert turn.submission.chunk_id == younger
    assert [call.args[1] for call in judge.call_args_list] == [chunk_subject(younger)]
