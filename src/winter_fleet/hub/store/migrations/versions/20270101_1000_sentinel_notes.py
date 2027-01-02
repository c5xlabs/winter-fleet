"""Sentinels' notes and reports, and on each act the sentinel, the conversation and the call that made it. An act
already stored is given its sentinel and conversation by its wake. Each step inspects the store first, so a stopped run
reruns to the unbroken end.

Revision ID: 20270101_1000_sentinel_notes
Revises: 20270101_0900_sentinel_turns
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20270101_1000_sentinel_notes"
down_revision: str | None = "20270101_0900_sentinel_turns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTS = "acts"
_NOTES = "sentinel_notes"
_REPORTS = "sentinel_reports"

#: The nullable columns ``acts`` gains.
_COLUMNS = ("call_id", "conversation_id", "sentinel_id")

#: Each plain index, with its table and columns.
_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_acts_sentinel_page", _ACTS, ("tenant_id", "sentinel_id", "at", "act_id")),
    ("ix_acts_tenant_call", _ACTS, ("tenant_id", "call_id")),
    ("ix_sentinel_reports_tenant_at", _REPORTS, ("tenant_id", "at", "report_id")),
    ("ix_sentinel_reports_tenant_about", _REPORTS, ("tenant_id", "about_kind", "about_id")),
)

#: Each unique index of the notes, with its columns and the seats it covers.
_UNIQUE: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("uq_sentinel_notes_tenant_seat", ("tenant_id", "sentinel_id", "revision"), "project_id IS NULL"),
    (
        "uq_sentinel_notes_project_seat",
        ("tenant_id", "sentinel_id", "project_id", "revision"),
        "project_id IS NOT NULL",
    ),
)

_acts = sa.table(_ACTS, *(sa.column(name, sa.String) for name in ("tenant_id", "via", "via_id", *_COLUMNS)))
_wakes = sa.table(
    "sentinel_wakes",
    *(sa.column(name, sa.String) for name in ("tenant_id", "wake_id", "sentinel_id", "conversation_id")),
)


def _has_table(ops: Operations, table: str) -> bool:
    return sa.inspect(ops.get_bind()).has_table(table)


def _has_column(ops: Operations, table: str, name: str) -> bool:
    return any(c["name"] == name for c in sa.inspect(ops.get_bind()).get_columns(table))


def _has_index(ops: Operations, table: str, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(table))


def _name_sentinels(ops: Operations) -> None:
    """Give each sentinel's act stored before these columns the sentinel and the conversation of its wake."""
    its_wake = sa.and_(_wakes.c.tenant_id == _acts.c.tenant_id, _wakes.c.wake_id == _acts.c.via_id)

    def of_wake(column: sa.ColumnClause[object]) -> sa.ScalarSelect[object]:
        return sa.select(column).where(its_wake).correlate(_acts).scalar_subquery()

    ops.get_bind().execute(
        sa.update(_acts)
        .where(_acts.c.via == "sentinel", _acts.c.sentinel_id.is_(None))
        .values(sentinel_id=of_wake(_wakes.c.sentinel_id), conversation_id=of_wake(_wakes.c.conversation_id))
    )


def _create_notes(ops: Operations) -> None:
    ops.create_table(
        _NOTES,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("sentinel_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("area_project_id", sa.String(), nullable=True),
        sa.Column("set_at", sa.DateTime(), nullable=False),
        sa.Column("set_by", sa.String(), nullable=True),
        sa.Column("wake_id", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_sentinel_notes_tenant_id"),
        sa.ForeignKeyConstraint(["sentinel_id"], ["sentinels.sentinel_id"], name="fk_sentinel_notes_sentinel_id"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], name="fk_sentinel_notes_projects"),
        sa.ForeignKeyConstraint(["area_project_id"], ["projects.project_id"], name="fk_sentinel_notes_area_projects"),
    )


def _create_reports(ops: Operations) -> None:
    ops.create_table(
        _REPORTS,
        sa.Column("report_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("sentinel_id", sa.String(), nullable=False),
        sa.Column("conversation_id", sa.String(), nullable=False),
        sa.Column("wake_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("about_kind", sa.String(), nullable=True),
        sa.Column("about_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("report_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name="fk_sentinel_reports_tenant_id"),
        sa.ForeignKeyConstraint(["sentinel_id"], ["sentinels.sentinel_id"], name="fk_sentinel_reports_sentinel_id"),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["sentinel_conversations.conversation_id"],
            name="fk_sentinel_reports_conversation_id",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.project_id"], name="fk_sentinel_reports_projects"),
    )


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each column, table and index."""
    for name in _COLUMNS:
        if not _has_column(ops, _ACTS, name):
            ops.add_column(_ACTS, sa.Column(name, sa.String(), nullable=True))
            yield f"add {_ACTS}.{name}"
    _name_sentinels(ops)
    for table, create in ((_NOTES, _create_notes), (_REPORTS, _create_reports)):
        if not _has_table(ops, table):
            create(ops)
            yield f"create {table}"
    for name, table, columns in _INDEXES:
        if not _has_index(ops, table, name):
            ops.create_index(name, table, list(columns))
            yield f"index {name}"
    for name, columns, where in _UNIQUE:
        if not _has_index(ops, _NOTES, name):
            covers = sa.text(where)
            ops.create_index(name, _NOTES, list(columns), unique=True, sqlite_where=covers, postgresql_where=covers)
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    for name, _, _ in reversed(_UNIQUE):
        if _has_table(ops, _NOTES) and _has_index(ops, _NOTES, name):
            ops.drop_index(name, table_name=_NOTES)
            yield f"drop {name}"
    for name, table, _ in reversed(_INDEXES):
        if _has_table(ops, table) and _has_index(ops, table, name):
            ops.drop_index(name, table_name=table)
            yield f"drop {name}"
    for table in (_REPORTS, _NOTES):
        if _has_table(ops, table):
            ops.drop_table(table)
            yield f"drop {table}"
    for name in reversed(_COLUMNS):
        if _has_column(ops, _ACTS, name):
            ops.drop_column(_ACTS, name)
            yield f"drop {_ACTS}.{name}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
