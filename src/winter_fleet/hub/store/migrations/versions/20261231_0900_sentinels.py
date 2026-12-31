"""Sentinels, their definitions, wake kinds and standing, and the wakes queued for them, all starting empty. Each step
inspects the store first, so a stopped run reruns to the unbroken end.

Revision ID: 20261231_0900_sentinels
Revises: 20261229_1300_device_requests
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

revision: str = "20261231_0900_sentinels"
down_revision: str | None = "20261229_1300_device_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _key(table: str, column: str, target: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=f"fk_{table}_{name}")


def _tenant(table: str) -> sa.ForeignKeyConstraint:
    return _key(table, "tenant_id", "tenants.tenant_id", "tenant_id")


def _sentinel(table: str) -> sa.ForeignKeyConstraint:
    return _key(table, "sentinel_id", "sentinels.sentinel_id", "sentinel_id")


def _text(name: str, *, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.String(), nullable=nullable)


def _instant(name: str, *, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(), nullable=nullable)


def _tables() -> dict[str, tuple[sa.Column[Any] | sa.Constraint, ...]]:
    """Each table's columns and constraints, in the order they are created, a referenced table first. Built anew each
    time, since a column belongs to one table."""
    return {
        "sentinels": (
            _text("sentinel_id"),
            _text("tenant_id"),
            _text("name"),
            _instant("created_at"),
            _instant("removed_at", nullable=True),
            sa.PrimaryKeyConstraint("sentinel_id"),
            _tenant("sentinels"),
        ),
        "sentinel_definitions": (
            _text("sentinel_id"),
            sa.Column("version", sa.Integer(), nullable=False),
            _text("tenant_id"),
            sa.Column("document", sa.Text(), nullable=False),
            _text("lifetime_scope"),
            _text("identity_id"),
            _instant("set_at"),
            _text("set_by"),
            sa.PrimaryKeyConstraint("sentinel_id", "version", name="pk_sentinel_definitions"),
            _tenant("sentinel_definitions"),
            _sentinel("sentinel_definitions"),
            _key("sentinel_definitions", "identity_id", "automation_identities.identity_id", "identity_id"),
        ),
        "sentinel_wake_kinds": (
            _text("sentinel_id"),
            _text("kind"),
            _text("tenant_id"),
            sa.Column("every_minutes", sa.Integer(), nullable=True),
            _instant("defined_at"),
            sa.PrimaryKeyConstraint("sentinel_id", "kind", name="pk_sentinel_wake_kinds"),
            _tenant("sentinel_wake_kinds"),
            _sentinel("sentinel_wake_kinds"),
        ),
        "sentinel_standing_facts": (
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            _text("tenant_id"),
            _text("sentinel_id"),
            sa.Column("paused", sa.Boolean(), nullable=False),
            _text("cause"),
            sa.Column("detail", sa.Text(), nullable=True),
            _instant("set_at"),
            _text("set_by"),
            sa.PrimaryKeyConstraint("id"),
            _tenant("sentinel_standing_facts"),
            _sentinel("sentinel_standing_facts"),
        ),
        "sentinel_wakes": (
            _text("wake_id"),
            _text("tenant_id"),
            _text("sentinel_id"),
            _text("project_id", nullable=True),
            _text("kind"),
            _text("event_project_id", nullable=True),
            _text("subject_kind", nullable=True),
            _text("subject_id", nullable=True),
            _text("cause_chunk_id", nullable=True),
            sa.Column("cause_epoch", sa.Integer(), nullable=True),
            _instant("queued_at"),
            _text("conversation_id", nullable=True),
            _instant("offered_at", nullable=True),
            _instant("started_at", nullable=True),
            _instant("limit_at", nullable=True),
            _instant("closed_at", nullable=True),
            _text("outcome", nullable=True),
            sa.Column("pending_notes", sa.Text(), nullable=True),
            sa.Column("reach", sa.Text(), nullable=True),
            sa.PrimaryKeyConstraint("wake_id"),
            _tenant("sentinel_wakes"),
            _sentinel("sentinel_wakes"),
            _key("sentinel_wakes", "project_id", "projects.project_id", "projects"),
            _key("sentinel_wakes", "event_project_id", "projects.project_id", "event_projects"),
        ),
    }


_WAITING = "started_at IS NULL"
_INTERVAL = f"kind = 'interval' AND {_WAITING}"
#: Each index: its table, name, columns, whether it is unique, and the rows it covers when not all.
_INDEXES: tuple[tuple[str, str, tuple[str, ...], bool, str | None], ...] = (
    ("sentinels", "uq_sentinels_tenant_name", ("tenant_id", "name"), True, "removed_at IS NULL"),
    (
        "sentinel_definitions",
        "ix_sentinel_definitions_tenant_sentinel",
        ("tenant_id", "sentinel_id", "version"),
        False,
        None,
    ),
    ("sentinel_definitions", "ix_sentinel_definitions_tenant_identity", ("tenant_id", "identity_id"), False, None),
    ("sentinel_wake_kinds", "ix_sentinel_wake_kinds_tenant_kind", ("tenant_id", "kind"), False, None),
    (
        "sentinel_standing_facts",
        "ix_sentinel_standing_facts_tenant_sentinel",
        ("tenant_id", "sentinel_id", "id"),
        False,
        None,
    ),
    (
        "sentinel_wakes",
        "ix_sentinel_wakes_tenant_queue",
        ("tenant_id", "sentinel_id", "project_id", "queued_at", "wake_id"),
        False,
        _WAITING,
    ),
    ("sentinel_wakes", "ix_sentinel_wakes_tenant_seat", ("tenant_id", "sentinel_id", "project_id"), False, None),
    (
        "sentinel_wakes",
        "uq_sentinel_wakes_interval_tenant_seat",
        ("tenant_id", "sentinel_id"),
        True,
        f"{_INTERVAL} AND project_id IS NULL",
    ),
    (
        "sentinel_wakes",
        "uq_sentinel_wakes_interval_project_seat",
        ("tenant_id", "sentinel_id", "project_id"),
        True,
        f"{_INTERVAL} AND project_id IS NOT NULL",
    ),
    ("sentinel_wakes", "ix_sentinel_wakes_closed", ("closed_at", "wake_id"), False, None),
)


def _has_table(ops: Operations, table: str) -> bool:
    return sa.inspect(ops.get_bind()).has_table(table)


def _has_index(ops: Operations, table: str, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(ops.get_bind()).get_indexes(table))


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each table and index."""
    for table, parts in _tables().items():
        if not _has_table(ops, table):
            ops.create_table(table, *parts)
            yield f"create {table}"
    for table, name, columns, unique, rows in _INDEXES:
        if not _has_index(ops, table, name):
            where = None if rows is None else sa.text(rows)
            ops.create_index(name, table, list(columns), unique=unique, sqlite_where=where, postgresql_where=where)
            yield f"index {name}"


def _down(ops: Operations) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    for table, name, *_ in reversed(_INDEXES):
        if _has_table(ops, table) and _has_index(ops, table, name):
            ops.drop_index(name, table_name=table)
            yield f"drop {name}"
    for table in reversed(_tables()):
        if _has_table(ops, table):
            ops.drop_table(table)
            yield f"drop {table}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass
