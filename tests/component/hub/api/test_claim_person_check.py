"""A claim is judged by the person its chunk answers to: one who left the tenant is refused where the hub enforces the
check and logged once a day where it only logs, and a person with no verb left is still a member. What a peek offers and
where a queue holds follow the same check, and a visit already started is not judged again."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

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
    seed_runner,
    seed_session,
    seed_user,
    stamp,
)
from tests.support.step_start_rows import starts
from winter_fleet.auth_core import Role
from winter_fleet.hub.api.auth_session import in_tenant
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.service import principal
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.domain.accountability.start_check import StartEnforcement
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
