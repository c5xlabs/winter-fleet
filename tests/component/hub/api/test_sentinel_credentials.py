"""Defining a sentinel with an access key and from a step: whom the act names, and what bounds the caller."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.support.agent_visit import agent_visit
from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role, seed_role
from tests.support.scaffolding import HubHarness, hub_scoped, seed_grant
from tests.support.sentinel_world import SENTINELS, SentinelWorld, definition
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.grants import VerbLacked
from winter_fleet.hub.auth.keys import AccessKey, ActsAs, AsIdentity, AsPerson
from winter_fleet.hub.auth.reach import EVERY_VERB, TENANT, Principal
from winter_fleet.hub.domain.sentinels.service import SentinelAuthoring
from winter_fleet.hub.store import schema


def _act(hub: HubHarness) -> tuple[str, str, str | None]:
    """The one ``sentinel.create`` act: whose it is, how they came, and the identity they acted as."""
    acts = schema.acts.c
    with hub.engine.connect() as conn:
        rows = conn.execute(
            hub_scoped(sa.select(acts.user_id, acts.via, acts.identity_id).where(acts.kind == "sentinel.create"))
        ).all()
    [row] = rows
    return row.user_id, row.via, row.identity_id


def _key(world: SentinelWorld, acts_as: ActsAs) -> AccessKey:
    now = world.hub.clock.now()
    return AccessKey("key_test", world.ada.user_id, "box", "abcd", acts_as, now, now + timedelta(days=1), None)


@pytest.mark.parametrize("as_identity", [True, False], ids=["identity", "role"])
def test_what_a_key_gives_is_read_again_when_the_change_is_made(tmp_path: Path, as_identity: bool) -> None:
    """The principal claims every verb, as one admitted before its key's identity or role was narrowed does."""
    world = SentinelWorld(tmp_path)
    world.identity()
    editor = [Permission.FLEET_VIEW, Permission.SENTINEL_EDIT]
    narrow, full = seed_role(world.hub, editor), builtin_role(world.hub, Role.ADMIN)

    def define(role: str) -> None:
        grant = AsIdentity(world.identity(f"as-{role}", role_id=role)) if as_identity else AsPerson(role, TENANT)
        caller = Principal(world.ada.user_id, _key(world, grant), None, EVERY_VERB, frozenset())
        world.hub.default_adapter(SentinelAuthoring).define(definition(), by=caller)

    with pytest.raises(VerbLacked):
        define(narrow)
    assert world.get().json() == []
    define(full)
    assert [each["name"] for each in world.get().json()] == ["gardener"]


def test_a_step_defines_within_the_grant_it_started_with(tmp_path: Path) -> None:
    """Its person's later loss of reach takes nothing from the visit, and the sentinel answers to that person."""
    on = {"agent-access": True, "project-access": True, "sentinels": True}
    visit = agent_visit(tmp_path, as_role=Role.ADMIN, flags=resolve_flags(FLAG_REGISTRY, "hub", on).flags)
    hub = visit.hub
    seed_grant(hub.engine, hub.tenant, visit.person, None, builtin_role(hub, Role.GUEST), at=hub.clock.now())
    hub.client.cookies.clear()

    defined = hub.client.put(SENTINELS, headers=visit.headers, json=definition(acts_as="builder"))

    assert defined.status_code == 200, defined.text
    assert defined.json()["sentinel"]["person"]["user_id"] == visit.person
    assert _act(hub) == (visit.person, "agent", visit.identity)


def test_a_step_without_the_verb_defines_nothing(tmp_path: Path) -> None:
    on = {"agent-access": True, "project-access": True, "sentinels": True}
    visit = agent_visit(tmp_path, as_role=Role.CONTRIBUTOR, flags=resolve_flags(FLAG_REGISTRY, "hub", on).flags)
    visit.hub.client.cookies.clear()
    refused = visit.hub.client.put(SENTINELS, headers=visit.headers, json=definition(acts_as="builder"))
    assert (refused.status_code, refused.json()["verb"]) == (403, "sentinel:edit")
