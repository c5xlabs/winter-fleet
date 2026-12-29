"""Access-key format, effective reach and issuance boundaries."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.hashing import Sha256Hex
from winter_fleet.hub.auth.keys import (
    KEY_PATTERN,
    AccessKey,
    AsIdentity,
    AsPerson,
    BeyondPerson,
    KeyToken,
    LifetimeTooLong,
    MayNotActAs,
    NameTaken,
    NewKey,
    SignInNeeded,
    creation_refusal,
    reach_of,
)
from winter_fleet.hub.auth.reach import (
    EMPTY_REACH,
    EVERY_VERB,
    TENANT,
    AutomationIdentity,
    Grant,
    Principal,
    Project,
    Reach,
    Role,
    Session,
)
from winter_fleet.hub.domain.projects.model import ProjectId

_AREA = Project(ProjectId("proj_p"))
_VERBS = frozenset({Permission.CHUNK_CONTROL})
_LOCAL = Reach(projects={_AREA.project_id: _VERBS})
_ROLE = Role("rol_ops", "ops", None, _VERBS | {Permission.RUNNER_PAUSE}, 1)
_BY = Principal("usr_a", Session(), None, _LOCAL, frozenset())
_WANT = NewKey("build", 30, Grant(_BY.user_id, _AREA, _ROLE))
_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_KEY = AccessKey(
    "key_a", _BY.user_id, "build", "abcd", AsPerson(_ROLE.role_id, _AREA), _NOW, _NOW + timedelta(days=30), None
)


def test_minted_token_is_recognizable_and_its_checksum_covers_the_secret() -> None:
    token = KeyToken.mint()
    text = token.plaintext
    assert KEY_PATTERN.pattern == r"\bwfk_[0-9A-Za-z]{49}\b"
    assert KEY_PATTERN.fullmatch(text)
    assert token.checksum_valid()
    assert token.hash == Sha256Hex(text).hex
    for index in (46, 52):
        changed = "1" if text[index] == "0" else "0"
        assert not KeyToken(text[:index] + changed + text[index + 1 :]).checksum_valid()
    assert not KeyToken(text[:-1]).checksum_valid()
    assert not KeyToken("wfk_" + "z" * 49).checksum_valid()


def test_person_key_is_bounded_by_both_role_and_person() -> None:
    assert reach_of(_KEY, EVERY_VERB, None, _ROLE) == _LOCAL
    tenant_key = replace(_KEY, acts_as=AsPerson(_ROLE.role_id, TENANT))
    assert reach_of(tenant_key, _LOCAL, None, _ROLE) == _LOCAL
    assert reach_of(tenant_key, _LOCAL, None, None) == EMPTY_REACH


def test_identity_key_needs_both_person_and_identity_even_if_a_role_is_supplied() -> None:
    key = replace(_KEY, acts_as=AsIdentity("id_bot"))
    assert reach_of(key, _LOCAL, EVERY_VERB, None) == _LOCAL
    assert reach_of(key, EVERY_VERB, _LOCAL, None) == _LOCAL
    assert reach_of(key, EVERY_VERB, None, _ROLE) == EMPTY_REACH


def test_even_an_admin_needs_a_session() -> None:
    admin = replace(_BY, reach=EVERY_VERB)
    # Session is currently the only typed Via; stand in for a future non-session caller.
    other = cast(Session, object())
    assert creation_refusal(replace(admin, via=other), _WANT, 365) == SignInNeeded()
    assert creation_refusal(admin, _WANT, 365) is None


@pytest.mark.parametrize(("limit", "longest"), [(400, 365), (365, 365), (20, 20)])
def test_lifetime_includes_the_last_allowed_day(limit: int, longest: int) -> None:
    assert creation_refusal(_BY, replace(_WANT, lifetime_days=longest), limit) is None
    over = replace(_WANT, lifetime_days=longest + 1)
    assert creation_refusal(_BY, over, limit) == LifetimeTooLong(longest)


def test_only_verbs_counting_in_the_area_must_be_held() -> None:
    assert creation_refusal(_BY, _WANT, 365) is None
    assert creation_refusal(replace(_BY, reach=EMPTY_REACH), _WANT, 365) == BeyondPerson()
    tenant = replace(_WANT, grant=Grant(_BY.user_id, TENANT, _ROLE))
    assert creation_refusal(replace(_BY, reach=Reach(_VERBS)), tenant, 365) == BeyondPerson()


def test_identity_requires_its_grant_in_the_same_area() -> None:
    identity = AutomationIdentity("id_bot", "bot", Grant("id_bot", _AREA, _ROLE))
    want = replace(_WANT, grant=identity)
    assert creation_refusal(_BY, want, 365) is None
    assert creation_refusal(replace(_BY, reach=EMPTY_REACH), want, 365) == MayNotActAs()


def test_only_replacing_the_same_key_frees_its_name() -> None:
    want = replace(_WANT, live_keys=(_KEY,))
    assert creation_refusal(_BY, want, 365) == NameTaken()
    assert creation_refusal(_BY, replace(want, replaces="key_other"), 365) == NameTaken()
    assert creation_refusal(_BY, replace(want, replaces=_KEY.key_id), 365) is None
    assert creation_refusal(_BY, replace(want, name="deploy"), 365) is None
