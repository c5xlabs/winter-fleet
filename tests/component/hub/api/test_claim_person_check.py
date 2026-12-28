"""A claim is judged by the person its chunk answers to: one who left the tenant is refused where the hub enforces the
check and logged once a day where it only logs, and a person with no verb left is still a member. What a peek offers and
where a queue holds follow the same check, and a visit already started is not judged again."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from tests.support.hub_command_graphs import ALWAYS_PENDING_GRAPH_YAML
from tests.support.hub_request_auth import bearer
from tests.support.reach_seeds import seed_role
from tests.support.registry_overrides import owned_ref
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    default_tenant,
    hub_scoped,
    ingest,
    report_lease,
    seed_membership,
    seed_runner,
    seed_session,
    seed_user,
    stamp,
)
from tests.support.shell_visit import SHELL_GRAPH
from tests.support.step_start_rows import starts
from winter_fleet.auth_core import Role
from winter_fleet.foundation.check_report import Report
from winter_fleet.hub.api.auth_session import in_tenant
from winter_fleet.hub.auth.facts import AuthFactsService
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.service import principal
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
from winter_fleet.hub.domain.delivery.reconcile import FlowLineReconciler
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.route import CLAIM_DEPENDENCY

_CAPABILITIES = [{"harness_id": "claude", "default": True}]


class _World:
    """A hub built to log or to enforce the check, an administrator, and ``ada``, whose chunks these are."""

    def __init__(self, tmp_path: Path, enforcement: StartEnforcement | None) -> None:
        self.hub = hub = build_hub(
            tmp_path,
            auth_mode=AUTH_MODE_OAUTH,
            overrides=None
            if enforcement is None
            else lambda registry, overrides: overrides.replace_value(
                owned_ref(registry, StartEnforcement), enforcement
            ),
        )
        self.root = seed_user(hub, username="root", role=Role.ADMIN)
        self.ada = seed_user(hub, username="ada", role=Role.CONTRIBUTOR)
        self.token = seed_runner(hub, "r1")
        self.sign_in("ada")

    def sign_in(self, name: str) -> None:
        user = self.ada if name == "ada" else self.root
        self.hub.client.cookies.set("bz_session", seed_session(self.hub, user))

    def ada_leaves(self) -> None:
        tenant, members = default_tenant(self.hub.engine), self.hub.resolve_hub(TenantMembers)
        held = self.hub.resolve_hub(IReadTenantGrants).grants_of(tenant, self.root.user_id)
        acting = in_tenant(principal(self.root, tenant=None, role=None, hub_admin=False), tenant, held)
        members.change(actor=acting, subject=members.member(self.ada, tenant=tenant), to_role=None)
        self.sign_in("root")

    def ada_loses_every_verb(self) -> None:
        """Every grant of ``ada``'s replaced by a role holding none, her membership standing."""
        role = seed_role(self.hub, [])
        fact = {"holder_kind": "user", "holder_id": self.ada.user_id, "project_id": None, "role_id": role}
        with self.hub.engine.begin() as conn:
            row = stamp(s.grant_facts, **fact, set_at=self.hub.clock.now(), set_by="test")
            conn.execute(hub_scoped(sa.insert(s.grant_facts).values(row)))
        self.sign_in("root")

    def chunk(self, ref: str) -> str:
        return ingest(self.hub, [{"source": "default", "ref": ref}])

    def claim(self, chunk_id: str) -> Any:
        body = {"chunk_id": chunk_id, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"]}
        return self.hub.client.post("/api/fleet/routes", json=body)

    def release(self, chunk_id: str) -> None:
        response = self.hub.client.post(f"/api/chunks/{chunk_id}/detach")
        assert response.status_code < 300, response.text

    def warnings(self) -> list[tuple[str, str]]:
        """The chunk and severity of every ``start-unattributed`` row, oldest first."""
        t = s.event_log
        with self.hub.engine.connect() as conn:
            rows = conn.execute(hub_scoped(sa.select(t).where(t.c.kind == "start-unattributed").order_by(t.c.id))).all()
        assert all(self.ada.user_id not in row.message for row in rows)
        return [(row.chunk_id, row.severity) for row in rows]

    def matched(self, **request: Any) -> list[str]:
        response = self.hub.client.post(
            "/api/fleet/queue/peek", json={"capabilities": _CAPABILITIES, **request}, headers=bearer(self.token)
        )
        assert response.status_code == 200, response.text
        return [entry["chunk_id"] for entry in response.json()["entries"]]

    def legacy(self) -> list[str]:
        return [entry["chunk_id"] for entry in self.hub.client.get("/api/fleet/queue/peek").json()["entries"]]

    def next_claim(self) -> dict[str, Any]:
        response = self.hub.client.get("/api/runners/r1/next-claim")
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def enforcing(tmp_path: Path) -> _World:
    return _World(tmp_path, StartEnforcement.ENFORCE)


@pytest.fixture
def logging(tmp_path: Path) -> _World:
    """The hub as it is composed, which only logs."""
    return _World(tmp_path, None)


def test_enforced_a_claim_for_a_person_who_left_is_refused_as_a_wait(enforcing: _World) -> None:
    chunk = enforcing.chunk("1")
    enforcing.ada_leaves()

    refused = enforcing.claim(chunk)

    assert refused.status_code == 409, refused.text
    assert refused.json()["type"] == CLAIM_DEPENDENCY
    assert enforcing.ada.user_id not in refused.text
    assert starts(enforcing.hub, chunk) == []
    assert enforcing.hub.client.get(f"/api/chunks/{chunk}").json()["route"] is None
    assert enforcing.warnings() == []


def test_enforced_a_person_who_lost_every_verb_still_starts_work(enforcing: _World) -> None:
    chunk = enforcing.chunk("1")
    enforcing.ada_loses_every_verb()

    assert enforcing.claim(chunk).status_code == 201
    assert [start.user_id for start in starts(enforcing.hub, chunk)] == [enforcing.ada.user_id]


def test_logging_admits_both_and_warns_once_a_day_for_the_one_who_left(logging: _World) -> None:
    left, kept = logging.chunk("1"), logging.chunk("2")
    logging.ada_loses_every_verb()
    assert logging.claim(kept).status_code == 201
    assert logging.warnings() == []
    logging.ada_leaves()

    for _ in range(3):
        assert logging.claim(left).status_code == 201
        logging.release(left)
    assert logging.warnings() == [(left, "warning")]
    assert {start.user_id for start in starts(logging.hub, left)} == {logging.ada.user_id}

    logging.hub.clock.advance(timedelta(days=1))
    assert logging.claim(left).status_code == 201
    assert logging.warnings() == [(left, "warning")] * 2


def test_a_visit_with_a_live_start_is_not_judged_again(enforcing: _World) -> None:
    chunk = enforcing.chunk("1")
    assert enforcing.claim(chunk).status_code == 201
    report_lease(enforcing.hub, chunk, epoch=1, seq=1)
    begun = starts(enforcing.hub, chunk)
    # The release's row alone, so the visit stays live as it does for a chunk an older hub let go.
    with enforcing.hub.engine.begin() as conn:
        seq = conn.execute(hub_scoped(sa.select(s.route_created.c.seq).where(s.route_created.c.chunk_id == chunk)))
        released = {"chunk_id": chunk, "seq": seq.scalar_one() + 1, "released_at": enforcing.hub.clock.now()}
        row = stamp(s.route_released, **released)
        conn.execute(hub_scoped(sa.insert(s.route_released).values(row)))
    enforcing.ada_leaves()

    assert enforcing.claim(chunk).status_code == 201
    assert starts(enforcing.hub, chunk) == begun


def test_enforced_no_peek_offers_the_chunk_and_it_holds_no_place(enforcing: _World) -> None:
    waiting = enforcing.chunk("1")
    enforcing.sign_in("root")
    behind = enforcing.chunk("2")
    assert enforcing.legacy() == [waiting, behind]
    assert enforcing.matched() == [waiting]
    enforcing.ada_leaves()

    assert enforcing.legacy() == [behind]
    assert enforcing.matched() == [behind]
    assert enforcing.matched(policy="hold") == [behind]
    next_claim = enforcing.next_claim()
    assert next_claim["next"]["chunk_id"] == behind
    assert next_claim["if_holding"]["chunk_id"] == behind
    assert next_claim["held_at"] == []


def test_logging_offers_the_chunk_as_before(logging: _World) -> None:
    chunk = logging.chunk("1")
    logging.ada_leaves()

    assert logging.legacy() == [chunk]
    assert logging.matched(policy="hold") == [chunk]
    assert logging.next_claim()["next"]["chunk_id"] == chunk


def test_with_sign_in_off_an_enforcing_hub_refuses_nothing(tmp_path: Path) -> None:
    hub: HubHarness = build_hub(
        tmp_path,
        overrides=lambda registry, overrides: overrides.replace_value(
            owned_ref(registry, StartEnforcement), StartEnforcement.ENFORCE
        ),
    )
    chunk = ingest(hub, [{"source": "default", "ref": "1"}])
    body = {"chunk_id": chunk, "runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"]}

    assert [e["chunk_id"] for e in hub.client.get("/api/fleet/queue/peek").json()["entries"]] == [chunk]
    assert hub.client.post("/api/fleet/routes", json=body).status_code == 201


