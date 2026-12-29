"""Kill a claiming hub after its visit insert and before its grant insert."""

import multiprocessing
import os
import signal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import event

from tests.crash.support import CrashEnv
from tests.support.scaffolding import build_hub, hub_scoped, seed_session
from tests.support.step_grants import ACCESS_FLAGS, ready
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.store import schema as s

pytestmark = pytest.mark.crash_sweep


def _interrupt(root: Path, session: str, body: dict[str, object]) -> None:
    hub = build_hub(root, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    hub.client.cookies.set("bz_session", session)

    @event.listens_for(hub.engine, "before_execute")
    def kill_before_grant(conn: sa.Connection, statement: Any, *_: object) -> None:
        if isinstance(statement, sa.Insert) and statement.table.name == s.step_grants.name:
            assert conn.execute(hub_scoped(sa.select(s.step_starts.c.start_id))).one()
            os.kill(os.getpid(), signal.SIGKILL)

    response = hub.client.post("/api/fleet/routes", json=body)
    raise AssertionError(f"missed grant boundary: {response.status_code} {response.text}")


def test_kill9_between_start_and_grant(crash_env: CrashEnv, tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    session = seed_session(world.hub, world.ada)
    body = {"runner_id": "r1", "workspace_id": "w1", "environment_ids": ["e"], "chunk_id": chunk}
    world.hub.engine.dispose()
    child = multiprocessing.get_context("spawn").Process(target=_interrupt, args=(tmp_path, session, body))
    child.start()
    child.join(60)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail("claim never reached the grant insert")
    assert child.exitcode == -signal.SIGKILL

    visits, grants = s.step_starts, s.step_grants
    with world.hub.engine.connect() as conn:
        for table in (visits, grants):
            assert conn.execute(hub_scoped(sa.select(table))).first() is None
    restarted = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, flags=ACCESS_FLAGS)
    restarted.client.cookies.set("bz_session", session)
    retry = restarted.client.post("/api/fleet/routes", json=body)
    assert retry.status_code == 201, retry.text
    with restarted.engine.connect() as conn:
        start_id, ended = conn.execute(hub_scoped(sa.select(visits.c.start_id, visits.c.ended_at))).one()
        assert ended is None
        assert conn.execute(hub_scoped(sa.select(grants.c.start_id, grants.c.user_id))).one() == (
            start_id,
            world.ada.user_id,
        )
