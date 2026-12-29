"""Expiry bands count exact instants, not calendar dates."""

from datetime import UTC, datetime, timedelta

import pytest

from winter_fleet.hub.auth.key_management import key_state
from winter_fleet.hub.auth.keys import AccessKey, AsPerson
from winter_fleet.hub.auth.reach import TENANT


@pytest.mark.parametrize(("days", "expected"), [(15, "live"), (14, "expiring-soon"), (0, "expired")])
def test_expiry_band(days: int, expected: str) -> None:
    now = datetime(2026, 12, 29, tzinfo=UTC)
    key = AccessKey(
        "key",
        "owner",
        "build",
        "1234",
        AsPerson("role", TENANT),
        now - timedelta(days=1),
        now + timedelta(days=days),
        None,
    )
    assert key_state(key, now) == expected
