"""Seek actor pages by channel or identity, with act id breaking ties at the same instant."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229_1200_actor_pages"
down_revision: str | None = "20261229_1100_deletion_actor"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "acts"
_REPLACED = ("ix_acts_tenant_identity", ["tenant_id", "identity_id", "at"])
_ADDED = (
    ("ix_acts_identity_page", ["tenant_id", "identity_id", "at", "act_id"]),
    ("ix_acts_via_page", ["tenant_id", "via", "at", "act_id"]),
)


def _existing() -> set[str | None]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(_TABLE)}


def upgrade() -> None:
    existing = _existing()
    for name, columns in _ADDED:
        if name not in existing:
            op.create_index(name, _TABLE, columns, unique=False)
    name, _ = _REPLACED
    if name in existing:
        op.drop_index(name, table_name=_TABLE)


def downgrade() -> None:
    existing = _existing()
    name, columns = _REPLACED
    if name not in existing:
        op.create_index(name, _TABLE, columns, unique=False)
    for name, _ in _ADDED:
        if name in existing:
            op.drop_index(name, table_name=_TABLE)
