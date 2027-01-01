"""The sentinels area's aliases onto the runner store adapters it is handed, and each runner child's own sentinels."""

from __future__ import annotations

from winter_fleet.foundation.clock import IMonotonicClock
from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.runner.sentinels.conversations import IReadConversationRepository, IWriteConversationRepository
from winter_fleet.runner.sentinels.drivers import SentinelDrivers


def register_runner_store_ports(registry: Registry, conversations: Ref[IWriteConversationRepository]) -> None:
    """Alias this area's runner ports onto the runner's adapter handed by the process root."""
    registry.alias(port(IReadConversationRepository), conversations)
    registry.alias(port(IWriteConversationRepository), conversations)


def sentinel_drivers(monotonic_clock: IMonotonicClock) -> SentinelDrivers:
    """A runner's sentinel driver threads, for its whole life."""
    return SentinelDrivers(monotonic_clock)


def register_runner_services(registry: Registry) -> None:
    """Each runner child's sentinel drivers."""
    registry.factory(sentinel_drivers, lifetime=Lifetime.RUNNER)
