"""The least time between two runs of something, as a document spells it."""

from __future__ import annotations

import re
from dataclasses import dataclass

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.domain.config.errors import ConfigFieldError

_SPACING_PATTERN = re.compile(r"^([0-9]+)([mhd])$")
_UNIT_MINUTES = {"m": 1, "h": 60, "d": 24 * 60}


@domain_model
@dataclass(frozen=True)
class Spacing:
    """A length of time in whole minutes — the only way to obtain one is :meth:`parse`."""

    minutes: int

    @classmethod
    def parse(cls, raw: str) -> Spacing:
        """A whole number and one unit, ``m``, ``h``, or ``d``, of at least one minute."""
        match = _SPACING_PATTERN.match(raw)
        if match is None:
            raise ConfigFieldError("spacing", f"a spacing is a whole number and m, h, or d, got {raw!r}")
        minutes = int(match.group(1)) * _UNIT_MINUTES[match.group(2)]
        if minutes < 1:
            raise ConfigFieldError("spacing", f"a spacing is at least one minute, got {raw!r}")
        return cls(minutes)
