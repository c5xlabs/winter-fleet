"""SQLAlchemy adapter for the act seam (package-private).

Append-only: each act is one ``acts`` row, written on the connection of the change it names and never updated. Its
instant arrives already stamped (``bzh:injected-clock``)."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Row

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.domain.accountability.model import Act, SentinelAct, Subject, ViaKind
from winter_fleet.hub.domain.accountability.ports import (
    ActFilter,
    ActPage,
    AgentActors,
    IWriteActRepository,
    KnownActor,
    NamedActor,
)
from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_CP_AFTER_CHANGE_BEFORE_ACT = crashpoint(
    "act.after-change.before-record", "a change is written, its act is not, and neither is committed"
)

_t = s.acts

#: How the software that works for people comes: what the feed's ``agents`` takes together.
_AGENTS = (ViaKind.AGENT, ViaKind.SENTINEL)


class ActStore:
    """Read-write adapter over ``acts``."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def chunk_acts(self, chunk_id: str, *, cursor: str | None, limit: int) -> ActPage:
        return self.matching_acts(ActFilter(chunk_id=chunk_id), cursor=cursor, limit=limit)

    def actors(self, project: ProjectId | None) -> list[KnownActor]:
        # Channel presence is independent of which channel last used each identity.
        agents = self._store.select(_t, _t.c.via).where(_t.c.via.in_(_AGENTS)).limit(1)
        if project is not None:
            agents = agents.where(_t.c.project_id == project)
        identities = self._latest_names(project, _t.c.identity_id, _t.c.identity_name)
        keys = self._latest_names(project, _t.c.via_id, _t.c.via_name, via=ViaKind.KEY)
        sentinels = self._latest_names(project, _t.c.sentinel_id, _t.c.via_name)
        with self._store.read("actors") as conn:
            choices: list[KnownActor] = [NamedActor("identity", row.id, row.name) for row in conn.execute(identities)]
            choices.extend(NamedActor("key", row.id, row.name) for row in conn.execute(keys))
            choices.extend(NamedActor("sentinel", row.id, row.name) for row in conn.execute(sentinels))
            if conn.scalar(agents) is not None:
                choices.append(AgentActors())
            return choices

    def _latest_names(
        self,
        project: ProjectId | None,
        actor_id: sa.Column[Any],
        name: sa.Column[Any],
        *,
        via: ViaKind | None = None,
    ) -> sa.Select[Any]:
        """Each distinct ``actor_id`` with the ``name`` its newest act carries."""
        matching = [_t.c.project_id == project] if project is not None else []
        if via is not None:
            matching.append(_t.c.via == via)
        # Seek once per visible actor, rather than testing each historical row for a newer rival.
        visible = (
            self._store.select(_t, actor_id.label("id")).where(actor_id.is_not(None), *matching).distinct().subquery()
        )
        latest = self._store.select(_t, _t.c.act_id).where(actor_id == visible.c.id, *matching)
        newest = latest.order_by(_t.c.at.desc(), _t.c.act_id.desc()).limit(1).correlate(visible).scalar_subquery()
        return self._store.select(
            self._store.scope_join(visible, _t, _t.c.act_id == newest), actor_id.label("id"), name.label("name")
        )

    def matching_acts(self, selection: ActFilter, *, cursor: str | None, limit: int) -> ActPage:
        if limit < 0 or (limit == 0 and cursor is None):
            raise ValueError("a zero limit is only valid for cursor validation; negative limits are invalid")
        # The actor feed links non-chunk work to the agent's own visible chunk. A chunk's
        # history still includes only acts on that chunk, not every act its agent performed.
        chunk = _t.c.chunk_id
        if selection.via or selection.identity_id is not None:
            visible = self._store.exists(s.chunks, s.chunks.c.chunk_id == _t.c.via_id)
            source = sa.case((sa.and_(_t.c.via == ViaKind.AGENT, visible), _t.c.via_id))
            chunk = sa.func.coalesce(chunk, source)
        page = self._store.select(_t, _t, chunk.label("linked_chunk"))
        if selection.chunk_id is not None:
            page = page.where(chunk == selection.chunk_id)
        if selection.project is not None:
            page = page.where(_t.c.project_id == selection.project)
        if selection.via:
            page = page.where(_t.c.via.in_(selection.via))
        if selection.via_id is not None:
            page = page.where(_t.c.via_id == selection.via_id)
        if selection.identity_id is not None:
            page = page.where(_t.c.identity_id == selection.identity_id)
        if selection.sentinel_id is not None:
            page = page.where(_t.c.sentinel_id == selection.sentinel_id)
        if selection.since is not None:
            page = page.where(_t.c.at >= selection.since)
        if selection.until is not None:
            page = page.where(_t.c.at < selection.until)
        with self._store.read("matching_acts") as conn:
            if cursor is not None:
                after = conn.execute(page.with_only_columns(_t.c.at).where(_t.c.act_id == cursor)).scalar_one_or_none()
                if after is None:
                    raise MalformedCursor(cursor)
                if limit == 0:
                    return ActPage(acts=[], linked_chunks={}, next_cursor=None)
                page = page.where(sa.or_(_t.c.at < after, sa.and_(_t.c.at == after, _t.c.act_id < cursor)))
            rows = conn.execute(page.order_by(_t.c.at.desc(), _t.c.act_id.desc()).limit(limit + 1)).all()
        acts = [_act(row) for row in rows[:limit]]
        links = {row.act_id: row.linked_chunk for row in rows[:limit] if row.linked_chunk is not None}
        return ActPage(acts=acts, linked_chunks=links, next_cursor=acts[-1].act_id if len(rows) > limit else None)

    def acts_of_wakes(
        self, wake_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, list[Act]]:
        found: dict[str, list[Act]] = {}
        with connection_in(self._store, transaction, "acts_of_wakes") as conn:
            for batch in id_batches(wake_ids):
                query = (
                    self._store.select(_t)
                    .where(_t.c.via == ViaKind.SENTINEL, _t.c.via_id.in_(batch))
                    .order_by(_t.c.at, _t.c.act_id)
                )
                for row in conn.execute(query):
                    found.setdefault(row.via_id, []).append(_act(row))
        return found

    def record(self, act: Act, *, transaction: LockedTransaction) -> None:
        conn = connection_for(self._store, transaction)
        _CP_AFTER_CHANGE_BEFORE_ACT.reached()
        identity_id, identity_name = act.identity if act.identity is not None else (None, None)
        conn.execute(
            self._store.insert(_t).values(
                act_id=act.act_id,
                at=act.at,
                kind=act.kind,
                verb=None if act.verb is None else str(act.verb),
                project_id=act.project_id,
                subject_kind=act.subject.kind,
                subject_id=act.subject.id,
                subject_name=act.subject.name,
                chunk_id=act.chunk_id,
                user_id=act.user_id,
                identity_id=identity_id,
                identity_name=identity_name,
                via=str(act.via),
                via_id=act.via_id,
                via_name=act.via_name,
                sentinel_id=None if act.sentinel is None else act.sentinel.sentinel_id,
                conversation_id=None if act.sentinel is None else act.sentinel.conversation_id,
                call_id=None if act.sentinel is None else act.sentinel.call_id,
            )
        )


def pinned_act_writer(connections: ScopedConnections) -> IWriteActRepository:
    """An identity unit needs its own writer over its pinned connection, not the tenant's shared adapter."""
    return ActStore(connections)


def _known[E: StrEnum](vocabulary: type[E], name: str) -> E | Unrecognized:
    try:
        return vocabulary(name)
    except ValueError:
        return Unrecognized(name)


def _act(row: Row[Any]) -> Act:
    return Act(
        act_id=row.act_id,
        at=row.at,
        kind=row.kind,
        verb=None if row.verb is None else _known(Permission, row.verb),
        project_id=None if row.project_id is None else ProjectId(row.project_id),
        subject=Subject(kind=row.subject_kind, id=row.subject_id, name=row.subject_name),
        chunk_id=row.chunk_id,
        user_id=row.user_id,
        identity=None if row.identity_id is None else (row.identity_id, row.identity_name),
        via=_known(ViaKind, row.via),
        via_id=row.via_id,
        via_name=row.via_name,
        sentinel=None if row.sentinel_id is None else SentinelAct(row.sentinel_id, row.conversation_id, row.call_id),
    )


_acts_conform: type[IWriteActRepository] = ActStore
