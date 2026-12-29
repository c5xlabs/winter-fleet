"""Exercise the tenant and standing sweep reads against each backend's real planner."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, event

from tests.support.migrations.store_backends import MigratedHub
from tests.support.scaffolding import (
    SeedingTranscriptSegmentStore,
    chunk_stores,
    default_tenant,
    hub_level_connections,
    hub_store_connections,
    seed_chunk_record,
    seed_graph,
)
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.domain.observability.transcripts import TranscriptSlice
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.hub_scoped_reads import build_hub_scoped_reads
from winter_fleet.hub.store.internal.transcript_event_store import TranscriptEventStore


def _relations(node: dict[str, Any]) -> set[str]:
    relations: set[str] = set()
    if "Relation Name" in node:
        relations.add(node["Relation Name"])
    for child in node.get("Plans", []):
        relations.update(_relations(child))
    return relations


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
        store = hub_store_connections(engine)
        names = [col.name for col in s.transcript_event_windows.c if col.name != "tenant_id"]
        conn.execute(
            store.insert_from_select(
                s.transcript_event_windows,
                names,
                store.select(s.transcript_segments, *(s.transcript_segments.c[name] for name in names)),
            )
        )
    segments = SeedingTranscriptSegmentStore(hub_store_connections(engine))
    record = TranscriptSlice(
        segment_id="sg_new",
        chunk_id="ch_1",
        node_id="build",
        epoch=1,
        spawn_generation=1,
        runner_id="r1",
        turn_range_start=0,
        turn_range_end=0,
        final=True,
        normalizer_version="1",
        harness_version="2",
        record_truncated=False,
        turns_json="[]",
    )
    segments.insert_rejected(record, byte_count=1500, reason="record_too_large", at=now)
    with engine.begin() as conn:
        conn.exec_driver_sql("ANALYZE transcript_segments")
        conn.exec_driver_sql("ANALYZE transcript_event_windows")
    _check_reads(engine, expected=3001)
    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM ANALYZE transcript_segments")
            conn.exec_driver_sql("VACUUM ANALYZE transcript_event_windows")
    # Dirty both heaps and change visibility through the real re-offer path.
    segments.update_to_accepted(replace(record, harness_version="3", supersedes="sg_1500"), byte_count=2, at=now)
    _check_reads(engine, expected=3000)


def _check_reads(engine: Engine, *, expected: int) -> None:
    tenant = default_tenant(engine)
    statements: list[tuple[str, Any]] = []

    def capture(conn: Any, cursor: Any, sql: str, params: Any, context: Any, many: bool) -> None:
        if sql.lstrip().upper().startswith(("SELECT", "WITH")):
            statements.append((sql, params))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        local = TranscriptEventStore(hub_store_connections(engine)).candidacy("v1")
        sweep = build_hub_scoped_reads(hub_level_connections(engine)).corpus.candidacy("v1", [tenant])
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(local.candidate_segment_ids) == expected
    assert "sg_new" in local.candidate_segment_ids
    assert sweep == {tenant: local}
    # Both readers fetch digests and markers. Only the tenant marker read repeats visibility.
    assert len(statements) == 4
    assert sum("transcript_event_windows" in sql for sql, _ in statements) == 3
    assert sum("transcript_event_derivations" in sql for sql, _ in statements) == 2
    with engine.connect() as conn:
        for sql, params in statements:
            if engine.dialect.name == "postgresql":
                plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).scalar_one()
                relations = _relations(plan[0]["Plan"])
                assert "transcript_segments" not in relations
                if "transcript_event_windows" in sql:
                    assert "transcript_event_windows" in relations
            else:
                details = [row.detail for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]
                if "transcript_event_windows" in sql:
                    assert any("transcript_event_windows" in d for d in details), details
                assert not any("transcript_segments" in d for d in details), details
            # SQLite may report an alias rather than the physical relation.
            assert "transcript_segments" not in sql