_NEXT = """
name: default
entry: build
nodes:
  build:
    executor: runner
    prompt: Build it.
    judgement:
      prompt: Check the build.
      choices:
        pass: {description: Built, to: review}
  review:
    executor: runner
    prompt: Review it.
    judgement:
      prompt: Check the review.
      choices:
        pass: {description: Reviewed, to: done}
"""
_SHELL_NEXT = (
    _NEXT.split("    prompt: Review it.")[0]
    + """
    mode: shell
    checks: []
    judgement:
      choices:
        pass: {description: Checked, to: done}
        fail: {description: Failed, to: escalate}
"""
)


def _running(world: _World, *, shell: bool, graph: str | None = None) -> tuple[str, dict[str, Any]]:
    hub = world.hub
    world.sign_in("root")
    minted = hub.client.post("/api/graphs", json={"definition_yaml": graph or (_SHELL_NEXT if shell else _NEXT)})
    assert minted.status_code == 201, minted.text
    world.sign_in("ada")
    chunk = world.chunk("1")
    body = {"runner_id": "r1", "workspace_id": "w1", "shell_checks": True}
    registered = hub.client.post(
        "/api/fleet/runners", json={**body, "capabilities": _CAPABILITIES}, headers=bearer(world.token)
    )
    assert registered.status_code == 201, registered.text
    response = hub.client.post(
        "/api/fleet/routes", json={**body, "chunk_id": chunk, "environment_ids": ["e"]}, headers=bearer(world.token)
    )
    assert response.status_code == 201, response.text
    claim = response.json()
    payload = {"chunk_id": chunk, "epoch": 1, "lease_id": "lease-1", "route_token": claim["route_token"]}
    ack = hub.client.post(
        "/api/fleet/events",
        json={"runner_id": "r1", "facts": [{"seq": 1, "kind": "lease.minted", "payload": payload}]},
        headers=bearer(world.token),
    )
    assert ack.json()["applied"] == [1], ack.text
    hub.clock.advance(timedelta(seconds=1))
    return chunk, {
        "runner_id": "r1",
        "epoch": 1,
        "lease_id": "lease-1",
        "choice": "pass",
        "from_node_id": claim["envelope"]["node"]["node_id"],
        "artifacts": [],
        "route_token": claim["route_token"],
    }


