"""Swap visibility indexes over a stored transcript and restore the original schema."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.support.migrations.historical_hub_cases import seed_chunk
from tests.support.migrations.project_columns_migration import insert, query
from tests.support.migrations.store_backends import MigratedHub
from tests.support.migrations.store_migrations import schema_snapshot
from tests.support.scaffolding import default_project, default_tenant

pytestmark = [pytest.mark.component]

_PARENT = "20261228_1000_step_lease"
_REVISION = "20261228_1100_candidacy"


def test_candidacy_index_round_trip(migrated_hub: MigratedHub) -> None:
    runner, engine = migrated_hub(_PARENT)
    tenant = str(default_tenant(engine))
    seed_chunk(engine, tenant, str(default_project(engine)))
    insert(
        engine,
        "transcript_segments",
        [
            {
                "tenant_id": tenant,
                "chunk_id": "chunk",
                "segment_id": "sg_1",
                "turn_range_start": 7,
                "turn_range_end": 9,
                "final": True,
                "supersedes": "sg_old",
                "harness_version": "2.1",
                "content": b"body",
                "content_digest": "digest",
            }
        ],
    )
    before = schema_snapshot(engine, exemptions={}, name_exemptions={})
    sql = "SELECT segment_id, content, content_digest FROM transcript_segments"
    expected = [("sg_1", b"body", "digest")]
    runner.upgrade(_REVISION)
    indexes = {i["name"] for i in sa.inspect(engine).get_indexes("transcript_segments")}
    assert "ix_transcript_segments_tenant_supersedes" not in indexes
    assert query(
        engine,
        "SELECT tenant_id, segment_id, turn_range_start, chunk_id, final, supersedes, content_digest, harness_version "
        "FROM transcript_event_windows",
    ) == [(tenant, "sg_1", 7, "chunk", True, "sg_old", "digest", "2.1")]
    assert "ix_transcript_segments_final_chunk_id" not in indexes
    assert query(engine, sql) == expected
    runner.downgrade(_PARENT)
    assert schema_snapshot(engine, exemptions={}, name_exemptions={}) == before
    assert query(engine, sql) == expected
