"""Problem factories for the sentinel routes."""

from __future__ import annotations

from collections.abc import Sequence

from winter_fleet.hub.domain.sentinels.definition import DefinitionFault
from winter_fleet.wire import sentinel as wire


def definition_faults_problem(faults: Sequence[DefinitionFault], *, instance: str) -> wire.DefinitionFaultsProblem:
    return wire.DefinitionFaultsProblem(
        type=wire.DEFINITION_FAULTS,
        title="Definition refused",
        detail="; ".join(f"{fault.path}: {fault.message}" if fault.path else fault.message for fault in faults),
        instance=instance,
        status=422,
        faults=[wire.DefinitionFaultView(path=fault.path, message=fault.message) for fault in faults],
    )


def sentinel_not_found_problem(reference: str, *, instance: str) -> wire.SentinelNotFoundProblem:
    return wire.SentinelNotFoundProblem(
        type=wire.SENTINEL_NOT_FOUND,
        title="Sentinel not found",
        detail=f"no sentinel {reference!r}",
        instance=instance,
        status=404,
    )


def wake_not_found_problem(wake_id: str, *, instance: str) -> wire.WakeNotFoundProblem:
    return wire.WakeNotFoundProblem(
        type=wire.WAKE_NOT_FOUND,
        title="Wake not found",
        detail=f"the sentinel has no wake {wake_id!r}",
        instance=instance,
        status=404,
    )


def wake_refused_problem(detail: str, *, instance: str) -> wire.WakeRefusedProblem:
    return wire.WakeRefusedProblem(
        type=wire.WAKE_REFUSED, title="Wake refused", detail=detail, instance=instance, status=422
    )
