"""roles and grants — built-in roles per tenant, a grant per membership, invitations' role ids, narrowed-read indexes.
Each step inspects the store first and backfills in ``_BATCH`` batches, so a stopped run reruns to the unbroken end.

Revision ID: 20261224_0900_roles_and_grants
Revises: 20261224_0900_marks
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from alembic.operations import Operations

from winter_fleet.foundation.store.migrations import migration_clock

revision: str = "20261224_0900_roles_and_grants"
down_revision: str | None = "20261224_0900_marks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Rows one batch writes at most.
_BATCH = 500

#: The verbs each built-in role carries, as the hub's role bundles stood at this revision; ``admin`` has none listed.
_BUILTIN_VERBS: dict[str, tuple[str, ...]] = {
    "guest": ("fleet:view",),
    "contributor": (
        "fleet:view",
        "chunk:ingest",
        "chunk:control",
        "question:answer",
        "gate:resolve",
        "queue:reorder",
        "transcript:read",
        "garden:triage",
    ),
    "admin": (),
}

#: (table, index name, columns) of each index a narrowed read lacked.
_REACH_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("project_former_slugs", "ix_project_former_slugs_tenant_project", ("tenant_id", "project_id")),
    ("work_items", "ix_work_items_tenant_project", ("tenant_id", "project_id")),
    ("work_item_runs", "ix_work_item_runs_tenant_project", ("tenant_id", "project_id")),
)

#: (table, index name, columns, unique, partial condition) of each index on the added tables.
_TABLE_INDEXES: tuple[tuple[str, str, tuple[str, ...], bool, str | None], ...] = (
    ("roles", "uq_roles_tenant_name", ("tenant_id", "name"), True, "removed_at IS NULL"),
    ("roles", "uq_roles_tenant_builtin", ("tenant_id", "builtin"), True, "builtin IS NOT NULL"),
    ("role_verbs", "ix_role_verbs_tenant_role", ("tenant_id", "role_id"), False, None),
    ("grant_facts", "ix_grant_facts_tenant_holder", ("tenant_id", "holder_kind", "holder_id", "id"), False, None),
    ("grant_facts", "ix_grant_facts_tenant_role", ("tenant_id", "role_id"), False, None),
)

_INVITATIONS = "invitations"
_INVITATION_COLUMNS = ("role_id", "project_id")

_SEED_ROLE = sa.text(
    "INSERT INTO roles (role_id, tenant_id, name, builtin, revision, created_at)"
    " SELECT 'rol_' || CAST(:builtin AS VARCHAR) || '_' || t.tenant_id, t.tenant_id,"
    " CAST(:builtin AS VARCHAR), CAST(:builtin AS VARCHAR), 1, t.created_at"
    " FROM tenants t"
    " WHERE NOT EXISTS (SELECT 1 FROM roles r WHERE r.tenant_id = t.tenant_id AND r.builtin = :builtin)"
    " ORDER BY t.tenant_id LIMIT :batch"
)

_SEED_VERB = sa.text(
    "INSERT INTO role_verbs (role_id, verb, tenant_id)"
    " SELECT r.role_id, CAST(:verb AS VARCHAR), r.tenant_id FROM roles r"
    " WHERE r.builtin = :builtin"
    " AND NOT EXISTS (SELECT 1 FROM role_verbs v WHERE v.role_id = r.role_id AND v.verb = :verb)"
    " ORDER BY r.role_id LIMIT :batch"
)

#: Each membership in force — its newest fact, naming a role — with no grant across its tenant yet.
_CARRY_MEMBERSHIPS = sa.text(
    "INSERT INTO grant_facts (tenant_id, holder_kind, holder_id, project_id, role_id, set_at, set_by)"
    " SELECT m.tenant_id, 'user', m.user_id, NULL, r.role_id, m.set_at, m.set_by"
    " FROM membership_facts m JOIN roles r ON r.tenant_id = m.tenant_id AND r.builtin = m.role"
    " WHERE NOT EXISTS (SELECT 1 FROM membership_facts later"
    " WHERE later.tenant_id = m.tenant_id AND later.user_id = m.user_id AND later.id > m.id)"
    " AND NOT EXISTS (SELECT 1 FROM grant_facts g WHERE g.tenant_id = m.tenant_id AND g.holder_kind = 'user'"
    " AND g.holder_id = m.user_id AND g.project_id IS NULL)"
    " ORDER BY m.id LIMIT :batch"
)

_FILL_INVITATION_ROLES = sa.text(
    "UPDATE invitations SET role_id = (SELECT r.role_id FROM roles r"
    " WHERE r.tenant_id = invitations.tenant_id AND r.builtin = invitations.role)"
    " WHERE invitation_id IN (SELECT x.invitation_id FROM invitations x WHERE x.role_id IS NULL"
    " AND EXISTS (SELECT 1 FROM roles r WHERE r.tenant_id = x.tenant_id AND r.builtin = x.role)"
    " ORDER BY x.invitation_id LIMIT :batch)"
)


def _inspector(ops: Operations) -> sa.Inspector:
    return sa.inspect(ops.get_bind())


def _has_table(ops: Operations, table: str) -> bool:
    return _inspector(ops).has_table(table)


def _columns(ops: Operations, table: str) -> set[str]:
    return {str(c["name"]) for c in _inspector(ops).get_columns(table)}


def _indexes(ops: Operations, table: str) -> set[str]:
    return {str(i["name"]) for i in _inspector(ops).get_indexes(table)}


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["tenant_id"], ["tenants.tenant_id"], name=f"fk_{table}_tenant_id")


def _create_roles(ops: Operations) -> None:
    ops.create_table(
        "roles",
        sa.Column("role_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("builtin", sa.String(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("removed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("role_id"),
        _tenant_fk("roles"),
    )


def _create_role_verbs(ops: Operations) -> None:
    ops.create_table(
        "role_verbs",
        sa.Column("role_id", sa.String(), nullable=False),
        sa.Column("verb", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("role_id", "verb", name="pk_role_verbs"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.role_id"], name="fk_role_verbs_role_id"),
        _tenant_fk("role_verbs"),
    )


def _create_grant_facts(ops: Operations) -> None:
    ops.create_table(
        "grant_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("holder_kind", sa.String(), nullable=False),
        sa.Column("holder_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        sa.Column("role_id", sa.String(), nullable=True),
        sa.Column("set_at", sa.DateTime(), nullable=False),
        sa.Column("set_by", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.role_id"], name="fk_grant_facts_role_id"),
        sa.CheckConstraint("holder_kind IN ('user', 'identity')", name="ck_grant_facts_holder_kind"),
        _tenant_fk("grant_facts"),
    )


_TABLES = (("roles", _create_roles), ("role_verbs", _create_role_verbs), ("grant_facts", _create_grant_facts))


def _drop_batch_copy(ops: Operations, table: str) -> None:
    """Drop the copy a SQLite batch stopped part-way leaves behind, so the next batch can make its own."""
    copy = f"_alembic_tmp_{table}"[:50]
    if _has_table(ops, copy):
        ops.drop_table(copy)


def _add_invitation_columns(ops: Operations) -> Iterator[str]:
    for column in _INVITATION_COLUMNS:
        if column not in _columns(ops, _INVITATIONS):
            ops.add_column(_INVITATIONS, sa.Column(column, sa.String(), nullable=True))
            yield f"add invitations.{column}"


def _batches(bind: sa.Connection, statement: sa.TextClause, **params: object) -> Iterator[int]:
    while written := bind.execute(statement, {**params, "batch": _BATCH}).rowcount:
        yield written


def _up(ops: Operations) -> Iterator[str]:
    """Run the upgrade one change at a time, yielding after each table, column set, index, and backfill batch."""
    for table, create in _TABLES:
        if not _has_table(ops, table):
            create(ops)
            yield f"create {table}"
    for table, name, columns, unique, where in _TABLE_INDEXES:
        if name not in _indexes(ops, table):
            if where is None:
                ops.create_index(name, table, list(columns), unique=unique)
            else:
                condition = sa.text(where)
                ops.create_index(
                    name, table, list(columns), unique=unique, sqlite_where=condition, postgresql_where=condition
                )
            yield f"index {name}"
    yield from _add_invitation_columns(ops)
    for table, name, columns in _REACH_INDEXES:
        if name not in _indexes(ops, table):
            ops.create_index(name, table, list(columns))
            yield f"index {name}"
    bind = ops.get_bind()
    for builtin in _BUILTIN_VERBS:
        for _ in _batches(bind, _SEED_ROLE, builtin=builtin):
            yield f"seed {builtin}"
    for builtin, verbs in _BUILTIN_VERBS.items():
        for verb in verbs:
            for _ in _batches(bind, _SEED_VERB, builtin=builtin, verb=verb):
                yield f"seed {builtin} {verb}"
    for _ in _batches(bind, _CARRY_MEMBERSHIPS):
        yield "carry memberships"
    for _ in _batches(bind, _FILL_INVITATION_ROLES):
        yield "fill invitation roles"


def _guard_legacy_access(ops: Operations, at: datetime) -> None:
    """An older hub treats even guest as tenant-wide. Check before the first drop, including on re-entry."""
    bind = ops.get_bind()
    if not _has_table(ops, "grant_facts"):
        return  # A resumed downgrade already checked access and dropped the grants.
    # Compare only the newest membership and tenant grant, never a superseded role or a project grant.
    assignments = (
        "SELECT m.tenant_id, m.role, (SELECT g.role_id FROM grant_facts g WHERE g.tenant_id = m.tenant_id"
        " AND g.holder_kind = 'user' AND g.holder_id = m.user_id AND g.project_id IS NULL"
        " ORDER BY g.id DESC LIMIT 1) AS role_id FROM membership_facts m WHERE m.role IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM membership_facts later"
        " WHERE later.tenant_id = m.tenant_id AND later.user_id = m.user_id AND later.id > m.id)"
    )
    # SQLite stores whole seconds with .000000; bind the same format so equality means expired.
    now = sa.bindparam("now", at.astimezone(UTC).replace(tzinfo=None), type_=sa.DateTime())
    check_invitations = "project_id" in _columns(ops, _INVITATIONS)
    if check_invitations:
        live = (
            " FROM invitations i WHERE i.expires_at > :now AND NOT EXISTS (SELECT 1 FROM invitation_facts f"
            " WHERE f.tenant_id = i.tenant_id AND f.invitation_id = i.invitation_id)"
        )
        if bind.scalar(sa.text("SELECT 1" + live + " AND i.project_id IS NOT NULL LIMIT 1").bindparams(now)):
            raise RuntimeError("Cannot downgrade: revoke pending project invitations first to avoid tenant-wide access")
        assignments += " UNION SELECT i.tenant_id, i.role, i.role_id" + live

    # The rollback columns say guest for custom roles. Even guest would add fleet:view to a role lacking it.
    query = sa.text(
        f"WITH assigned AS ({assignments})"
        " SELECT DISTINCT a.role, a.role_id, r.builtin, v.verb FROM assigned a"
        " LEFT JOIN roles r ON r.tenant_id = a.tenant_id AND r.role_id = a.role_id AND r.removed_at IS NULL"
        " LEFT JOIN role_verbs v ON v.tenant_id = r.tenant_id AND v.role_id = r.role_id"
    )
    if check_invitations:
        query = query.bindparams(now)
    held: dict[tuple[str, str], set[str]] = {}
    for legacy, role_id, builtin, verb in bind.execute(query):
        if role_id is None:
            raise RuntimeError("Cannot downgrade: remove memberships without a tenant-wide grant first")
        if builtin == "admin":  # The administrator holds every verb without individual rows.
            continue
        verbs = held.setdefault((legacy, role_id), set())
        if verb is not None:
            verbs.add(verb)
    for (legacy, role_id), verbs in held.items():
        if legacy == "admin" or not verbs.issuperset(_BUILTIN_VERBS[legacy]):
            raise RuntimeError(f"Cannot downgrade: legacy {legacy} would widen access for role {role_id}")


def _down(ops: Operations, at: datetime) -> Iterator[str]:
    """Drop what the upgrade added, one piece at a time, each only while it is there."""
    _guard_legacy_access(ops, at)
    for table, name, _ in _REACH_INDEXES:
        if name in _indexes(ops, table):
            ops.drop_index(name, table_name=table)
            yield f"drop {name}"
    present = [c for c in _INVITATION_COLUMNS if c in _columns(ops, _INVITATIONS)]
    if present:
        _drop_batch_copy(ops, _INVITATIONS)
        with ops.batch_alter_table(_INVITATIONS) as batch:
            for column in present:
                batch.drop_column(column)
        yield "drop invitation columns"
    for table, _ in reversed(_TABLES):
        if _has_table(ops, table):
            ops.drop_table(table)
            yield f"drop {table}"


def upgrade() -> None:
    for _ in _up(op):  # pyright: ignore[reportArgumentType]  # alembic's ``op`` proxies an Operations instance.
        pass


def downgrade() -> None:
    for _ in _down(op, migration_clock().now()):  # pyright: ignore[reportArgumentType]
        pass
