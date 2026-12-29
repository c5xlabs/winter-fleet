"""Cover transcript visibility and fingerprint reads without visiting content rows."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261228_1100_candidacy"
down_revision: str | None = "20261228_1000_step_lease"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WINDOWS = "transcript_event_windows"
_SEGMENTS = "transcript_segments"
_OLD = {
    "ix_transcript_segments_final_chunk_id": ["final", "chunk_id"],
    "ix_transcript_segments_tenant_supersedes": ["tenant_id", "supersedes"],
}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(_WINDOWS):
        op.create_table(
            _WINDOWS,
            sa.Column(
                "tenant_id",
                sa.String(),
                sa.ForeignKey("tenants.tenant_id", name="fk_transcript_event_windows_tenant_id"),
                nullable=False,
            ),
            sa.Column("segment_id", sa.String(), nullable=False),
            sa.Column("turn_range_start", sa.Integer(), nullable=False),
            sa.Column(
                "chunk_id",
                sa.String(),
                sa.ForeignKey("chunks.chunk_id", name="fk_transcript_event_windows_chunk_id"),
                nullable=False,
            ),
            sa.Column("final", sa.Boolean(), nullable=False),
            sa.Column("supersedes", sa.String(), nullable=True),
            sa.Column("content_digest", sa.String(), nullable=False),
            sa.Column("harness_version", sa.String(), nullable=True),
            sa.PrimaryKeyConstraint("tenant_id", "segment_id", "turn_range_start", name="pk_transcript_event_windows"),
        )
    # SQLite can retain DDL across an interrupted upgrade. Rebuild the projection
    # from the authoritative rows even if its table already exists.
    op.execute("DELETE FROM transcript_event_windows")
    op.execute("""INSERT INTO transcript_event_windows
        (tenant_id, segment_id, turn_range_start, chunk_id, final, supersedes, content_digest, harness_version)
        SELECT tenant_id, segment_id, turn_range_start, chunk_id, final, supersedes, content_digest, harness_version
        FROM transcript_segments""")
    names = {index["name"] for index in inspector.get_indexes(_WINDOWS)}
    if "ix_transcript_event_windows_tenant_supersedes" not in names:
        op.create_index("ix_transcript_event_windows_tenant_supersedes", _WINDOWS, ["tenant_id", "supersedes"])
    if "ix_transcript_event_windows_tenant_chunk" not in names:
        op.create_index("ix_transcript_event_windows_tenant_chunk", _WINDOWS, ["tenant_id", "chunk_id", "segment_id"])
    for index in inspector.get_indexes(_SEGMENTS):
        if index["name"] in _OLD:
            op.drop_index(index["name"], table_name=_SEGMENTS)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    names = {index["name"] for index in inspector.get_indexes(_SEGMENTS)}
    for name, columns in _OLD.items():
        if name not in names:
            op.create_index(name, _SEGMENTS, columns)
    if inspector.has_table(_WINDOWS):
        op.drop_table(_WINDOWS)
