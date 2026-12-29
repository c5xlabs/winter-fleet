"""Render a missing membership without naming anyone unless detail supplies the person."""

from collections.abc import Mapping
from datetime import datetime

from winter_fleet.foundation.instants import iso_utc
from winter_fleet.wire.act import AwaitingPersonView, PersonRef


def awaiting_view(
    missing: Mapping[str, datetime | None], key: str, person: PersonRef | None = None
) -> AwaitingPersonView | None:
    if key not in missing:
        return None
    since = missing[key]
    return AwaitingPersonView(since=iso_utc(since) if since is not None else None, person=person)
