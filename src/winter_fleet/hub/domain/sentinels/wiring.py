"""The sentinels area's registrations: its ports over the adapters it is handed, its reader and authoring, and the
queue the fleet's events write wakes through. The store-free graph declares each absent."""

from __future__ import annotations

from typing import Any

from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.hub.domain.sentinels.ports import (
    IReadSentinelIdentities,
    IReadSentinelRepository,
    IWriteSentinelRepository,
)
from winter_fleet.hub.domain.sentinels.service import SentinelAuthoring, SentinelReader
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
)


def wake_queue(wakes: IWriteWakeRepository, flags: Flags) -> IQueueWakes:
    """The queue the fleet's events write through, silent while the flag is off."""
    return FlaggedWakes(wakes, flags)


def register(
    registry: Registry,
    *,
    sentinels: Ref[IWriteSentinelRepository],
    wakes: Ref[IWriteWakeRepository],
    identities: Ref[IReadSentinelIdentities],
) -> None:
    """Declare the ports over the adapters handed in, and the services over them, once per tenant."""
    registry.alias(port(IReadSentinelRepository), sentinels)
    registry.alias(port(IWriteSentinelRepository), sentinels)
    registry.alias(port(IReadWakeRepository), wakes)
    registry.alias(port(IWriteWakeRepository), wakes)
    registry.alias(port(IReadSentinelIdentities), identities)
    registry.factory(wake_queue, lifetime=Lifetime.TENANT)
    registry.service(SentinelReader, lifetime=Lifetime.TENANT)
    registry.service(SentinelAuthoring, lifetime=Lifetime.TENANT)


def register_absent(registry: Registry) -> None:
    """Declare the area absent, for the store-free graph."""
    for missing in _TENANT_KEYS:
        registry.absent(port(missing), lifetime=Lifetime.TENANT, label=STORE_UNAVAILABLE)
