"""The sentinels area's aliases onto the runner store adapters it is handed, and each runner child's own sentinels."""

from __future__ import annotations

from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.runner.sentinels.conversations import IReadConversationRepository, IWriteConversationRepository
from winter_fleet.runner.sentinels.drivers import sentinel_drivers


def register_runner_store_ports(registry: Registry, conversations: Ref[IWriteConversationRepository]) -> None:
    """Alias this area's runner ports onto the runner's adapter handed by the process root."""
    registry.alias(port(IReadConversationRepository), conversations)
    registry.alias(port(IWriteConversationRepository), conversations)


def register_runner_services(registry: Registry) -> None:
    """Each runner child's sentinel drivers."""
    registry.factory(sentinel_drivers, lifetime=Lifetime.RUNNER)
