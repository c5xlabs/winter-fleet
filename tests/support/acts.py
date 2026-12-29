"""Who acts in a test, who its records answer to, and in-memory repositories recording what a service wrote."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.hub.auth.reach import EVERY_VERB, Principal, Session
from winter_fleet.hub.domain.accountability.model import Accountable, Act, AnswersTo, Subject
from winter_fleet.hub.domain.accountability.ports import ActPage, IWriteAccountableRepository, IWriteActRepository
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

    def chunk_acts(self, chunk_id: str, *, cursor: str | None, limit: int) -> ActPage:
        newest_first = [act for act in reversed(self.acts) if act.chunk_id == chunk_id]
        return ActPage(acts=newest_first[:limit], next_cursor=None)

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