@pytest.mark.parametrize("shell", [False, True])
def test_transition_waits_for_person_and_replays_the_original_reply(enforcing: _World, shell: bool) -> None:
    hub = enforcing.hub
    chunk, submission = _running(enforcing, shell=shell)
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(enforcing.token)
    enforcing.ada_leaves()
    assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
    reply = hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.status_code == 200, reply.text
    assert reply.json()["outcome"] == ("next" if shell else "migrated"), reply.text
    assert reply.json().get("next_envelope") is None
    assert [row.live for row in starts(hub, chunk)] == [False]
    with hub.engine.connect() as conn:
        transition = conn.execute(hub_scoped(sa.select(s.transitions.c.transition_id))).scalar_one()
        releases = conn.execute(hub_scoped(sa.select(s.route_released.c.cause, s.route_released.c.reason))).all()
    assert releases == ([] if shell else [("person-left", transition)])
    if shell:
        denied = hub.client.get(f"{path}/envelope", headers=headers)
        assert denied.status_code == 409 and denied.json()["type"] == "urn:blizzard:problem:person-left"
    hub.clock.advance(timedelta(seconds=1))
    seed_membership(hub.engine, hub.tenant, enforcing.ada.user_id, Role.CONTRIBUTOR, at=hub.clock.now())
    if shell:
        assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
        hub.resolve(hub.tenant, FlowLineReconciler).reconcile(0)
        assert [row.live for row in starts(hub, chunk)] == [False, True]
        assert starts(hub, chunk)[-1].user_id == enforcing.ada.user_id
    replay = hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert replay.json() == reply.json()


