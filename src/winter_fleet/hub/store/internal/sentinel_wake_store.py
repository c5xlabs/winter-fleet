"""SQLAlchemy adapter for the wake seam (package-private).

An event queues its wakes with one ``INSERT … SELECT``, so which sentinels it wakes is judged by the statement that
wakes them. Instants arrive already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Integer, Row, String, and_, case, func, literal, or_, true

from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.sentinels import ConversationStop, SentinelLifetime, WakeOutcome
from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.foundation.store.utc import UtcDateTime
from winter_fleet.foundation.trace_ids import StepKey
from winter_fleet.foundation.unrecognized import open_member
from winter_fleet.hub.domain.accountability.model import Subject
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import (
    CloseAnswer,
    HandedWake,
    IHandOverWakes,
    Offer,
    SeatWaiting,
)
from winter_fleet.hub.domain.sentinels.wakes import (
    QUEUE_SHOWN,
    Cause,
    IWriteWakeRepository,
    Seat,
    SeatQueue,
    Wake,
    WakeKind,
)
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_CP_AFTER_EVENT_BEFORE_QUEUE = crashpoint(
    "wake.after-event.before-queue", "an event is written, the wakes it causes are not, and neither is committed"
)

_wakes = s.sentinel_wakes
_kinds = s.sentinel_wake_kinds
_definitions = s.sentinel_definitions
_sentinels = s.sentinels
_identities = s.automation_identities
_grants = s.grant_facts
_roles = s.roles
_verbs = s.role_verbs

#: A wake still in its seat's queue.
_WAITING = _wakes.c.started_at.is_(None)
#: One in no conversation's hand either.
_UNOFFERED = and_(_WAITING, _wakes.c.conversation_id.is_(None))
_INTERVAL = _wakes.c.kind == WakeKind.INTERVAL.value

#: One event's wakes share the first part of an id and end in their sentinel's own last characters.
_SHARED_ID_CHARS = len(IdPrefix.WAKE) + 1 + 18
_OWN_ID_START = len(IdPrefix.SENTINEL) + 1 + 18 + 1


class SentinelWakeStore:
    """Read-write adapter over ``sentinel_wakes``."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    # --- reads ----------------------------------------------------------

    def get(
        self, wake_id: str, *, projects: frozenset[ProjectId] | None, transaction: ReadTransaction | None = None
    ) -> Wake | None:
        with connection_in(self._store, transaction, "get_wake") as conn:
            row = conn.execute(
                self._store.select(_wakes).where(_wakes.c.wake_id == wake_id, _seen(projects))
            ).one_or_none()
        return None if row is None else _wake(row)

    def seats(
        self,
        sentinel_ids: Sequence[str],
        *,
        projects: frozenset[ProjectId] | None,
        transaction: ReadTransaction | None = None,
    ) -> dict[str, list[SeatQueue]]:
        found: dict[str, list[SeatQueue]] = {}
        seat = (_wakes.c.sentinel_id, _wakes.c.project_id)
        with connection_in(self._store, transaction, "wake_seats") as conn:
            for batch in id_batches(sentinel_ids):
                of_batch = and_(_wakes.c.sentinel_id.in_(batch), _seen(projects))
                seats = conn.execute(
                    self._store.select(_wakes, *seat, func.count(case((_WAITING, 1))).label("queued"))
                    .where(of_batch)
                    .group_by(*seat)
                    .order_by(*seat)
                ).all()
                ranked = (
                    self._store.select(
                        _wakes,
                        *_wakes.c,
                        func.row_number()
                        .over(partition_by=seat, order_by=(_wakes.c.queued_at, _wakes.c.wake_id))
                        .label("place"),
                    )
                    .where(of_batch, _WAITING)
                    .subquery()
                )
                waiting: dict[tuple[str, str | None], list[Row[Any]]] = {}
                for row in conn.execute(
                    self._store.select(ranked).where(ranked.c.place <= QUEUE_SHOWN).order_by(ranked.c.place)
                ):
                    waiting.setdefault((row.sentinel_id, row.project_id), []).append(row)
                for row in seats:
                    rows = waiting.get((row.sentinel_id, row.project_id), [])
                    queue = SeatQueue(_seat(row), [_wake(each) for each in rows], row.queued)
                    found.setdefault(row.sentinel_id, []).append(queue)
        return found

    def last_queued(self, seat: Seat, *, transaction: LockedTransaction) -> datetime | None:
        return connection_for(self._store, transaction).scalar(
            self._store.select(_wakes, func.max(_wakes.c.queued_at)).where(
                _wakes.c.sentinel_id == seat.sentinel_id,
                _wakes.c.project_id.is_not_distinct_from(seat.project_id),
                _WAITING,
            )
        )

    # --- writes -----------------------------------------------------------

    def queue(self, cause: Cause, *, at: datetime, transaction: LockedTransaction) -> int:
        d = _definitions.c
        later = _definitions.alias("later")
        later_grant = _grants.alias("later_grant")
        woken = self._store.scope_join(_kinds, _sentinels, _sentinels.c.sentinel_id == _kinds.c.sentinel_id)
        woken = self._store.scope_join(woken, _definitions, d.sentinel_id == _kinds.c.sentinel_id)
        woken = self._store.scope_join(woken, _identities, _identities.c.identity_id == d.identity_id)
        woken = self._store.scope_join(
            woken,
            _grants,
            and_(
                _grants.c.holder_kind == "identity",
                _grants.c.holder_id == _identities.c.identity_id,
                _grants.c.project_id.is_not_distinct_from(_identities.c.project_id),
            ),
        )
        woken = self._store.scope_join(woken, _roles, _roles.c.role_id == _grants.c.role_id)
        reaches: ColumnElement[bool] = _identities.c.project_id.is_(None)
        if cause.project_id is not None:
            reaches = or_(reaches, _identities.c.project_id == cause.project_id)
        shared = Id.mint_at(IdPrefix.WAKE, at).value[:_SHARED_ID_CHARS]
        subject, step = cause.subject, cause.step
        values: dict[str, ColumnElement[Any]] = {
            "wake_id": literal(shared) + func.substr(_sentinels.c.sentinel_id, _OWN_ID_START),
            "sentinel_id": _sentinels.c.sentinel_id,
            "project_id": case(
                (d.lifetime_scope == SentinelLifetime.PROJECT.value, literal(cause.project_id, String)), else_=None
            ),
            "kind": literal(cause.kind.value),
            "event_project_id": literal(cause.project_id, String),
            "subject_kind": literal(None if subject is None else subject.kind, String),
            "subject_id": literal(None if subject is None else subject.id, String),
            "cause_chunk_id": literal(None if step is None else step.chunk_id, String),
            "cause_epoch": literal(None if step is None else step.epoch, Integer),
            "queued_at": literal(at, UtcDateTime),
        }
        chosen = self._store.select(woken, *(value.label(name) for name, value in values.items())).where(
            _kinds.c.kind == cause.kind.value,
            _sentinels.c.removed_at.is_(None),
            ~self._store.exists(later, later.c.sentinel_id == d.sentinel_id, later.c.version > d.version),
            _identities.c.removed_at.is_(None),
            reaches,
            ~self._store.exists(
                later_grant,
                later_grant.c.holder_kind == _grants.c.holder_kind,
                later_grant.c.holder_id == _grants.c.holder_id,
                later_grant.c.project_id.is_not_distinct_from(_grants.c.project_id),
                later_grant.c.id > _grants.c.id,
            ),
            # The admin role carries every verb and stores none.
            or_(
                _roles.c.builtin == Role.ADMIN.value,
                self._store.exists(
                    _verbs, _verbs.c.role_id == _roles.c.role_id, _verbs.c.verb == Permission.FLEET_VIEW.value
                ),
            ),
        )
        conn = connection_for(self._store, transaction)
        _CP_AFTER_EVENT_BEFORE_QUEUE.reached()
        # An insert keeps its row count only when asked to, on psycopg.
        write = self._store.insert_from_select(_wakes, list(values), chosen).execution_options(preserve_rowcount=True)
        return conn.execute(write).rowcount

    def add(self, wake: Wake, *, transaction: LockedTransaction) -> None:
        subject, step = wake.subject, wake.step
        connection_for(self._store, transaction).execute(
            self._store.insert(_wakes).values(
                wake_id=wake.wake_id,
                sentinel_id=wake.seat.sentinel_id,
                project_id=wake.seat.project_id,
                kind=str(wake.kind),
                event_project_id=wake.project_id,
                subject_kind=None if subject is None else subject.kind,
                subject_id=None if subject is None else subject.id,
                cause_chunk_id=None if step is None else step.chunk_id,
                cause_epoch=None if step is None else step.epoch,
                queued_at=wake.queued_at,
            )
        )

    def drop_queued(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        connection_for(self._store, transaction).execute(
            self._store.delete(_wakes).where(_wakes.c.sentinel_id == sentinel_id, _WAITING)
        )

    def interval_waits(self, seat: Seat, *, transaction: LockedTransaction) -> bool:
        waiting = self._store.select(_wakes, _wakes.c.wake_id).where(
            _wakes.c.sentinel_id == seat.sentinel_id,
            _wakes.c.project_id.is_not_distinct_from(seat.project_id),
            _WAITING,
            _INTERVAL,
        )
        return connection_for(self._store, transaction).execute(waiting).first() is not None

    def move_to_projects(
        self, sentinel_id: str, projects: Sequence[ProjectId], *, transaction: LockedTransaction
    ) -> None:
        conn = connection_for(self._store, transaction)
        at_tenant = and_(_wakes.c.sentinel_id == sentinel_id, _wakes.c.project_id.is_(None), _UNOFFERED)
        conn.execute(self._store.delete(_wakes).where(at_tenant, _INTERVAL))
        conn.execute(
            self._store.update(_wakes)
            .where(at_tenant, _wakes.c.event_project_id.is_not(None))
            .values(project_id=_wakes.c.event_project_id)
        )
        # What is left is about no project, so each of them gets a copy.
        left = [_wake(row) for row in conn.execute(self._store.select(_wakes).where(at_tenant))]
        for wake in left:
            for project_id in projects:
                copy = replace(
                    wake,
                    wake_id=Id.mint_at(IdPrefix.WAKE, wake.queued_at).value,
                    seat=Seat(sentinel_id, project_id),
                    project_id=project_id,
                )
                self.add(copy, transaction=transaction)
        conn.execute(self._store.delete(_wakes).where(at_tenant))

    def move_to_tenant(self, sentinel_id: str, *, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        of_sentinel = _wakes.c.sentinel_id == sentinel_id
        at_projects = and_(of_sentinel, _wakes.c.project_id.is_not(None), _UNOFFERED)
        conn.execute(self._store.update(_wakes).where(at_projects, ~_INTERVAL).values(project_id=None))
        # The one in hand first, since it cannot be dropped, then the oldest.
        meeting = conn.scalars(
            self._store.select(_wakes, _wakes.c.wake_id)
            .where(of_sentinel, _INTERVAL, _WAITING, or_(_UNOFFERED, _wakes.c.project_id.is_(None)))
            .order_by(_wakes.c.conversation_id.is_(None), _wakes.c.queued_at, _wakes.c.wake_id)
        ).all()
        if not meeting:
            return
        stays = _wakes.c.wake_id == meeting[0]
        conn.execute(self._store.delete(_wakes).where(of_sentinel, _INTERVAL, _UNOFFERED, ~stays))
        conn.execute(self._store.update(_wakes).where(stays).values(project_id=None, event_project_id=None))


class WakeHandOverStore:
    """Moves wakes through conversations: offered, started, closed, or back to their place. A wake is waiting until it
    starts, and in a conversation's hand from its offer to its close."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    # --- reads ----------------------------------------------------------

    def waiting_seats(self) -> list[SeatWaiting]:
        seat = (_wakes.c.sentinel_id, _wakes.c.project_id)
        first = (_wakes.c.queued_at, _wakes.c.wake_id)
        ranked = (
            self._store.select(
                _wakes,
                *seat,
                *first,
                func.row_number().over(partition_by=seat, order_by=first).label("place"),
                func.count(case((_wakes.c.conversation_id.is_(None), 1))).over(partition_by=seat).label("unoffered"),
            )
            .where(_WAITING)
            .subquery()
        )
        with self._store.read("waiting_wake_seats") as conn:
            rows = conn.execute(
                self._store.select(ranked).where(ranked.c.place == 1).order_by(ranked.c.queued_at, ranked.c.wake_id)
            ).all()
        return [SeatWaiting(_seat(row), row.queued_at, row.unoffered) for row in rows]

    def handed(self, wake_id: str, *, transaction: LockedTransaction) -> HandedWake | None:
        return self._handed(transaction, _wakes.c.wake_id == wake_id, _wakes.c.conversation_id.is_not(None))

    def in_hand(self, conversation_id: str, *, transaction: LockedTransaction) -> HandedWake | None:
        return self._handed(transaction, _wakes.c.conversation_id == conversation_id, _wakes.c.closed_at.is_(None))

    def _handed(self, transaction: LockedTransaction, *where: ColumnElement[bool]) -> HandedWake | None:
        row = connection_for(self._store, transaction).execute(self._store.select(_wakes).where(*where)).one_or_none()
        if row is None:
            return None
        return HandedWake(
            wake=_wake(row),
            conversation_id=row.conversation_id,
            started_at=row.started_at,
            limit_at=row.limit_at,
            closed_at=row.closed_at,
            answer=None if row.close_answer is None else _answer(json.loads(row.close_answer)),
        )

    def offered(self, answer: CloseAnswer, *, transaction: LockedTransaction) -> Offer | None:
        if answer.next is None:
            return None
        row = (
            connection_for(self._store, transaction)
            .execute(self._store.select(_wakes).where(_wakes.c.wake_id == answer.next))
            .one()
        )
        return Offer(_wake(row), answer.behind)

    # --- writes -----------------------------------------------------------

    def offer_first(
        self, seat: Seat, conversation_id: str, *, at: datetime, transaction: LockedTransaction
    ) -> Offer | None:
        conn = connection_for(self._store, transaction)
        queued = and_(
            _wakes.c.sentinel_id == seat.sentinel_id,
            _wakes.c.project_id.is_not_distinct_from(seat.project_id),
            _WAITING,
            _wakes.c.conversation_id.is_(None),
        )
        row = conn.execute(
            self._store.select(_wakes).where(queued).order_by(_wakes.c.queued_at, _wakes.c.wake_id).limit(1)
        ).one_or_none()
        if row is None:
            return None
        self._set(transaction, row.wake_id, conversation_id=conversation_id, offered_at=at)
        behind = conn.scalar(self._store.select(_wakes, func.count()).where(queued))
        return Offer(_wake(row), behind or 0)

    def start(self, wake_id: str, *, at: datetime, limit_at: datetime, transaction: LockedTransaction) -> None:
        self._set(transaction, wake_id, started_at=at, limit_at=limit_at)

    def close(self, wake_id: str, *, at: datetime, outcome: WakeOutcome, transaction: LockedTransaction) -> None:
        self._set(transaction, wake_id, closed_at=at, outcome=outcome.value)

    def record_answer(self, wake_id: str, answer: CloseAnswer, *, transaction: LockedTransaction) -> None:
        stored = {"next": answer.next, "behind": answer.behind, "stop": answer.stop}
        self._set(transaction, wake_id, close_answer=json.dumps(stored))

    def requeue(self, wake_id: str, *, transaction: LockedTransaction) -> None:
        self._set(transaction, wake_id, conversation_id=None, offered_at=None)

    def _set(self, transaction: LockedTransaction, wake_id: str, **values: object) -> None:
        connection_for(self._store, transaction).execute(
            self._store.update(_wakes).where(_wakes.c.wake_id == wake_id).values(**values)
        )


def _answer(stored: dict[str, Any]) -> CloseAnswer:
    stop = stored["stop"]
    return CloseAnswer(stored["next"], stored["behind"], None if stop is None else ConversationStop(stop))


def _seen(projects: frozenset[ProjectId] | None) -> ColumnElement[bool]:
    """The wakes of events in ``projects``, and those about nothing in any project; every wake for ``None``."""
    if projects is None:
        return true()
    about_nothing = and_(_wakes.c.event_project_id.is_(None), _wakes.c.subject_id.is_(None))
    return or_(_wakes.c.event_project_id.in_(sorted(projects)), about_nothing)


def _seat(row: Row[Any]) -> Seat:
    return Seat(row.sentinel_id, None if row.project_id is None else ProjectId(row.project_id))


def _wake(row: Row[Any]) -> Wake:
    return Wake(
        wake_id=row.wake_id,
        seat=_seat(row),
        kind=open_member(WakeKind, row.kind),
        project_id=None if row.event_project_id is None else ProjectId(row.event_project_id),
        subject=None if row.subject_id is None else Subject(row.subject_kind, row.subject_id, row.subject_id),
        step=None if row.cause_chunk_id is None else StepKey.attempt(row.cause_chunk_id, row.cause_epoch),
        queued_at=row.queued_at,
    )


_hand_over_conform: type[IHandOverWakes] = WakeHandOverStore
_wakes_conform: type[IWriteWakeRepository] = SentinelWakeStore
