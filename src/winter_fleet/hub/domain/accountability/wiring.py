"""The accountability area's registrations: the act, accountable and member ports over the adapters it is handed, the
people reader, the recorder of configuration acts and the start check.

The area names no adapter. The start check is composed to log only. The store-free graph declares each absent."""

from __future__ import annotations

from typing import Any

from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.hub.domain.accountability.config_acts import ConfigActs
from winter_fleet.hub.domain.accountability.people import AccountablePeople
from winter_fleet.hub.domain.accountability.ports import (
    IReadAccountableRepository,
    IReadActRepository,
    IReadMembers,
    IWriteAccountableRepository,
    IWriteActRepository,
)
from winter_fleet.hub.domain.accountability.start_check import StartCheck, StartEnforcement
from winter_fleet.hub.domain.config.acts import IRecordConfigActs
from winter_fleet.hub.tenancy import STORE_UNAVAILABLE


def start_enforcement() -> StartEnforcement:
    """The hub only logs what the start check would refuse."""
    return StartEnforcement.LOG


#: Every tenant key :func:`register` declares, for the store-free graph to declare absent.
_TENANT_KEYS: tuple[type[Any], ...] = (
    IReadActRepository,
    IWriteActRepository,
    IReadAccountableRepository,
    IWriteAccountableRepository,
    IReadMembers,
    AccountablePeople,
    IRecordConfigActs,
    StartCheck,
)


def register(
    registry: Registry,
    *,
    acts: Ref[IWriteActRepository],
    accountables: Ref[IWriteAccountableRepository],
    members: Ref[IReadMembers],
) -> None:
    """Declare the ports over the adapters handed in, and the services over them, once per tenant."""
    registry.alias(port(IReadActRepository), acts)
    registry.alias(port(IWriteActRepository), acts)
    registry.alias(port(IReadAccountableRepository), accountables)
    registry.alias(port(IWriteAccountableRepository), accountables)
    registry.alias(port(IReadMembers), members)
    registry.factory(start_enforcement, lifetime=Lifetime.PROCESS)
    registry.service(AccountablePeople, lifetime=Lifetime.TENANT)
    registry.alias(port(IRecordConfigActs), registry.service(ConfigActs, lifetime=Lifetime.TENANT))
    registry.service(StartCheck, lifetime=Lifetime.TENANT)


def register_absent(registry: Registry) -> None:
    """Declare the area absent, for the store-free graph."""
    registry.absent(port(StartEnforcement), lifetime=Lifetime.PROCESS, label=STORE_UNAVAILABLE)
    for missing in _TENANT_KEYS:
        registry.absent(port(missing), lifetime=Lifetime.TENANT, label=STORE_UNAVAILABLE)
