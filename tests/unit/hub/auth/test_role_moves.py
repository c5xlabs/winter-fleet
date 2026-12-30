"""Role moves judge the presenting key independently of its owner."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.grants import BeyondActor, OutranksActor, OwnGrant
from winter_fleet.hub.auth.keys import AccessKey, AsPerson
from winter_fleet.hub.auth.reach import EMPTY_REACH, EVERY_VERB, TENANT, Grant, Principal, Reach, Role, Session
from winter_fleet.hub.auth.roles import key_move_refusal

_MANAGER = Role("rol_manager", "manager", None, frozenset({Permission.USER_MANAGE}), 1)
_EDITOR = Role("rol_editor", "editor", None, frozenset({Permission.GRAPH_EDIT}), 1)
_ACTOR = Principal("usr_a", Session(), None, Reach(tenant=_MANAGER.verbs), frozenset())


def test_only_the_presenting_key_is_own_grant() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    key = AccessKey(
        "key_a",
        _ACTOR.user_id,
        "manage",
        "abcd",
        AsPerson(_MANAGER.role_id, TENANT),
        now,
        now + timedelta(days=1),
        None,
    )
    caller = replace(_ACTOR, via=key, reach=EVERY_VERB)
    grant = Grant(key.key_id, TENANT, _MANAGER)
    assert isinstance(key_move_refusal(caller, grant, EVERY_VERB, _EDITOR), OwnGrant)
    assert key_move_refusal(caller, replace(grant, holder="key_b"), EVERY_VERB, _EDITOR) is None
    assert key_move_refusal(replace(caller, via=Session()), grant, EVERY_VERB, _EDITOR) is None


def test_move_compares_effective_reach_but_checks_the_full_new_grant() -> None:
    grant = Grant("key_a", TENANT, _EDITOR)
    assert isinstance(key_move_refusal(_ACTOR, grant, EVERY_VERB, _MANAGER), OutranksActor)
    assert key_move_refusal(_ACTOR, grant, EMPTY_REACH, _MANAGER) is None
    assert isinstance(key_move_refusal(_ACTOR, replace(grant, role=_MANAGER), EMPTY_REACH, _EDITOR), BeyondActor)
