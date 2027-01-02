"""The acts wire shapes — who did what, as ``GET /api/chunks/{chunk_id}/acts`` lists it."""

from __future__ import annotations

from typing import Annotated

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.base import ADDED, WireModel
from winter_fleet.wire.vocabulary import OPEN


class SubjectRef(WireModel):
    """The record an act changed. ``name`` is its name as it was then — its id, for a record with no name.
    A dependency is named by the id of the chunk waited on, or ``a chunk in another project`` to a caller who cannot see
    that chunk."""

    kind: str
    id: str
    name: str


class PersonRef(WireModel):
    """A person, by their user id and current username."""

    user_id: str
    name: str


class AwaitingPersonView(WireModel):
    """The accountable person has no membership. Only detail names them."""

    since: str | None
    person: PersonRef | None


class IdentityRef(WireModel):
    """An automation identity, and its name as it was when it acted."""

    identity_id: str
    name: str


class ActView(WireModel):
    """One act. ``verb`` is ``null`` for a member's own thing, ``person`` when a runner named nobody, and a runner's
    ``via_name`` to a caller without ``fleet:view`` across the tenant. ``wake_id``, ``conversation_id`` and ``call_id``
    say where a sentinel did it, and ``turn_seq`` which turn made that call, ``null`` until the turn arrives."""

    act_id: str
    at: str
    kind: str  # <record>.<act>
    verb: Annotated[Permission | Unrecognized, OPEN] | None = None
    subject: SubjectRef
    person: PersonRef | None = None
    identity: IdentityRef | None = None
    via: str  # session, key, agent, sentinel or runner
    via_name: str | None = None  # its name when it acted; an agent's is its node
    key_id: str | None = None
    wake_id: str | None = None
    conversation_id: Annotated[str | None, ADDED] = None
    call_id: Annotated[str | None, ADDED] = None
    turn_seq: Annotated[int | None, ADDED] = None


class ActPageView(WireModel):
    """A page of acts, newest first — ``next_cursor`` is ``None`` exactly when this page is the last one."""

    entries: list[ActView] = []
    next_cursor: str | None = None
