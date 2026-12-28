"""Record an act on the tenant connection pinned to an identity unit of work."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import CADENCE, CHUNK, Accountable, Act, Subject, act_by
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.accountable_rows import adopt_operator_work
from winter_fleet.hub.store.internal.accountable_store import AccountableStore
from winter_fleet.hub.store.internal.act_store import pinned_act_writer
from winter_fleet.hub.store.internal.chunk_rows import ephemeral_ids_select
from winter_fleet.hub.store.internal.chunk_terminal_predicates import chunk_is_terminal
from winter_fleet.hub.store.internal.newest_fact import newest_retired_select
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, tenant_transactions


def record_identity_act(store: ScopedConnections, act: Act) -> None:
    with tenant_transactions(store).begin() as transaction:
        pinned_act_writer(store).record(act, transaction=transaction.lock_set())


def adopt_identity_work(store: ScopedConnections, user_id: str, *, at: datetime) -> None:
    """Adopt the operator's work on the identity transaction's pinned tenant connection."""
    adopt_operator_work(store, user_id, at=at)


def _unfinished(store: ScopedConnections, source: str, kind: str) -> sa.Select[Any]:
    """Counts and moves use the same eligibility predicate, always testing the owner after ranking facts."""
    facts = s.accountable_facts
    c = facts.c
    newest = store.select(facts, sa.func.max(c.id)).where(c.subject_kind == kind).group_by(c.subject_id)
    if kind == CADENCE:
        lifecycle = s.cadence_lifecycle_facts
        retired = newest_retired_select(store, lifecycle, lifecycle.c.cadence_id)
        eligible = c.subject_id.not_in(retired)
        name = (
            store.select(s.cadences, s.cadences.c.slug).where(s.cadences.c.cadence_id == c.subject_id).scalar_subquery()
        )
    else:
        eligible = c.subject_id.not_in(ephemeral_ids_select(store)) & ~chunk_is_terminal(store, c.subject_id)
        name = c.subject_id
    return store.select(facts, c.id, c.subject_id, c.project_id, name.label("name")).where(
        c.id.in_(newest), c.user_id == source, eligible
    )


def count_work(store: ScopedConnections, source: str, kind: str) -> int:
    with store.read("count_member_work") as conn:
        return conn.execute(
            _unfinished(store, source, kind).with_only_columns(sa.func.count(s.accountable_facts.c.id))
        ).scalar_one()


def move_work(store: ScopedConnections, actor: Principal, source: str, target: str, kind: str, at: datetime) -> int:
    """One batch on the identity unit's pinned connection. The tenant lock precedes selection and minting."""
    query = _unfinished(store, source, kind).order_by(s.accountable_facts.c.id.desc())
    with store.write("select_handover_batch") as conn:
        ids = [row.subject_id for row in conn.execute(query.limit(200))]
    if not ids:
        return 0
    with tenant_transactions(store).begin() as transaction:
        locked = transaction.lock_chunks(ids if kind == CHUNK else [])
        conn = connection_for(store, locked)
        rows = conn.execute(query.where(s.accountable_facts.c.subject_id.in_(ids))).all()
        acts = pinned_act_writer(store)
        people = AccountableStore(store)
        for row in rows:
            subject = Subject(kind, row.subject_id, row.name)
            project = ProjectId(row.project_id)
            act = act_by(
                actor,
                f"{kind}.handover",
                Permission.USER_MANAGE,
                subject,
                project_id=project,
                chunk_id=row.subject_id if kind == CHUNK else None,
                at=at,
            )
            people.record(
                Accountable(subject, target, AccountableCause.HANDED_OVER, at),
                project_id=project,
                act_id=act.act_id,
                transaction=locked,
            )
            acts.record(act, transaction=locked)
        return len(rows)


def withdraw_starts(store: ScopedConnections, source: str, at: datetime) -> None:
    """Withdraw paused, unleased runner visits on the removal's pinned tenant connection."""
    v, n, p = s.step_starts.c, s.graph_nodes.c, s.chunk_pause_facts.c
    owned = _unfinished(store, source, CHUNK).with_only_columns(s.accountable_facts.c.subject_id)
    paused = (
        store.select(s.chunk_pause_facts, p.paused)
        .where(p.chunk_id == v.chunk_id)
        .order_by(p.set_at.desc(), p.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    runners = store.select(s.graph_nodes, n.node_id).where(n.executor == "runner")
    eligible = (
        v.chunk_id.in_(owned)
        & v.node_id.in_(runners)
        & v.ended_at.is_(None)
        & v.lease_state.is_(None)
        & paused.is_(True)
    )
    with store.write("select_paused_starts") as conn:
        ids = list(conn.execute(store.select(s.step_starts, v.chunk_id).where(eligible)).scalars())
    if ids:
        with tenant_transactions(store).begin() as transaction:
            conn = connection_for(store, transaction.lock_chunks(ids))
            conn.execute(
                store.update(s.step_starts)
                .where(eligible & v.chunk_id.in_(ids))
                .values(ended_at=at, lease_state="withdrawn")
            )
