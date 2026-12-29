"""The runner proves possession of the live route on both step-token operations."""

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.claim_world import ClaimWorld
from tests.support.hub_request_auth import bearer
from tests.support.scaffolding import capture_statements, default_tenant, hub_scoped, seed_runner
from tests.support.step_grants import ready
from winter_fleet.hub.store import schema as s
from winter_fleet.wire.chunk import PERSON_LEFT
from winter_fleet.wire.flags import FLAG_OFF
from winter_fleet.wire.hub_access import NO_HUB_ACCESS, ROUTE_LOST


def _claim(world: ClaimWorld, chunk: str) -> tuple[str, dict[str, str]]:
    claim = world.claim(chunk)
    assert claim.status_code == 201, claim.text
    return f"/api/fleet/chunks/{chunk}/hub-access", {"route_token": claim.json()["route_token"]}


def test_issue_and_renew_bound_route_history(tmp_path: Path) -> None:
    world, chunk = ready(tmp_path)
    path, body = _claim(world, chunk)
    hub = world.hub
    for _ in range(4):
        rotated = hub.client.post(f"/api/fleet/chunks/{chunk}/route-token")
        assert rotated.status_code == 200, rotated.text
        body = {"route_token": rotated.json()["route_token"]}

    for suffix in ("", "/renewals"):
        with capture_statements(hub.engine) as statements:
            response = hub.client.post(path + suffix, json=body)
        assert response.status_code == 200, response.text
        reads = [" ".join(sql.split()) for sql, _ in statements]
        for table in (s.route_created, s.route_released, s.route_token_minted):
            queries = [sql for sql in reads if f"FROM {table.name} " in sql]
            assert queries and all(" LIMIT " in sql for sql in queries), queries


def test_issue_renew_after_lapse_and_replace(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    world, chunk = ready(tmp_path)
    hub = world.hub
    path, body = _claim(world, chunk)
    early = hub.client.post(path + "/renewals", json=body)
    assert (early.status_code, early.json()["type"]) == (404, NO_HUB_ACCESS)
    issued = hub.client.post(path, json=body)
    assert issued.status_code == 200, issued.text
    reply = issued.json()
    token = reply["token"]
    assert re.fullmatch(r"wfw_[a-zA-Z0-9]{49}", token)
    assert reply["tenant_id"] == default_tenant(hub.engine)
    assert reply["hub_url"] == str(issued.request.url).removesuffix(path)
    assert datetime.fromisoformat(reply["expires_at"]) == hub.clock.now() + timedelta(minutes=15)
    hub.clock.advance(timedelta(minutes=16))
    renewed = hub.client.post(path + "/renewals", json=body)
    assert renewed.status_code == 200, renewed.text
    assert set(renewed.json()) == {"expires_at"}
    expiry = datetime.fromisoformat(renewed.json()["expires_at"])
    assert expiry == hub.clock.now() + timedelta(minutes=15)
    assert hub.client.get("/api/projects", headers=bearer(token)).status_code == 200
    hub.clock.advance(timedelta(seconds=1))
    replacement = hub.client.post(path, json=body).json()["token"]
    assert replacement != token
    assert hub.client.get("/api/projects", headers=bearer(token)).status_code == 401
    assert hub.client.get("/api/projects", headers=bearer(replacement)).status_code == 200
    with hub.engine.connect() as conn:
        old, new = conn.execute(hub_scoped(sa.select(s.step_tokens).order_by(s.step_tokens.c.issued_at))).all()
    assert old.expires_at == expiry
    assert old.ended_at == hub.clock.now()
    assert new.ended_at is None
    assert hub.app is not None
    assert not re.search(r"wfw_[a-zA-Z0-9]{49}", repr(hub.app.openapi()))
    for secret in (token, replacement):
        assert secret not in repr((old, new))
        assert secret not in caplog.text


@pytest.mark.parametrize("suffix", ["", "/renewals"])
def test_access_requires_both_runner_and_current_route(tmp_path: Path, suffix: str) -> None:
    world, chunk = ready(tmp_path)
    path, body = _claim(world, chunk)
    client = world.hub.client
    assert client.post(path, json=body).status_code == 200
    other = seed_runner(world.hub, "r2")
    wrong_runner = client.post(path + suffix, json=body, headers=bearer(other))
    assert (wrong_runner.status_code, wrong_runner.json()["type"]) == (409, ROUTE_LOST)
    rotated = client.post(f"/api/fleet/chunks/{chunk}/route-token")
    assert rotated.status_code == 200, rotated.text
    stale = client.post(path + suffix, json=body)
    assert (stale.status_code, stale.json()["type"]) == (409, ROUTE_LOST)
    body = {"route_token": rotated.json()["route_token"]}
    assert client.post(path + suffix, json=body).status_code == 200
    world.sign_in("root")
    world.release(chunk)
    released = client.post(path + suffix, json=body)
    assert (released.status_code, released.json()["type"]) == (409, ROUTE_LOST)


@pytest.mark.parametrize("suffix", ["", "/renewals"])
def test_access_requires_live_visit(tmp_path: Path, suffix: str) -> None:
    world, chunk = ready(tmp_path)
    path, body = _claim(world, chunk)
    hub = world.hub
    assert hub.client.post(path, json=body).status_code == 200
    with hub.engine.begin() as conn:
        conn.execute(hub_scoped(s.step_starts.update().values(ended_at=hub.clock.now())))
    ended = hub.client.post(path + suffix, json=body)
    assert (ended.status_code, ended.json()["type"]) == (409, PERSON_LEFT)


@pytest.mark.parametrize("suffix", ["", "/renewals"])
def test_builder_has_no_access(tmp_path: Path, suffix: str) -> None:
    world, chunk = ready(tmp_path, run_as="builder")
    path, body = _claim(world, chunk)
    refused = world.hub.client.post(path + suffix, json=body)
    assert (refused.status_code, refused.json()["type"]) == (404, NO_HUB_ACCESS)


@pytest.mark.parametrize("suffix", ["", "/renewals"])
def test_access_flag_off(tmp_path: Path, suffix: str) -> None:
    world = ClaimWorld(tmp_path, None)
    path, body = _claim(world, world.chunk("1"))
    refused = world.hub.client.post(path + suffix, json=body)
    assert refused.status_code == 404, refused.text
    assert (refused.json()["type"], refused.json()["flag"]) == (FLAG_OFF, "agent-access")