def test_logging_starts_the_next_step_and_warns(logging: _World) -> None:
    chunk, submission = _running(logging, shell=False)
    logging.ada_leaves()
    path = f"/api/fleet/chunks/{chunk}"
    reply = logging.hub.client.post(f"{path}/completions", json=submission, headers=bearer(logging.token))
    assert reply.json()["next_envelope"]["node"]["node_name"] == "review"
    assert starts(logging.hub, chunk)[-1].user_id == logging.ada.user_id
    assert len(logging.warnings()) == 1


@pytest.mark.parametrize("shell", [False, True])
@pytest.mark.parametrize("move", ["restart", "success", "failure"])
def test_a_hub_move_judges_the_runner_visit(enforcing: _World, shell: bool, move: str) -> None:
    hub = enforcing.hub
    graph = _SHELL_NEXT if shell else _NEXT
    if move != "restart":
        merge = ALWAYS_PENDING_GRAPH_YAML.split("  merge:\n")[1].replace("[pending]", f"[pending, {move}]")
        merge = merge.replace("to: done", "to: review").replace("to: build", "to: review")
        graph = graph.replace("to: review", "to: merge") + "  merge:\n" + merge
    chunk, submission = _running(enforcing, shell=shell, graph=graph)
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(enforcing.token)
    if move != "restart":
        reply = hub.client.post(f"{path}/completions", json=submission, headers=headers)
        assert reply.json()["outcome"] == "hub_node_taken", reply.text
        hub.take_turns()
        assert starts(hub, chunk)[-1].live
    enforcing.ada_leaves()
    hub.clock.advance(timedelta(seconds=31))
    if move == "restart":
        response = hub.client.post(f"/api/chunks/{chunk}/restart", json={"node": "review"})
        assert response.status_code == 202, response.text
    else:
        hub.take_turns()
    assert not any(row.live for row in starts(hub, chunk))
    with hub.engine.connect() as conn:
        releases = conn.execute(hub_scoped(sa.select(s.route_released.c.cause))).scalars().all()
    assert releases == ([] if shell else ["person-left"])
    if shell:
        assert hub.client.get(f"{path}/envelope", headers=headers).json()["type"] == "urn:blizzard:problem:person-left"


