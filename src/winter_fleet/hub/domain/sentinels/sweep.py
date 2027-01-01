"""The sentinels sweep: each pass ends every conversation whose seat's lease has expired, as lost with its runner, and
queues the interval wakes that are due.

One pass per hub acts in each open tenant holding a conversation or an interval, through that tenant's own
:class:`TenantSentinels` (``bzh:sweep-acts-in-row-tenant``); a tenant's fault is caught at its own boundary
(``bzh:pass-isolates-tenants``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from structlog.contextvars import bound_contextvars

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.hub.domain.kernel.tenant_fault import TenantFault
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions
from winter_fleet.hub.domain.leases.model import INamedLeases, lease_lock
from winter_fleet.hub.domain.sentinels.conversations import (
    Conversation,
    IReadConversationRepository,
    IReadSentinelCorpus,
    seat_lease,
)
from winter_fleet.hub.domain.sentinels.ending import ConversationEnding
from winter_fleet.hub.domain.sentinels.intervals import IntervalWakes
from winter_fleet.hub.tenancy import TenantClosed, TenantId, UnknownTenant

_log = get_logger("winter_fleet.hub.sentinels")


@domain_model
@dataclass(frozen=True)
class SentinelsDone:
    """What a pass did in one tenant: the conversations it ended, and the interval wakes it queued."""

    ended: int
    queued: int


class TenantSentinels:
    """One tenant's half of the sentinels sweep."""

    def __init__(
        self,
        *,
        conversations: IReadConversationRepository,
        leases: INamedLeases,
        ending: ConversationEnding,
        intervals: IntervalWakes,
        transactions: IHubTransactions,
        clock: IClock,
    ) -> None:
        self._conversations = conversations
        self._leases = leases
        self._ending = ending
        self._intervals = intervals
        self._transactions = transactions
        self._clock = clock

    def work(self) -> SentinelsDone:
        """One pass over the tenant."""
        return SentinelsDone(ended=self.end_lost(), queued=self._intervals.queue_due())

    def end_lost(self) -> int:
        """End each conversation whose lease has expired, each in a unit of its own; answers how many. With none
        expired it only reads."""
        still_open = self._conversations.list_open()
        held = self._leases.held([seat_lease(each.seat) for each in still_open])
        return sum(self._end(each) for each in still_open if seat_lease(each.seat) not in held)

    def _end(self, conversation: Conversation) -> bool:
        lease = seat_lease(conversation.seat)
        with self._transactions.begin() as transaction:
            unit = transaction.lock_set(keys=[lease_lock(lease)])
            present = self._conversations.get(conversation.conversation_id, transaction=unit)
            if (
                present is None
                or present.ended_at is not None
                or self._leases.holds(lease, present.lease_version, transaction=unit)
            ):
                return False
            self._ending.end(present, ConversationEnd.RUNNER_LOST, at=self._clock.now(), transaction=unit)
            return True


class SentinelTenants:
    """Each tenant's :class:`TenantSentinels`, through the typed tenant accessor the process root binds over its tenant
    scopes once they are built; it refuses a tenant as that tenant's scope refuses."""

    def __init__(self) -> None:
        self._open: Callable[[TenantId], TenantSentinels] | None = None

    def bind(self, open: Callable[[TenantId], TenantSentinels]) -> None:
        self._open = open

    def __call__(self, tenant: TenantId) -> TenantSentinels:
        assert self._open is not None  # bound by the process root before the process is handed out
        return self._open(tenant)


class SentinelSweep:
    """The sentinels sweep's one pass per hub. It does nothing while the ``sentinels`` flag is off."""

    def __init__(
        self, *, corpus: IReadSentinelCorpus, tenant: Callable[[TenantId], TenantSentinels], flags: Flags
    ) -> None:
        self._corpus = corpus
        self._tenant = tenant
        self._flags = flags

    def sweep(self) -> None:
        """One pass over every open tenant holding a conversation or an interval; a closed one is skipped."""
        if not self._flags.on("sentinels"):
            return
        ended = queued = 0
        failed: list[TenantId] = []
        for tenant in self._corpus.tenants_with_work():
            with bound_contextvars(tenant_id=tenant):
                try:
                    done = self._work(tenant)
                except (TenantClosed, UnknownTenant):
                    _log.info("sentinels sweep skipped a closed tenant")
                    continue
                if isinstance(done, TenantFault):
                    failed.append(tenant)
                else:
                    ended += done.ended
                    queued += done.queued
        _log.info("sentinels sweep completed", ended=ended, queued=queued, tenants_failed=sorted(failed))

    def sweep_tenant(self, tenant: TenantId) -> TenantFault | None:
        """:meth:`sweep` narrowed to ``tenant``. Its fault is returned; a closed tenant's refusal propagates."""
        if not self._flags.on("sentinels"):
            return None
        with bound_contextvars(tenant_id=tenant):
            done = self._work(tenant)
            fault = done if isinstance(done, TenantFault) else None
            did = SentinelsDone(0, 0) if isinstance(done, TenantFault) else done
            _log.info("sentinels sweep completed", ended=did.ended, queued=did.queued, tenant_failed=fault is not None)
            return fault

    def _work(self, tenant: TenantId) -> SentinelsDone | TenantFault:
        try:
            return self._tenant(tenant).work()
        except (TenantClosed, UnknownTenant):
            raise
        except Exception as exc:
            _log.warning("sentinels sweep failed for a tenant", fault=repr(exc))
            return TenantFault.of(exc)
