"""Record an act on the tenant connection pinned to an identity unit of work."""

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import CADENCE, CHUNK, Accountable, Act, Subject, act_by
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.model import SENTINEL
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.accountable_rows import adopt_operator_work, insert_accountable
from winter_fleet.hub.store.internal.act_store import pinned_act_writer
from winter_fleet.hub.store.internal.chunk_rows import ephemeral_ids_select
from winter_fleet.hub.store.internal.chunk_terminal_predicates import chunk_is_terminal
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, tenant_transactions


def record_identity_act(store: ScopedConnections, act: Act, *, transaction: LockedTransaction | None = None) -> None:
    """Join the change's tenant transaction, or use the identity unit's pinned connection."""
    if transaction is not None:
        pinned_act_writer(store).record(act, transaction=transaction)
        return
    with tenant_transactions(store).begin() as unit:
        pinned_act_writer(store).record(act, transaction=unit.lock_set())


def adopt_identity_work(store: ScopedConnections, user_id: str, *, at: datetime) -> None:
    """Adopt the operator's work on the identity transaction's pinned tenant connection."""
    adopt_operator_work(store, user_id, at=at)


def _unfinished(store: ScopedConnections, source: str, kind: str) -> sa.Select[Any]:
    """Counts and moves use the same eligibility predicate, always testing the owner after ranking facts."""
    facts = s.accountable_facts
    c = facts.c
    newest = store.select(facts, sa.func.max(c.id)).where(c.subject_kind == kind).group_by(c.subject_id)
    if kind == CADENCE:
        # Retirement only suspends minting. A cadence can be enabled again under its new owner.
        cadence = store.select(s.cadences, s.cadences.c.slug).where(s.cadences.c.cadence_id == c.subject_id)
        eligible = cadence.exists()
        name = cadence.scalar_subquery()
    elif kind == SENTINEL:
        # A paused one still queues its wakes; only removing it finishes it.
        sentinel = store.select(s.sentinels, s.sentinels.c.name).where(
            s.sentinels.c.sentinel_id == c.subject_id, s.sentinels.c.removed_at.is_(None)
        )
        eligible = sentinel.exists()
        name = sentinel.scalar_subquery()
    else:
        eligible = c.subject_id.not_in(ephemeral_ids_select(store)) & ~chunk_is_terminal(store, c.subject_id)
        name = c.subject_id
    return store.select(facts, c.id, c.subject_id, c.project_id, name.label("name")).where(
        c.id.in_(newest), c.user_id == source, eligible
    )


def identity_work(store: ScopedConnections, identities: set[str], at: datetime) -> list[tuple[str, str, str, str]]:
    """Identity references from unfinished work, cadences and live keys in this transaction."""
    if not identities:
        return []
    c = s.chunks.c
    d = s.cadences.c
    chunks = (
        store.select(s.chunks, c.run_as_identity_id, c.chunk_id)
        .where(
            c.run_as_identity_id.in_(identities),
            c.chunk_id.not_in(ephemeral_ids_select(store)),
            ~chunk_is_terminal(store, c.chunk_id),
        )
        .order_by(c.chunk_id)
    )
    cadences = (
        store.select(s.cadences, d.run_as_identity_id, d.cadence_id, d.slug)
        .where(d.run_as_identity_id.in_(identities))
        .order_by(d.slug)
    )
    k = s.access_keys.c
    keys = (
        store.select(s.access_keys, k.identity_id, k.key_id, k.name)
        .where(k.identity_id.in_(identities), k.ended_at.is_(None), k.expires_at > at)
        .order_by(k.key_id)
    )
    with store.read("identity_work") as conn:
        return [
            *((row.run_as_identity_id, CHUNK, row.chunk_id, row.chunk_id) for row in conn.execute(chunks)),
            *((row.run_as_identity_id, CADENCE, row.cadence_id, row.slug) for row in conn.execute(cadences)),
            *((row.identity_id, "key", row.key_id, row.name) for row in conn.execute(keys)),
        ]


def count_work(store: ScopedConnections, source: str, kind: str) -> int:
    with store.read("count_member_work") as conn:
        return conn.execute(
            _unfinished(store, source, kind).with_only_columns(sa.func.count(s.accountable_facts.c.id))
        ).scalar_one()


def _choices(store: ScopedConnections, kind: str) -> sa.Select[Any]:
    """Whom each record of ``kind`` runs as. A sentinel always runs as the identity its newest definition names."""
    if kind == SENTINEL:
        d = s.sentinel_definitions.c
        rival = s.sentinel_definitions.alias("later")
        later = store.exists(rival, rival.c.sentinel_id == d.sentinel_id, rival.c.version > d.version)
        return store.select(
            s.sentinel_definitions,
            d.sentinel_id.label("work_id"),
            sa.literal("identity").label("run_as"),
            d.identity_id.label("run_as_identity_id"),
        ).where(~later)
    work = s.chunks if kind == CHUNK else s.cadences
    key = work.c.chunk_id if kind == CHUNK else work.c.cadence_id
    return store.select(work, key.label("work_id"), work.c.run_as, work.c.run_as_identity_id)


def _with_choices(store: ScopedConnections, query: sa.Select[Any], kind: str) -> sa.Select[Any]:
    choices = _choices(store, kind).subquery()
    joined = query.join(choices, choices.c.work_id == s.accountable_facts.c.subject_id)
    return joined.add_columns(choices.c.run_as, choices.c.run_as_identity_id)


def handover_choices(store: ScopedConnections, source: str, kinds: Iterable[str]) -> set[tuple[str, str | None]]:
    choices: set[tuple[str, str | None]] = set()
    with store.read("handover_choices") as conn:
        for kind in kinds:
            work = _with_choices(store, _unfinished(store, source, kind), kind).subquery()
            choices.update(
                (row.run_as, row.run_as_identity_id)
                for row in conn.execute(sa.select(work.c.run_as, work.c.run_as_identity_id).distinct())
            )
    return choices


def move_work(
    store: ScopedConnections,
    actor: Principal,
    source: str,
    target: Principal,
    kind: str,
    at: datetime,
    check: Callable[[set[tuple[str, str | None]]], None],
) -> int:
    """One batch on the identity unit's pinned connection. The tenant lock precedes selection and minting."""
    query = _unfinished(store, source, kind).order_by(s.accountable_facts.c.id.desc())
    with store.write("select_handover_batch") as conn:
        ids = [row.subject_id for row in conn.execute(query.limit(200))]
    if not ids:
        return 0
    with tenant_transactions(store).begin() as transaction:
        locked = transaction.lock_chunks(ids if kind == CHUNK else [])
        conn = connection_for(store, locked)
        batch = _with_choices(store, query.where(s.accountable_facts.c.subject_id.in_(ids)), kind)
        rows = conn.execute(batch).all()
        check({(row.run_as, row.run_as_identity_id) for row in rows})
        acts = pinned_act_writer(store)
        for row in rows:
            subject = Subject(kind, row.subject_id, row.name)
            project = None if row.project_id is None else ProjectId(row.project_id)
            act = act_by(
                actor,
                f"{kind}.handover",
                Permission.USER_MANAGE,
                subject,
                project_id=project,
                chunk_id=row.subject_id if kind == CHUNK else None,
                at=at,
            )
            insert_accountable(
                conn,
                Accountable(subject, target.user_id, AccountableCause.HANDED_OVER, at),
                project_id=project,
                act_id=act.act_id,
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
