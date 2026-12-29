"""A ready chunk whose runner can act on the hub, before run-as has a public write path."""

from pathlib import Path

import sqlalchemy as sa

from tests.support.claim_world import NEXT, ClaimWorld
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.scaffolding import hub_scoped
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.store import schema as s

ACCESS_FLAGS = resolve_flags(FLAG_REGISTRY, "hub", {"agent-access": True, "project-access": True}).flags
ACTING = NEXT.replace("executor: runner", "executor: runner\n    acts_on_hub: true")


def ready(tmp_path: Path, *, graph: str = ACTING, run_as: str = "person") -> tuple[ClaimWorld, str]:
    world = ClaimWorld(tmp_path, None, flags=ACCESS_FLAGS)
    world.sign_in("root")
    minted = world.hub.client.post("/api/graphs", json={"definition_yaml": graph})
    assert minted.status_code == 201, minted.text
    world.sign_in("ada")
    chunk = world.chunk("1")
    runners = s.runner_registrations
    with world.hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(
                sa.update(s.chunks).where(s.chunks.c.chunk_id == chunk).values(run_as=run_as, run_as_identity_id=None)
            )
        )
        conn.execute(
            hub_scoped(sa.update(runners).where(runners.c.runner_id == "r1").values(features='["hub-access"]'))
        )
    return world, chunk