def test_leaving_a_shell_step_holds_the_files_for_a_non_shell_step(enforcing: _World) -> None:
    graph = SHELL_GRAPH.replace("to: done", "to: review") + "  review:\n" + _NEXT.split("  review:\n")[1]
    chunk, submission = _running(enforcing, shell=True, graph=graph)
    enforcing.ada_leaves()
    submission["artifacts"] = [
        {"kind": "asset", "name": "check-report", "content": Report.from_results([]).model_dump_json()}
    ]
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(enforcing.token)
    reply = enforcing.hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.json()["outcome"] == "next", reply.text
    assert reply.json()["next_envelope"] is None
    assert enforcing.hub.client.get(f"{path}/envelope", headers=headers).status_code == 409


def _remove_paused(world: _World, chunk: str) -> None:
    world.sign_in("root")
    client = world.hub.client
    assert client.post(f"/api/chunks/{chunk}/pause", json={}).is_success
    world.hub.clock.advance(timedelta(seconds=1))
    removed = client.delete(f"/api/members/{world.ada.user_id}")
    assert removed.is_success, removed.text
    assert client.post(f"/api/chunks/{chunk}/resume", json={}).is_success


def test_replay_withholds_a_withdrawn_shell_destination(enforcing: _World) -> None:
    chunk, submission = _running(enforcing, shell=True)
    client = enforcing.hub.client
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(enforcing.token)
    reply = client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.json()["next_envelope"] is not None
    _remove_paused(enforcing, chunk)
    assert client.get(f"{path}/envelope", headers=headers).status_code == 409
    replay = client.post(f"{path}/completions", json=submission, headers=headers)
    assert replay.json()["outcome"] == "next"
    assert replay.json()["next_envelope"] is None


def test_recovery_get_records_a_missing_entry_start_for_a_member(enforcing: _World) -> None:
    hub = enforcing.hub
    chunk = enforcing.chunk("1")
    assert enforcing.claim(chunk).status_code == 201
    original = starts(hub, chunk)
    with hub.engine.begin() as conn:
        conn.execute(hub_scoped(sa.delete(s.step_starts).where(s.step_starts.c.chunk_id == chunk)))
    response = hub.client.get(f"/api/fleet/chunks/{chunk}/envelope", headers=bearer(enforcing.token))
    assert response.status_code == 200, response.text
    assert starts(hub, chunk) == original


def test_get_starts_held_shell_before_lease_and_second_removal(enforcing: _World) -> None:
    hub = enforcing.hub
    chunk, submission = _running(enforcing, shell=True)
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(enforcing.token)
    enforcing.ada_leaves()
    reply = hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.json()["next_envelope"] is None
    hub.clock.advance(timedelta(seconds=1))
    seed_membership(hub.engine, hub.tenant, enforcing.ada.user_id, Role.CONTRIBUTOR, at=hub.clock.now())
    assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
    assert [row.live for row in starts(hub, chunk)] == [False, True]
    payload = {"chunk_id": chunk, "epoch": 2, "lease_id": "lease-2", "route_token": submission["route_token"]}
    ack = hub.client.post(
        "/api/fleet/events",
        json={"runner_id": "r1", "facts": [{"seq": 2, "kind": "lease.minted", "payload": payload}]},
        headers=headers,
    )
    assert ack.json()["applied"] == [2], ack.text
    enforcing.ada_leaves()
    hub.resolve(hub.tenant, FlowLineReconciler).reconcile(0)
    assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
    assert hub.client.post(f"{path}/completions", json=submission, headers=headers).json() == reply.json()


