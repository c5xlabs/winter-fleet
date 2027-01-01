"""The sentinels a runner declares to its hub, and what its registrations found about them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.sentinels import SentinelServes

_log = get_logger("winter_fleet.runner.hub")


@domain_model
@dataclass(frozen=True)
class SentinelDeclaration:
    """One ``sentinels`` entry. ``project`` is set only on an entry serving one project; ``counts`` is whether the
    entry's sessions take from the runner's ``agents``."""

    serves: SentinelServes
    project: str | None = None
    counts: bool = False


class SentinelReports:
    """One runner's process-lifetime memory of what it has logged, so each finding is logged when it changes."""

    def __init__(self) -> None:
        self._unused_logged = False
        self._unknown: frozenset[str] = frozenset()
        self._repeated: frozenset[str] = frozenset()

    def unused(self, runner_id: str, keys: Sequence[str]) -> None:
        """The hub has sentinels off while ``keys`` are set: logged once, and never when none is set."""
        if keys and not self._unused_logged:
            self._unused_logged = True
            _log.warning(
                "sentinel keys are not in use: the hub has its sentinels flag off", runner_id=runner_id, keys=list(keys)
            )

    def answered(self, runner_id: str, *, unknown: Sequence[str], repeated: Sequence[str]) -> None:
        """The hub took the entries. Those naming an ``unknown`` project serve nothing until one answers to them, and
        while some name one project in two ways, the ``repeated``, none of the runner's entries serves."""
        now_unknown, now_repeated = frozenset(unknown), frozenset(repeated)
        if now_unknown and now_unknown != self._unknown:
            _log.warning(
                "sentinels entries name projects the tenant does not have",
                runner_id=runner_id,
                projects=sorted(now_unknown),
            )
        if now_repeated and now_repeated != self._repeated:
            _log.warning(
                "sentinels entries name one project twice; the runner serves no sentinels until one is removed",
                runner_id=runner_id,
                projects=sorted(now_repeated),
            )
        self._unknown, self._repeated = now_unknown, now_repeated
