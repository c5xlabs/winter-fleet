"""Exercise the tenant and standing sweep reads against each backend's real planner."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from tests.support.migrations.store_backends import MigratedHub
from tests.support.scaffolding import (
    chunk_stores,
    default_tenant,
    hub_level_connections,
    hub_store_connections,
    seed_chunk_record,
    seed_graph,
)
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.hub_scoped_reads import build_hub_scoped_reads
from winter_fleet.hub.store.internal.transcript_event_store import TranscriptEventStore


def _segment_scans(node: dict[str, Any]) -> list[dict[str, Any]]:
    scans = [node] if node.get("Relation Name") == "transcript_segments" else []
    for child in node.get("Plans", []):
        scans.extend(_segment_scans(child))
    return scans


def test_candidacy_covers_windows_visibility_and_successors(migrated_hub: MigratedHub) -> None:
    _, engine = migrated_hub("head")
    tenant = default_tenant(engine)
    now = datetime(2026, 12, 1, tzinfo=UTC)
    with engine.begin() as conn:
        seed_graph(conn, "gr_mint", at=now)
    seed_chunk_record(
        chunk_stores(engine, FixedClock(now)), Chunk(chunk_id="ch_1", graph_id="gr_mint", work_refs=[], minted_at=now)
    )
    with engine.begin() as conn:
        conn.execute(
            s.transcript_segments.insert(),
            [
                {
                    "tenant_id": tenant,
                    "segment_id": f"sg_{i}",
                    "chunk_id": "ch_1",
                    "node_id": "build",
                    "epoch": 1,
                    "spawn_generation": 1,
                    "runner_id": "r1",
                    "turn_range_start": 0,
                    "turn_range_end": 0,
                    "final": True,
                    "rejected": False,
                    "byte_count": 1500,
                    "content": b"x" * 1500,
                    "normalizer_version": "1",
                    "harness_version": "2",
                    "received_at": now,
                    "content_digest": f"{i:064x}",
                }
                for i in range(3000)
            ],
        )
    postgres = engine.dialect.name == "postgresql"
    if postgres:
        # Only vacuumed history is all-visible; a fresh page can require MVCC heap checks.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM ANALYZE transcript_segments")
    statements: list[tuple[str, Any]] = []

    def capture(conn: Any, cursor: Any, sql: str, params: Any, context: Any, many: bool) -> None:
        if "content_digest" in sql:
            statements.append((sql, params))

    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        local = TranscriptEventStore(hub_store_connections(engine)).candidacy("v1")
        sweep = build_hub_scoped_reads(hub_level_connections(engine)).corpus.candidacy("v1", [tenant])
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert len(local.candidate_segment_ids) == 3000
    assert sweep == {tenant: local}
    assert len(statements) == 2
    with engine.connect() as conn:
        for sql, params in statements:
            if postgres:
                plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).scalar_one()
                scans = _segment_scans(plan[0]["Plan"])
                assert len(scans) == 3
                for scan in scans:
                    assert scan["Node Type"] == "Index Only Scan", scans
                    assert scan["Heap Fetches"] == 0
            else:
                details = [row.detail for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]
                accesses = [d for d in details if "transcript_segments" in d or "successor" in d]
                assert len(accesses) == 3
                assert all("COVERING INDEX" in d for d in accesses), accesses
