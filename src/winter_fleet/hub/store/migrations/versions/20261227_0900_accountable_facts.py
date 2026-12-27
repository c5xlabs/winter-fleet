"""accountable facts — the person each record answers to, carried over for every chunk and cadence there is. Each step
inspects the store first and backfills in ``_BATCH`` batches, so a stopped run reruns to the unbroken end.

Revision ID: 20261227_0900_accountable_facts
Revises: 20261226_1000_identities
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261227_0900_accountable_facts"
down_revision: str | None = "20261226_1000_identities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Rows one batch writes at most.
_BATCH = 500

_TABLE = "accountable_facts"
_INDEXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ix_accountable_facts_tenant_subject", ("tenant_id", "subject_kind", "subject_id", "id")),
    ("ix_accountable_facts_tenant_user", ("tenant_id", "user_id", "id")),
)

#: Each tenant's person: of its members, the highest role, then the membership unbroken longest, then the lowest id.
_PEOPLE = (
    " WITH member AS ("
    " SELECT m.tenant_id, m.user_id,"
    " CASE m.role WHEN 'admin' THEN 0 WHEN 'contributor' THEN 1 ELSE 2 END AS place,"
    " (SELECT MIN(f.set_at) FROM membership_facts f WHERE f.tenant_id = m.tenant_id AND f.user_id = m.user_id"
    " AND NOT EXISTS (SELECT 1 FROM membership_facts ended WHERE ended.tenant_id = f.tenant_id"
    " AND ended.user_id = f.user_id AND ended.role IS NULL AND ended.id >= f.id)) AS began"
    " FROM membership_facts m WHERE m.role IS NOT NULL"
    " AND NOT EXISTS (SELECT 1 FROM membership_facts later"
    " WHERE later.tenant_id = m.tenant_id AND later.user_id = m.user_id AND later.id > m.id)"
    "), person AS ("
    " SELECT p.tenant_id, p.user_id FROM member p WHERE NOT EXISTS (SELECT 1 FROM member q"
    " WHERE q.tenant_id = p.tenant_id AND (q.place < p.place OR (q.place = p.place"
    " AND (q.began < p.began OR (q.began = p.began AND q.user_id < p.user_id)))))"
    ")"
)


def _carry_over(kind: str, table: str, key: str, since: str) -> sa.TextClause:
    """Give one batch of ``table``'s rows that answer to nobody yet their tenant's person, or ``operator``, set
    ``since`` the row was made. The INSERT leads its CTEs, so SQLite reports the rows written and the batches end."""
    return sa.text(
        "INSERT INTO accountable_facts (tenant_id, subject_kind, subject_id, project_id, user_id, cause, set_at, act_id)"
        f"{_PEOPLE}"
        f" SELECT r.tenant_id, '{kind}', r.{key}, r.project_id, COALESCE(person.user_id, 'operator'), 'carried-over',"
        f" r.{since}, NULL"
        f" FROM {table} r LEFT JOIN person ON person.tenant_id = r.tenant_id"
        " WHERE NOT EXISTS (SELECT 1 FROM accountable_facts a WHERE a.tenant_id = r.tenant_id"
        f" AND a.subject_kind = '{kind}' AND a.subject_id = r.{key})"
        f" ORDER BY r.{key} LIMIT :batch"
    )


_BACKFILLS = (_carry_over("chunk", "chunks", "chunk_id", "minted_at"),_carry_over("cadence", "cadences", "cadence_id", "created_at"),)


def _has_table(ops: Operations) -> bool:
    return sa.inspect(ops.get_bind()).has_table(_TABLE)


def _indexes(ops: Operations) -> set[str]:
    return {str(i["name"]) for i in sa.inspect(ops.get_bind()).get_indexes(_TABLE)}


def _create_table(ops: Operations) -> None:
    ops.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("subject_kind", sa.String(), nullable=False),
        sa.Column("subject_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("cause", sa.String(), nullable=False),
        sa.Column("set_at", sa.DateTime(), nullable=False),
        sa.Column("act_id", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_accountable_facts_tenant_id"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], name="fk_accountable_facts_projects"),
    )


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after the table, each index, and each backfill batch."""
    if not _has_table(ops):
        _create_table(ops)
        yield f"create {_TABLE}"
    for name, columns in _INDEXES:
        if name not in _indexes(ops):
            ops.create_index(name, _TABLE, list(columns))
            yield f"index {name}"
    for backfill in _BACKFILLS:
        while ops.get_bind().execute(backfill, {"batch": _BATCH}).rowcount:
            yield "carry over"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    if not _has_table(ops):
        return
    for name, _ in reversed(_INDEXES):
        if name in _indexes(ops):
            ops.drop_index(name, table_name=_TABLE)
            yield f"drop {name}"
    ops.drop_table(_TABLE)
    yield f"drop {_TABLE}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
