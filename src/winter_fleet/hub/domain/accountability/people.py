"""The person a record answers to, as every reader takes it: the newest stored fact, or the operator while sign-in is
off."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.domain.accountability.model import UNNAMED_PERSON, Accountable, Subject
from winter_fleet.hub.domain.accountability.ports import IReadAccountableRepository
from winter_fleet.hub.domain.kernel.transactions import ReadTransaction


@domain_model
@dataclass(frozen=True)
class SignInMode:
    """Whether people sign in to this hub."""

    on: bool


class AccountablePeople:
    """Who records answer to. With sign-in off that is always the operator, whatever is stored."""

    def __init__(self, *, facts: IReadAccountableRepository, sign_in: SignInMode) -> None:
        self._facts = facts
        self._sign_in = sign_in

    @property
    def signed_in(self) -> bool:
        return self._sign_in.on

    def absent_since(
        self, user_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, datetime | None]:
        """With sign-in off, nothing waits for membership."""
        return self._facts.absent_since(user_ids, transaction=transaction) if self.signed_in and user_ids else {}

    def awaiting(self, kind: str, subject_ids: Sequence[str]) -> dict[str, datetime | None]:
        """When each still-active subject lost its person, keyed by subject id."""
        if not self.signed_in or not subject_ids:
            return {}
        people = self.people_of(kind, subject_ids)
        absent = self.absent_since(list(people.values()))
        return {key: absent[user] for key, user in people.items() if user in absent}

    def history_of(self, subject: Subject, *, transaction: ReadTransaction) -> Sequence[Accountable]:
        """Recorded assignments, newest first, independent of the current sign-in mode."""
        return self._facts.history_of(subject, transaction=transaction)

    def current_from_history(self, history: Sequence[Accountable]) -> str:
        """Resolve the current person from a newest-first history already read for detail."""
        return history[0].user_id if self._sign_in.on and history else UNNAMED_PERSON

    def person_of(self, subject: Subject, *, transaction: ReadTransaction | None = None) -> str:
        """The user id ``subject`` answers to; one with no fact answers to the operator."""
        return self.people_of(subject.kind, [subject.id], transaction=transaction)[subject.id]

    def people_of(
        self, kind: str, subject_ids: Sequence[str], *, transaction: ReadTransaction | None = None
    ) -> dict[str, str]:
        """:meth:`person_of` each of ``subject_ids`` of ``kind``, by id, in one read."""
        found = self._facts.in_force(kind, subject_ids, transaction=transaction) if self._sign_in.on else {}
        return {each: found[each].user_id if each in found else UNNAMED_PERSON for each in subject_ids}
