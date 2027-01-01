"""Kill the hub after a committed handover batch and retry the same request against its store."""

from __future__ import annotations

import multiprocessing
import signal
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.scaffolding import build_hub, hub_scoped, ingest, seed_session, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.foundation.crash import ENV_CRASH_FENCE, ENV_CRASH_POINT
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.store import schema as s


def _interrupt(root: Path, session: str, body: dict[str, str]) -> None:
    hub = build_hub(root, auth_mode=AUTH_MODE_OAUTH)
    hub.client.cookies.set("bz_session", session)
    response = hub.client.post("/api/handovers", json=body)
    raise AssertionError(f"missed batch boundary: {response.status_code} {response.text}")


def interrupt_handover(tmp_path: Path, point: str, batch: int) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)
    giver = seed_user(hub, username="giver", role=Role.ADMIN)
    taker = seed_user(hub, username="taker", role=Role.ADMIN)
    hub.client.cookies.set("bz_session", seed_session(hub, giver))
    chunks = {ingest(hub, [{"source": "default", "ref": str(i)}], promote=False) for i in range(1, 202)}
    session = seed_session(hub, taker)
    body = {"from_user_id": giver.user_id, "to_user_id": taker.user_id}
    hub.engine.dispose()

    # Each armed restart dies at the next nonempty batch; only the last retry runs unarmed.
    for _ in range(batch):
        child = multiprocessing.get_context("spawn").Process(target=_interrupt, args=(tmp_path, session, body))
        with pytest.MonkeyPatch.context() as env:
            env.setenv(ENV_CRASH_POINT, point)
            env.setenv(ENV_CRASH_FENCE, "1")
            child.start()
        child.join(60)
        if child.is_alive():
            child.kill()
            child.join()
            pytest.fail("handover never reached its batch boundary")
        assert child.exitcode == -signal.SIGKILL

    restarted = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)
    restarted.client.cookies.set("bz_session", session)
    remaining = {"chunks": 1 if batch == 1 else 0, "cadences": 0, "sentinels": 0}
    path = f"/api/members/{giver.user_id}/work"
    assert restarted.client.get(path).json() == remaining
    retry = restarted.client.post("/api/handovers", json=body)
    assert retry.status_code == 200, retry.text
    assert retry.json() == remaining
    assert restarted.client.get(path).json() == {"chunks": 0, "cadences": 0, "sentinels": 0}
    facts = s.accountable_facts.c
    query = sa.select(facts.subject_id, facts.user_id).where(facts.cause == "handed-over")
    with restarted.engine.connect() as conn:
        moved = conn.execute(hub_scoped(query)).all()
    assert len(moved) == len(chunks)
    assert set(moved) == {(chunk, taker.user_id) for chunk in chunks}
