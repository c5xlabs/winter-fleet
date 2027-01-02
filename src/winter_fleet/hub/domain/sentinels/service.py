"""Defining, changing, pausing, waking, and removing sentinels, and reading them.

Every change re-reads the sentinel, the identities, and the caller's grants inside its unit, which holds the tenant's
lock as an identity's change and a grant's do, so none of them moves between the check and the write."""

from __future__ import annotations

from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.accountable_causes import AccountableCause
from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd, SentinelLifetime, SentinelOutcome
from winter_fleet.hub.auth.grants import VerbLacked, acting_refusal, holding
from winter_fleet.hub.auth.reach import EMPTY_REACH, TENANT, AutomationIdentity, Principal, Tenant
from winter_fleet.hub.domain.accountability.model import (
    Accountable,
    Act,
    act_by,
)
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.accountability.ports import IReadMembers, IWriteAccountableRepository, IWriteActRepository
from winter_fleet.hub.domain.kernel.transactions import (
    IHubReadUnits,
    IHubTransactions,
    LockedTransaction,
    ReadTransaction,
)
from winter_fleet.hub.domain.leases.model import lease_lock
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import IWriteConversationRepository, seat_lease
from winter_fleet.hub.domain.sentinels.definition import DefinitionFault, SentinelDefinition, parse
from winter_fleet.hub.domain.sentinels.ending import ConversationEnding
from winter_fleet.hub.domain.sentinels.model import (
    SENTINEL,
    Active,
    ActsAs,
    DefinitionMoved,
    DefinitionRefused,
    PauseCause,
    Paused,
    Sentinel,
    SentinelListing,
    SentinelMissing,
    WakeMissing,
    WakeRefused,
    unserved,
    views,
)
from winter_fleet.hub.domain.sentinels.moving import WakeMoving
from winter_fleet.hub.domain.sentinels.notes import (
    NOTES_MAX_BYTES,
    IWriteNotesRepository,
    Notes,
    NotesMoved,
    SeatRefused,
    fitting,
    widest,
)
from winter_fleet.hub.domain.sentinels.ports import (
    IReadSentinelIdentities,
    IReadSentinelRepository,
    IWriteSentinelRepository,
)
from winter_fleet.hub.domain.sentinels.wakes import (
    IReadWakeRepository,
    IWriteWakeRepository,
    Seat,
    SeatQueue,
    Wake,
    WakeKind,
)

_CP_AFTER_SCOPE_BEFORE_MOVE = crashpoint(
    "sentinel.rescope.after-definition.before-move",
    "a definition with another lifetime scope is written, its waiting wakes are not moved, and neither is committed",
)


@domain_model
@dataclass(frozen=True)
class Defined:
    """What giving a definition did, or on a dry run would do. ``sentinel_id`` is ``None`` when a dry run found nothing
    to change yet: the sentinel would be created."""

    outcome: SentinelOutcome
    sentinel_id: str | None


class SentinelReader:
    """Sentinels as someone who views ``projects`` (``None``: the whole tenant) sees them. One whose identity reaches
    further is not there at all, and a wake from a project they do not view is left out of its queue."""

    def __init__(
        self,
        sentinels: IReadSentinelRepository,
        wakes: IReadWakeRepository,
        people: AccountablePeople,
        identities: IReadSentinelIdentities,
        units: IHubReadUnits,
    ) -> None:
        self._sentinels = sentinels
        self._wakes = wakes
        self._people = people
        self._identities = identities
        self._units = units

    def find(self, reference: str, *, projects: frozenset[ProjectId] | None) -> Sentinel | None:
        """The sentinel an id names, removed or not, or the live one a name does."""
        parsed = Id.parse(reference)
        if parsed is not None and parsed.has_prefix(IdPrefix.SENTINEL):
            found = self._sentinels.get(reference)
        else:
            found = self._sentinels.get_live_by_name(reference)
        return found if found is not None and found.seen_from(projects) else None

    def listing(self, *, projects: frozenset[ProjectId] | None) -> list[SentinelListing]:
        """Every live sentinel, by name."""
        with self._units.read() as unit:
            return self._listed(self._sentinels.list_live(transaction=unit), projects, unit)

    def describe(self, sentinel_id: str, *, projects: frozenset[ProjectId] | None) -> SentinelListing | None:
        with self._units.read() as unit:
            found = self._sentinels.get(sentinel_id, transaction=unit)
            return next(iter(self._listed([] if found is None else [found], projects, unit)), None)

    def _listed(
        self, found: list[Sentinel], projects: frozenset[ProjectId] | None, unit: ReadTransaction
    ) -> list[SentinelListing]:
        seen = [each for each in found if each.seen_from(projects)]
        ids = [each.sentinel_id for each in seen]
        if not ids:
            return []
        seats = self._wakes.seats(ids, projects=projects, transaction=unit)
        people = self._people.people_of(SENTINEL, ids, transaction=unit)
        identities = self._identities.live(transaction=unit)
        return [
            SentinelListing(
                sentinel=each,
                person=people[each.sentinel_id],
                seats=_present(each, seats.get(each.sentinel_id, ())) or _unwoken(each),
                identity=identities.get(each.acts_as.identity_id),
            )
            for each in seen
        ]


