"""Who acts in a test, who its records answer to, and in-memory repositories recording what a service wrote."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.hub.auth.reach import EVERY_VERB, Principal, Session
from winter_fleet.hub.domain.accountability.model import Accountable, Act, AnswersTo, Subject, ViaKind
from winter_fleet.hub.domain.accountability.ports import (
    ActFilter,
    ActPage,
    AgentActors,
    IWriteAccountableRepository,
    IWriteActRepository,
    KnownActor,
    NamedActor,
)
from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId


def person(user_id: str = "usr_test") -> Principal:
    """A signed-in person holding every verb across the tenant."""
    return Principal(user_id=user_id, via=Session(), identity=None, reach=EVERY_VERB, hub_permissions=frozenset())


#: Who a chunk seeded past its service answers to.
ANSWERS_TO = AnswersTo("usr_test", AccountableCause.INGESTED)


class RecordedActs:
    """Keeps each act it is handed, oldest first."""

    def __init__(self) -> None:
        self.acts: list[Act] = []

    @property
    def kinds(self) -> list[str]:
        return [act.kind for act in self.acts]

    def acts_of_wakes(
        self, wake_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, list[Act]]:
        raise NotImplementedError

    def chunk_acts(self, chunk_id: str, *, cursor: str | None, limit: int) -> ActPage:
        return self.matching_acts(ActFilter(chunk_id=chunk_id), cursor=cursor, limit=limit)

    def matching_acts(self, selection: ActFilter, *, cursor: str | None, limit: int) -> ActPage:
        def target(act: Act) -> str | None:
            if (selection.via or selection.identity_id) and act.via == ViaKind.AGENT:
                return act.chunk_id or act.via_id
            return act.chunk_id

        rows = [
            act
            for act in reversed(self.acts)
            if (selection.project is None or selection.project == act.project_id)
            and (selection.chunk_id is None or selection.chunk_id == target(act))
            and (not selection.via or act.via in selection.via)
            and (selection.via_id is None or selection.via_id == act.via_id)
            and (selection.sentinel_id is None or (act.sentinel and act.sentinel.sentinel_id == selection.sentinel_id))
            and (selection.identity_id is None or (act.identity and act.identity[0] == selection.identity_id))
            and (selection.since is None or selection.since <= act.at)
            and (selection.until is None or act.at < selection.until)
        ]
        if cursor is not None:
            try:
                rows = rows[[act.act_id for act in rows].index(cursor) + 1 :]
            except ValueError as exc:
                raise MalformedCursor(cursor) from exc
        if limit == 0:
            return ActPage(acts=[], linked_chunks={}, next_cursor=None)
        links = {act.act_id: chunk for act in rows[:limit] if (chunk := target(act)) is not None}
        return ActPage(
            acts=rows[:limit], linked_chunks=links, next_cursor=rows[limit - 1].act_id if len(rows) > limit else None
        )

    def actors(self, project: ProjectId | None) -> Sequence[KnownActor]:
        visible = [act for act in self.acts if project is None or act.project_id == project]
        identities = dict(act.identity for act in visible if act.identity)
        keys = {act.via_id: act.via_name for act in visible if act.via is ViaKind.KEY and act.via_id is not None}
        actors: list[KnownActor] = [NamedActor("identity", *identity) for identity in identities.items()]
        actors.extend(NamedActor("key", *key) for key in keys.items())
        if any(act.via is ViaKind.AGENT for act in visible):
            actors.append(AgentActors())
        return actors

    def record(self, act: Act, *, transaction: LockedTransaction) -> None:
        self.acts.append(act)


_recorded_acts_conform: type[IWriteActRepository] = RecordedActs


class RecordedPeople:
    """Keeps each accountable fact it is handed, oldest first, with the act it names."""

    def __init__(self) -> None:
        self.facts: list[tuple[Accountable, str | None]] = []

    def history_of(self, subject: Subject, *, transaction: ReadTransaction) -> list[Accountable]:
        return [
            fact
            for fact, _ in reversed(self.facts)
            if fact.subject.kind == subject.kind and fact.subject.id == subject.id
        ]

    def absent_since(
        self, user_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, datetime | None]:
        return {}

    def in_force(
        self, kind: str, subject_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, Accountable]:
        return {
            fact.subject.id: fact
            for fact, _ in self.facts
            if fact.subject.kind == kind and fact.subject.id in subject_ids
        }

    def record(
        self,
        accountable: Accountable,
        *,
        project_id: ProjectId | None,
        act_id: str | None,
        transaction: LockedTransaction,
    ) -> None:
        self.facts.append((accountable, act_id))


_recorded_people_conform: type[IWriteAccountableRepository] = RecordedPeople
