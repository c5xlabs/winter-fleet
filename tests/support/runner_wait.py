"""Move a held chunk onto a graph requiring agent access."""

from pathlib import Path
from typing import Any

from tests.support.claim_world import SHELL_NEXT, ClaimWorld, running_claim
from tests.support.hub_request_auth import bearer
from tests.support.shell_visit import SHELL_GRAPH, mint
from tests.support.step_grants import ACCESS_FLAGS, ACTING


def moved(tmp_path: Path, shell: str) -> tuple[ClaimWorld, str]:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    hub = world.hub
    chunk, _ = running_claim(world, shell=True, as_person=True, graph=SHELL_GRAPH if shell == "previous" else None)
    world.sign_in("root")
    target = (
        SHELL_NEXT.replace("prompt: Build it.", "acts_on_hub: true\n    prompt: Build it.")
        if shell == "next"
        else ACTING
    )
    if shell == "later":
        target = (
            ACTING.replace("Reviewed, to: done", "Reviewed, to: verify")
            + """
  verify:
    executor: runner
    mode: shell
    checks: []
    judgement:
      choices:
        pass: {description: Checked, to: done}
        fail: {description: Failed, to: escalate}
"""
        )
    graph = mint(hub, target)
    reply = hub.client.post(f"/api/chunks/{chunk}/restart", json={"node": "review", "to_graph": graph})
    assert reply.status_code == 202, reply.text
    return world, chunk


def changed_run_as(tmp_path: Path) -> tuple[ClaimWorld, str, dict[str, Any]]:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    chunk, submission = running_claim(world, shell=False, graph=ACTING, as_person=True, hub_access=True)
    # Run-as is editable only before claim. Lose support while the first visit is live.
    registered = world.hub.client.post(
        "/api/fleet/runners",
        headers=bearer(world.token),
        json={
            "runner_id": "r1",
            "workspace_id": "w1",
            "shell_checks": True,
            "capabilities": [{"harness_id": "claude", "default": True}],
            "features": [],
        },
    )
    assert registered.status_code == 201, registered.text
    return world, chunk, submission
