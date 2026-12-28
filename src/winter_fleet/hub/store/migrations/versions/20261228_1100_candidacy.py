"""Cover transcript visibility and fingerprint reads without visiting content rows."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261228_1100_candidacy"
down_revision: str | None = "20261228_1000_step_lease"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "transcript_segments"
_OLD = "ix_transcript_segments_final_chunk_id"
_NEW = "ix_transcript_segments_candidacy"


def _replace(old: str, new: str, columns: list[str]) -> None:
    names = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(_TABLE)}
    if new not in names:
        op.create_index(new, _TABLE, columns)
    if old in names:
        op.drop_index(old, table_name=_TABLE)


def upgrade() -> None:
    _replace(
        _OLD,
        _NEW,
        ["tenant_id", "segment_id", "turn_range_start", "content_digest", "harness_version", "final", "chunk_id"],
    )


def downgrade() -> None:
    _replace(_NEW, _OLD, ["final", "chunk_id"])