def test_removal_withdraws_paused_unleased_start(enforcing: _World) -> None:
    chunk = enforcing.chunk("1")
    assert enforcing.claim(chunk).status_code == 201
    _remove_paused(enforcing, chunk)
    reply = enforcing.hub.client.get(f"/api/fleet/chunks/{chunk}/envelope", headers=bearer(enforcing.token))
    assert reply.status_code == 409
    assert reply.json()["type"] == "urn:blizzard:problem:person-left"
    assert [row.live for row in starts(enforcing.hub, chunk)] == [False]

    hub = enforcing.hub
    hub.clock.advance(timedelta(seconds=1))
    seed_membership(hub.engine, hub.tenant, enforcing.ada.user_id, Role.CONTRIBUTOR, at=hub.clock.now())
    hub.resolve(hub.tenant, FlowLineReconciler).reconcile(0)
    withdrawn, fresh = starts(hub, chunk)
    assert not withdrawn.live and fresh.live
    assert fresh.entered_by == withdrawn.entered_by
    assert fresh.user_id == enforcing.ada.user_id


@pytest.mark.parametrize("offset", [-1, 0, 1, 2, None])
def test_only_a_mint_during_the_withdrawn_start_restores_it(enforcing: _World, offset: int | None) -> None:
    hub = enforcing.hub
    chunk = enforcing.chunk("1")
    claim = enforcing.claim(chunk).json()
    began = hub.clock.now()
    with hub.engine.connect() as conn:
        original = conn.execute(hub_scoped(sa.select(s.step_starts.c.start_id))).scalar_one()
    _remove_paused(enforcing, chunk)
    hub.clock.advance(timedelta(seconds=2))
    payload: dict[str, object] = {
        "chunk_id": chunk,
        "epoch": 1,
        "lease_id": "lease-1",
        "route_token": claim["route_token"],
    }
    if offset is not None:
        payload["minted_at"] = (began + timedelta(seconds=offset)).isoformat()
    headers = bearer(enforcing.token)
    ack = hub.client.post(
        "/api/fleet/events",
        json={"runner_id": "r1", "facts": [{"seq": 1, "kind": "lease.minted", "payload": payload}]},
        headers=headers,
    )
    assert ack.json()["applied"] == [1], ack.text
    restored = offset == 0
    assert [row.live for row in starts(hub, chunk)] == [restored]
    with hub.engine.connect() as conn:
        assert conn.execute(hub_scoped(sa.select(s.step_starts.c.start_id))).scalar_one() == original
    reply = hub.client.get(f"/api/fleet/chunks/{chunk}/envelope", headers=headers)
    assert reply.status_code == (200 if restored else 409)


def test_paused_start_with_reported_lease_survives_removal(enforcing: _World) -> None:
    chunk = enforcing.chunk("1")
    assert enforcing.claim(chunk).status_code == 201
    report_lease(enforcing.hub, chunk, epoch=1, seq=1)
    _remove_paused(enforcing, chunk)
    assert [row.live for row in starts(enforcing.hub, chunk)] == [True]


def test_logging_keeps_a_paused_start(logging: _World) -> None:
    chunk = logging.chunk("1")
    assert logging.claim(chunk).status_code == 201
    _remove_paused(logging, chunk)
    assert [row.live for row in starts(logging.hub, chunk)] == [True]


def test_failed_removal_rolls_back_withdrawal(enforcing: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = enforcing.hub
    chunk = enforcing.chunk("1")
    assert enforcing.claim(chunk).status_code == 201
    enforcing.sign_in("root")
    assert hub.client.post(f"/api/chunks/{chunk}/pause", json={}).is_success

    def fail_after_withdrawal(*args: object, **kwargs: object) -> None:
        raise RuntimeError("auth fact failed")

    monkeypatch.setattr(AuthFactsService, "user_role_changed", fail_after_withdrawal)
    with pytest.raises(RuntimeError, match="auth fact failed"):
        enforcing.ada_leaves()
    assert hub.resolve_hub(TenantMembers).member(enforcing.ada, tenant=hub.tenant).role is Role.CONTRIBUTOR
    assert [row.live for row in starts(hub, chunk)] == [True]