def _present(sentinel: Sentinel, seats: Iterable[SeatQueue]) -> list[SeatQueue]:
    """The seats of its present lifetime scope, and any of a former one whose conversation still has a wake to start."""
    return [each for each in seats if each.queued or sentinel.sits_at(each.seat)]


def _unwoken(sentinel: Sentinel) -> list[SeatQueue]:
    """The seats of a sentinel never woken: a tenant sentinel has its one, a project sentinel none yet."""
    if sentinel.definition.lifetime_scope == SentinelLifetime.PROJECT:
        return []
    return [SeatQueue(Seat(sentinel.sentinel_id, None), (), 0)]


class SentinelAuthoring:
    """Every change to a sentinel. Each takes ``sentinel:edit`` across the tenant, and each that changes something
    records its act."""

    def __init__(
        self,
        *,
        sentinels: IWriteSentinelRepository,
        wakes: IWriteWakeRepository,
        conversations: IWriteConversationRepository,
        notes: IWriteNotesRepository,
        ending: ConversationEnding,
        moving: WakeMoving,
        identities: IReadSentinelIdentities,
        members: IReadMembers,
        accountables: IWriteAccountableRepository,
        acts: IWriteActRepository,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._sentinels = sentinels
        self._wakes = wakes
        self._conversations = conversations
        self._notes = notes
        self._ending = ending
        self._moving = moving
        self._identities = identities
        self._members = members
        self._accountables = accountables
        self._acts = acts
        self._transactions = transactions
        self._clock = clock

    def define(self, doc: Mapping[str, object], *, by: Principal, dry_run: bool = False) -> Defined:
        """Create the sentinel ``doc`` names, or change the live one of that name. A dry run judges the same and writes
        nothing."""
        definition = _served(doc)
        with self._unit(by) as (unit, actor):
            stored = self._sentinels.get_live_by_name(definition.name, transaction=unit)
            return self._define(stored, definition, actor, unit, dry_run=dry_run)

    def save(self, sentinel_id: str, doc: Mapping[str, object], *, version: int, by: Principal) -> Defined:
        """Change ``sentinel_id`` to ``doc``, its name included, if its definition is still at ``version``."""
        definition = _served(doc)
        with self._unit(by) as (unit, actor):
            stored = self._live(sentinel_id, unit)

            def unmoved() -> None:
                if stored.version != version:
                    raise DefinitionMoved(stored.version)
                holder = self._sentinels.get_live_by_name(definition.name, transaction=unit)
                if holder is not None and holder.sentinel_id != sentinel_id:
                    raise DefinitionRefused([DefinitionFault("name", "another sentinel has this name")])

            return self._define(stored, definition, actor, unit, admit=unmoved)

    def _define(
        self,
        stored: Sentinel | None,
        definition: SentinelDefinition,
        actor: Principal,
        unit: LockedTransaction,
        *,
        dry_run: bool = False,
        admit: Callable[[], None] = lambda: None,
    ) -> Defined:
        identities = self._identities.live(transaction=unit)
        if stored is not None:
            _require_acting(actor, identities[stored.acts_as.identity_id])
        identity = next((each for each in identities.values() if each.name == definition.acts_as), None)
        if identity is None:
            fault = DefinitionFault("acts_as", f"no automation identity is named {definition.acts_as}")
            raise DefinitionRefused([fault])
        _require_acting(actor, identity)
        admit()
        if stored is not None and stored.definition == definition:
            return Defined(SentinelOutcome.UNCHANGED, stored.sentinel_id)
        outcome = SentinelOutcome.CREATED if stored is None else SentinelOutcome.UPDATED
        if dry_run:
            return Defined(outcome, None if stored is None else stored.sentinel_id)
        at = self._clock.now()
        acts_as = _acts_as(identity)
        if stored is None:
            sentinel = Sentinel(Id.mint_at(IdPrefix.SENTINEL, at).value, definition, 1, Active(), acts_as)
            self._sentinels.create(sentinel, at=at, by=actor.user_id, transaction=unit)
        else:
            sentinel = replace(stored, definition=definition, version=stored.version + 1, acts_as=acts_as)
            self._sentinels.redefine(sentinel, at=at, by=actor.user_id, transaction=unit)
            if stored.definition.lifetime_scope != definition.lifetime_scope:
                _CP_AFTER_SCOPE_BEFORE_MOVE.reached()
                self._moving.move(sentinel, transaction=unit)
        act = self._record("create" if stored is None else "edit", sentinel, actor, at, unit)
        if stored is None:
            self._accountables.record(
                Accountable(sentinel.subject(), actor.user_id, AccountableCause.CREATED, at),
                project_id=acts_as.project_id,
                act_id=act.act_id,
                transaction=unit,
            )
        return Defined(outcome, sentinel.sentinel_id)

    def pause(self, sentinel_id: str, *, by: Principal) -> None:
        """Stop it taking wakes. One already paused keeps who paused it and when."""
        with self._unit(by) as (unit, actor):
            sentinel = self._live(sentinel_id, unit)
            if isinstance(sentinel.standing, Paused):
                return
            at = self._clock.now()
            standing = Paused(PauseCause.OPERATOR, actor.user_id, at)
            self._sentinels.record_standing(sentinel_id, standing, at=at, by=actor.user_id, transaction=unit)
            self._record("pause", sentinel, actor, at, unit)

    def resume(self, sentinel_id: str, *, by: Principal) -> None:
        """Let it take wakes again; nothing changes on one that already does."""
        with self._unit(by) as (unit, actor):
            sentinel = self._live(sentinel_id, unit)
            if isinstance(sentinel.standing, Active):
                return
            at = self._clock.now()
            self._sentinels.record_standing(sentinel_id, Active(), at=at, by=actor.user_id, transaction=unit)
            self._record("resume", sentinel, actor, at, unit)

    def remove(self, sentinel_id: str, *, by: Principal) -> None:
        """Remove it, ending its conversations at once and dropping its queue, and free its name and its identity."""
        seats = {seat_lease(each.seat) for each in self._conversations.list_open(sentinel_id)}
        # A seat taken since the read is not locked, so the unit is opened again over it too.
        while (unlocked := self._remove(sentinel_id, seats, by)) - seats:
            seats |= unlocked

    def _remove(self, sentinel_id: str, seats: set[str], by: Principal) -> set[str]:
        """Remove it if ``seats`` are all it has conversations at; answers the seats it has them at."""
        with self._unit(by, seats) as (unit, actor):
            sentinel = self._live(sentinel_id, unit)
            open_now = self._conversations.list_open(sentinel_id, transaction=unit)
            occupied = {seat_lease(each.seat) for each in open_now}
            if occupied - seats:
                return occupied
            at = self._clock.now()
            for each in open_now:
                self._ending.end(each, ConversationEnd.REMOVED, at=at, transaction=unit)
            self._sentinels.remove(sentinel_id, at=at, transaction=unit)
            self._wakes.drop_queued(sentinel_id, transaction=unit)
            self._conversations.forget_failures(sentinel_id, transaction=unit)
            self._record("delete", sentinel, actor, at, unit)
            return occupied

    def wake(
        self,
        sentinel_id: str,
        *,
        project_id: ProjectId | None,
        again: str | None,
        seen: frozenset[ProjectId] | None,
        by: Principal,
    ) -> Wake:
        """Queue a wake by hand behind those already waiting: in ``project_id``, or to look again at the subject of the
        earlier wake ``again``, in its project, which must be one the caller views (``seen``)."""
        with self._unit(by) as (unit, actor):
            sentinel = self._live(sentinel_id, unit)
            earlier = None if again is None else self._wakes.get(again, projects=seen, transaction=unit)
            if again is not None and (earlier is None or earlier.seat.sentinel_id != sentinel_id):
                raise WakeMissing(again)
            if earlier is not None:
                if project_id not in (None, earlier.project_id):
                    raise WakeRefused("the earlier wake was in another project")
                project_id = earlier.project_id
            seat = sentinel.seat(project_id)
            if project_id is None and sentinel.definition.lifetime_scope == SentinelLifetime.PROJECT:
                raise WakeRefused("a project sentinel is woken in a project: name one")
            identity = self._identities.live(transaction=unit)[sentinel.acts_as.identity_id]
            if project_id is not None and not views(identity, project_id):
                raise WakeRefused(f"{identity.name} does not see that project")
            at = self._clock.now()
            last = self._wakes.last_queued(seat, transaction=unit)
            wake = Wake(
                wake_id=Id.mint_at(IdPrefix.WAKE, at).value,
                seat=seat,
                kind=WakeKind.BY_HAND,
                project_id=project_id,
                subject=None if earlier is None else earlier.subject,
                step=None,
                # Ids of one instant sort at random, so a later wake takes a later instant.
                queued_at=at if last is None or last < at else last + timedelta(microseconds=1),
            )
            self._wakes.add(wake, transaction=unit)
            self._record("wake", sentinel, actor, at, unit)
            return wake

    def correct_notes(
        self, sentinel_id: str, text: str, *, project_id: ProjectId | None, revision: int, by: Principal
    ) -> Notes:
        """Replace the notes of its seat in ``project_id``, or of its only one, while they are still at ``revision``.
        They take the identity's present area, and a conversation running at the seat is widened to cover them, since it
        may be given them."""
        fitting(text, what="notes", limit=NOTES_MAX_BYTES)
        seat = Seat(sentinel_id, project_id)
        with self._unit(by, [seat_lease(seat)]) as (unit, actor):
            sentinel = self._live(sentinel_id, unit)
            identity = self._identities.live(transaction=unit)[sentinel.acts_as.identity_id]
            _require_acting(actor, identity)
            if not sentinel.sits_at(seat):
                raise SeatRefused(
                    "a tenant sentinel keeps one set of notes: name no project"
                    if project_id is not None
                    else "a project sentinel keeps notes for each project: name one"
                )
            if project_id is not None and not views(identity, project_id):
                raise SeatRefused(f"{identity.name} does not see that project")
            standing = self._notes.standing(seat, transaction=unit)
            at_revision = 0 if standing is None else standing.revision
            if revision != at_revision:
                raise NotesMoved(standing)
            if standing is not None and standing.text == text:
                return standing
            at, area = self._clock.now(), sentinel.acts_as.project_id
            notes = Notes(seat, text, at_revision + 1, area, at, set_by=actor.user_id)
            self._notes.append(notes, transaction=unit)
            running = self._conversations.open_at(seat, transaction=unit)
            if running is not None and widest(running.area_project_id, area) != running.area_project_id:
                self._conversations.widen(running.conversation_id, transaction=unit)
            self._record("notes", sentinel, actor, at, unit)
            return notes

    @contextmanager
    def _unit(self, by: Principal, seats: Collection[str] = ()) -> Generator[tuple[LockedTransaction, Principal]]:
        """One unit over the leases of ``seats``, and ``by`` holding no more than their grants, and the key they came
        by, give inside it; refused without ``sentinel:edit``."""
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(name) for name in sorted(seats)])
            now = self._members.reach_of(by.user_id, transaction=unit) or EMPTY_REACH
            if (key := by.access_key()) is not None:
                now = self._identities.key_reach(key, now, transaction=unit)
            actor = holding(by, now)
            if not actor.reach.allows(Permission.SENTINEL_EDIT, TENANT):
                raise VerbLacked((Permission.SENTINEL_EDIT,), TENANT)
            yield unit, actor

    def _live(self, sentinel_id: str, unit: LockedTransaction) -> Sentinel:
        found = self._sentinels.get(sentinel_id, transaction=unit)
        if found is None or found.removed_at is not None:
            raise SentinelMissing(sentinel_id)
        return found

    def _record(self, act: str, sentinel: Sentinel, by: Principal, at: datetime, unit: LockedTransaction) -> Act:
        done = act_by(
            by,
            f"sentinel.{act}",
            Permission.SENTINEL_EDIT,
            sentinel.subject(),
            project_id=sentinel.acts_as.project_id,
            chunk_id=None,
            at=at,
        )
        self._acts.record(done, transaction=unit)
        return done


def _served(doc: Mapping[str, object]) -> SentinelDefinition:
    """The definition ``doc`` spells, or :class:`DefinitionRefused` with every fault the parser and
    :func:`~winter_fleet.hub.domain.sentinels.model.unserved` find."""
    parsed = parse(doc)
    faults = [*(parsed if isinstance(parsed, list) else ()), *unserved(doc)]
    if isinstance(parsed, list) or faults:
        raise DefinitionRefused(faults)
    return parsed


def _require_acting(actor: Principal, identity: AutomationIdentity) -> None:
    if (refusal := acting_refusal(actor, identity)) is not None:
        raise refusal


def _acts_as(identity: AutomationIdentity) -> ActsAs:
    area = identity.grant.area
    return ActsAs(identity.identity_id, identity.name, None if isinstance(area, Tenant) else area.project_id)
