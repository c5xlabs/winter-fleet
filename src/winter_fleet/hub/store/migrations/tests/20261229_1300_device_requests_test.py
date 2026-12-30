"""A device code is unique forever within the table; a user code only while pending."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot
from winter_fleet.hub.store.schema import device_requests

pytestmark = [pytest.mark.component]

_PARENT = "20261229_1200_actor_pages"
_REVISION = "20261229_1300_device_requests"


def test_device_code_uniqueness_and_revision_round_trip(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    runner.upgrade(_REVISION)
    now = datetime(2026, 12, 29, tzinfo=UTC)
    request = sa.insert(device_requests).values(
        user_code_hash="shared",
        machine_name="box",
        address="192.0.2.1",
        asked_at=now,
        expires_at=now + timedelta(minutes=10),
        interval_seconds=5,
        state="pending",
    )
    with engine.begin() as conn:
        conn.execute(request.values(request_id="first", device_code_hash="a"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(request.values(request_id="second", device_code_hash="b"))
    with engine.begin() as conn:
        conn.execute(sa.update(device_requests).values(state="denied"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(request.values(request_id="second", device_code_hash="a"))
    with engine.begin() as conn:
        conn.execute(request.values(request_id="second", device_code_hash="b"))
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
    runner.upgrade(_REVISION)
