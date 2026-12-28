"""The act behind each change of the tenant's runners and hosts (``engineering:actors-by-user-id``)."""

from __future__ import annotations

from datetime import datetime
from typing import Final

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction

#: ``Subject.kind`` of a runner and of a host.
RUNNER: Final = "runner"
HOST: Final = "host"

#: Who changes a runner or a host: a signed-in caller, or — by its name — a host changing a runner of its own.
type FleetWriter = Principal | str


def writer_name(by: FleetWriter) -> str:
    """What a fact's own actor column records for ``by``: the person's user id, or the host's name."""
    return by if isinstance(by, str) else by.user_id


class FleetActs:
    """Records who changed a runner or a host, in the unit that changes it. A host changing a runner of its own acts
    for nobody, so it records none."""

    def __init__(self, acts: IWriteActRepository) -> None:
        self._acts = acts

    def runner(
        self,
        by: FleetWriter,
        act: str,
        verb: Permission,
        *,
        runner_id: str,
        name: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None:
        """Record ``by``'s ``runner.<act>`` on the runner ``runner_id``, called ``name``."""
        self._record(by, act, verb, Subject(RUNNER, runner_id, name), at=at, transaction=transaction)

    def host(
        self,
        by: Principal,
        act: str,
        verb: Permission,
        *,
        host_id: str,
        name: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None:
        """Record ``by``'s ``host.<act>`` on the host ``host_id``, called ``name``."""
        self._record(by, act, verb, Subject(HOST, host_id, name), at=at, transaction=transaction)

    def _record(
        self,
        by: FleetWriter,
        act: str,
        verb: Permission,
        subject: Subject,
        *,
        at: datetime,
        transaction: LockedTransaction,
    ) -> None:
        if isinstance(by, str):
            return
        kind = f"{subject.kind}.{act}"
        self._acts.record(
            act_by(by, kind, verb, subject, project_id=None, chunk_id=None, at=at), transaction=transaction
        )
