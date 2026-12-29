"""A runner may lose eligibility after it has taken a chunk."""

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.hub_request_auth import bearer
from tests.support.runner_wait import changed_run_as, moved
from tests.support.scaffolding import hub_scoped, seed_runner
from tests.support.step_start_rows import starts
from winter_fleet.hub.domain.delivery.reconcile import FlowLineReconciler
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.chunk import RUNNER_CANNOT_SERVE
from winter_fleet.wire.route import CLAIM_INCOMPATIBLE


def test_held_runner_wait_precedes_shell_refusal_without_starting_the_visit(tmp_path: Path) -> None:
    world, chunk = moved(tmp_path, "next")
    hub = world.hub
    headers = bearer(world.token)
    reconciler = hub.resolve(hub.tenant, FlowLineReconciler)
    for features, expected in (
        ([], RUNNER_CANNOT_SERVE),
        (["hub-access"], CLAIM_INCOMPATIBLE),
        ([], RUNNER_CANNOT_SERVE),
    ):
        registered = hub.client.post(
            "/api/fleet/runners",
            headers=headers,
            json={"runner_id": "r1", "workspace_id": "w1", "shell_checks": False, "features": features},
        )
        assert registered.status_code == 201, registered.text
        reconciler.reconcile(0)
        for _ in range(2):
            denied = hub.client.get(f"/api/fleet/chunks/{chunk}/envelope", headers=headers)
            assert denied.status_code == 409 and denied.json()["type"] == expected, denied.text
        detail = hub.client.get(f"/api/chunks/{chunk}").json()
        assert detail["route"] is not None and detail["awaiting_runner"]
        assert not any(row.live for row in starts(hub, chunk))
    restored = hub.client.post(
        "/api/fleet/runners",
        headers=headers,
        json={"runner_id": "r1", "workspace_id": "w1", "shell_checks": True, "features": ["hub-access"]},
    )
    assert restored.status_code == 201, restored.text
    reconciler.reconcile(0)
    assert starts(hub, chunk)[-1].live
    assert not hub.client.get(f"/api/chunks/{chunk}").json()["awaiting_runner"]


@pytest.mark.parametrize("shell", ["neither", "next", "previous", "later"])
def test_runner_wait(tmp_path: Path, shell: str) -> None:
    world, chunk = moved(tmp_path, shell)
    hub = world.hub
    path = f"/api/chunks/{chunk}"
    envelope = f"/api/fleet/chunks/{chunk}/envelope"
    held = shell in ("next", "previous")
    with hub.engine.connect() as conn:
        causes = conn.scalars(hub_scoped(sa.select(s.route_released.c.cause))).all()
    assert causes == ([] if held else ["runner-cannot-serve"])
    denied = hub.client.get(envelope, headers=bearer(world.token))
    assert denied.status_code == 409 and denied.json()["type"] == RUNNER_CANNOT_SERVE, denied.text
    assert not any(row.live for row in starts(hub, chunk))
    detail = hub.client.get(path).json()
    assert (detail["route"] is not None) == held
    for view in (detail, hub.client.get("/api/chunks").json()["chunks"][0]):
        assert view["awaiting_runner"] and view["awaiting_person"] is None
    if shell == "previous":
        world.release(chunk)
    runner, token = ("r1", world.token) if shell == "next" else ("r2", seed_runner(hub, "r2"))
    body = {"runner_id": runner, "workspace_id": "w1", "shell_checks": True}
    registered = hub.client.post(
        "/api/fleet/runners",
        headers=bearer(token),
        json={**body, "features": ["hub-access"], "capabilities": [{"harness_id": "claude", "default": True}]},
    )
    assert registered.status_code == 201, registered.text
    if runner == "r2":
        claim = hub.client.post(
            "/api/fleet/routes", headers=bearer(token), json={**body, "chunk_id": chunk, "environment_ids": ["e"]}
        )
        assert claim.status_code == 201, claim.text
    assert hub.client.get(envelope, headers=bearer(token)).status_code == 200
    assert starts(hub, chunk)[-1].live
    assert not hub.client.get(path).json()["awaiting_runner"]


def test_run_as_change_releases_once_and_replays_completion(tmp_path: Path) -> None:
    world, chunk, submission = changed_run_as(tmp_path)
    hub = world.hub
    path = f"/api/fleet/chunks/{chunk}"
    headers = bearer(world.token)
    assert hub.client.get(f"{path}/envelope", headers=headers).status_code == 200
    reply = hub.client.post(f"{path}/completions", json=submission, headers=headers)
    assert reply.json()["outcome"] == "migrated", reply.text
    assert reply.json().get("next_envelope") is None
    assert hub.client.post(f"{path}/completions", json=submission, headers=headers).json() == reply.json()
    with hub.engine.connect() as conn:
        transition = conn.scalar(hub_scoped(sa.select(s.transitions.c.transition_id)))
        releases = conn.execute(hub_scoped(sa.select(s.route_released.c.cause, s.route_released.c.reason))).all()
    assert releases == [("runner-cannot-serve", transition)]
