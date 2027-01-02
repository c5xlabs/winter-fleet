"""The sentinels area's registrations: its ports over the adapters it is handed, its reader and authoring, and the
queue the fleet's events write wakes through. The store-free graph declares each absent."""

from __future__ import annotations

from typing import Any

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions
from winter_fleet.hub.domain.leases.model import INamedLeaseRepository, INamedLeases
from winter_fleet.hub.domain.leases.service import NamedLeases
from winter_fleet.hub.domain.sentinels.conversations import (
    IHandOverWakes,
    IReadConversationRepository,
    IReadSentinelCorpus,
    IWriteConversationRepository,
)
from winter_fleet.hub.domain.sentinels.ending import ConversationEnding
from winter_fleet.hub.domain.sentinels.holding import SentinelHolding
from winter_fleet.hub.domain.sentinels.intervals import (
    IntervalWakes,
    IReadIntervalRepository,
    IWriteIntervalRepository,
)
from winter_fleet.hub.domain.sentinels.moving import WakeMoving
from winter_fleet.hub.domain.sentinels.notes import IReadNotesRepository, IWriteNotesRepository, SentinelNotes
from winter_fleet.hub.domain.sentinels.ports import (
    IReadSentinelIdentities,
    IReadSentinelRepository,
    IWriteSentinelRepository,
)
from winter_fleet.hub.domain.sentinels.record import ConversationReader, IReadConversationRecords
from winter_fleet.hub.domain.sentinels.reports import (
    IReadReportRepository,
    IWriteReportRepository,
    ReportReader,
    SentinelReports,
)
from winter_fleet.hub.domain.sentinels.service import SentinelAuthoring, SentinelReader
from winter_fleet.hub.domain.sentinels.spending import (
    IReadSpendingRepository,
    IWriteSpendingRepository,
    SentinelSpending,
    SpendLimit,
)
from winter_fleet.hub.domain.sentinels.sweep import SentinelSweep, SentinelTenants, TenantSentinels
from winter_fleet.hub.domain.sentinels.taking import SentinelTaking
from winter_fleet.hub.domain.sentinels.turns import IKeepTurns, SentinelTurns
from winter_fleet.hub.domain.sentinels.wakes import (
    FlaggedWakes,
    IQueueWakes,
    IReadWakeRepository,
    IWriteWakeRepository,
)
from winter_fleet.hub.tenancy import STORE_UNAVAILABLE

_TENANT_KEYS: tuple[type[Any], ...] = (
    IReadSentinelRepository,
    IWriteSentinelRepository,
    IReadWakeRepository,
    IWriteWakeRepository,
    IReadSentinelIdentities,
    IQueueWakes,
    SentinelReader,
    SentinelAuthoring,
    IReadConversationRepository,
    IWriteConversationRepository,
    IHandOverWakes,
    INamedLeaseRepository,
    INamedLeases,
    IReadIntervalRepository,
    IWriteIntervalRepository,
    WakeMoving,
    IntervalWakes,
    ConversationEnding,
    SentinelTaking,
    SentinelHolding,
    IKeepTurns,
    SentinelTurns,
    IReadConversationRecords,
    ConversationReader,
    IReadNotesRepository,
    IWriteNotesRepository,
    SentinelNotes,
    IReadReportRepository,
    IWriteReportRepository,
    ReportReader,
    SentinelReports,
    IReadSpendingRepository,
    IWriteSpendingRepository,
    SpendLimit,
    SentinelSpending,
    TenantSentinels,
)

#: The process keys the sweep declares.
_PROCESS_KEYS: tuple[type[Any], ...] = (SentinelTenants, SentinelSweep)


def sentinel_sweep(corpus: IReadSentinelCorpus, tenants: SentinelTenants, flags: Flags) -> SentinelSweep:
    """The sentinels sweep's one pass per hub."""
    return SentinelSweep(corpus=corpus, tenant=tenants, flags=flags)


def named_leases(leases: INamedLeaseRepository, transactions: IHubTransactions, clock: IClock) -> INamedLeases:
    """The leases that hold sentinels' seats."""
    return NamedLeases(leases, transactions, clock)


def wake_queue(wakes: IWriteWakeRepository, flags: Flags) -> IQueueWakes:
    """The queue the fleet's events write through, silent while the flag is off."""
    return FlaggedWakes(wakes, flags)


def register(
    registry: Registry,
    *,
    sentinels: Ref[IWriteSentinelRepository],
    wakes: Ref[IWriteWakeRepository],
    identities: Ref[IReadSentinelIdentities],
    hand_over: Ref[IHandOverWakes],
    conversations: Ref[IWriteConversationRepository],
    turns: Ref[IKeepTurns],
    records: Ref[IReadConversationRecords],
    leases: Ref[INamedLeaseRepository],
    intervals: Ref[IWriteIntervalRepository],
    notes: Ref[IWriteNotesRepository],
    reports: Ref[IWriteReportRepository],
    spending: Ref[IWriteSpendingRepository],
) -> Ref[SentinelSweep]:
    """Declare the ports over the adapters handed in, and the services over them, once per tenant; and the sweep and the
    accessor it reaches each tenant through, once per process, handing back the sweep's ``Ref``."""
    registry.alias(port(IReadSentinelRepository), sentinels)
    registry.alias(port(IWriteSentinelRepository), sentinels)
    registry.alias(port(IReadWakeRepository), wakes)
    registry.alias(port(IWriteWakeRepository), wakes)
    registry.alias(port(IReadSentinelIdentities), identities)
    registry.factory(wake_queue, lifetime=Lifetime.TENANT)
    registry.service(SentinelReader, lifetime=Lifetime.TENANT)
    registry.alias(port(IHandOverWakes), hand_over)
    registry.alias(port(IReadConversationRepository), conversations)
    registry.alias(port(IWriteConversationRepository), conversations)
    registry.alias(port(IKeepTurns), turns)
    registry.alias(port(IReadConversationRecords), records)
    registry.alias(port(INamedLeaseRepository), leases)
    registry.alias(port(IReadIntervalRepository), intervals)
    registry.alias(port(IWriteIntervalRepository), intervals)
    registry.alias(port(IReadNotesRepository), notes)
    registry.alias(port(IWriteNotesRepository), notes)
    registry.alias(port(IReadReportRepository), reports)
    registry.alias(port(IWriteReportRepository), reports)
    registry.alias(port(IReadSpendingRepository), spending)
    registry.alias(port(IWriteSpendingRepository), spending)
    registry.factory(named_leases, lifetime=Lifetime.TENANT)
    for service in (
        WakeMoving,
        IntervalWakes,
        SentinelAuthoring,
        ConversationEnding,
        SentinelTaking,
        SpendLimit,
        SentinelSpending,
        SentinelHolding,
        SentinelTurns,
        ConversationReader,
        SentinelNotes,
        ReportReader,
        SentinelReports,
        TenantSentinels,
    ):
        registry.service(service, lifetime=Lifetime.TENANT)
    registry.context(port(SentinelTenants), lifetime=Lifetime.PROCESS)
    return registry.factory(sentinel_sweep, lifetime=Lifetime.PROCESS)


def register_absent(registry: Registry) -> None:
    """Declare the area absent, for the store-free graph."""
    for missing in _TENANT_KEYS:
        registry.absent(port(missing), lifetime=Lifetime.TENANT, label=STORE_UNAVAILABLE)
    for missing in _PROCESS_KEYS:
        registry.absent(port(missing), lifetime=Lifetime.PROCESS, label=STORE_UNAVAILABLE)
