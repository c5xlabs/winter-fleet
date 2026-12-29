"""One tenant's sweep passes on request, each recorded as its asker's act."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Final

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions
from winter_fleet.hub.domain.sweeps.names import SweepName
from winter_fleet.hub.domain.sweeps.roster import SweepPassResult, SweepRoster
from winter_fleet.hub.tenancy import TenantId

#: ``Subject.kind`` of a sweep.
SWEEP: Final = "sweep"


class TenantSweepPasses:
    """Runs a sweep over one tenant because someone asked.

    A pass writes in units of its own, so its act is the asking and not what the pass changed: it commits before the
    pass sweeps, and stands however the pass ends. A pass refused before it starts records none."""

    def __init__(self, *, roster: SweepRoster, transactions: IHubTransactions, acts: IWriteActRepository) -> None:
        self._roster = roster
        self._transactions = transactions
        self._acts = acts

    def run(
        self, name: str, tenant: TenantId, *, by: Principal, verb: Permission = Permission.ANALYTICS_ADMIN
    ) -> SweepPassResult:
        """One pass of ``name`` over ``tenant``, as :meth:`SweepRoster.pass_one_tenant` runs it."""

        def record(sweep: SweepName, at: datetime) -> None:
            subject = Subject(SWEEP, sweep.value, sweep.value)
            kind = f"{SWEEP}.pass"
            act = act_by(by, kind, verb, subject, project_id=None, chunk_id=None, at=at)
            with self._transactions.begin() as transaction:
                self._acts.record(act, transaction=transaction.lock_set())

        return self._roster.pass_one_tenant(name, tenant, starting=record)


class SweepPassesByTenant:
    """Open the issuing tenant's pass recorder for an agent on a hub route."""

    def __init__(self) -> None:
        self._open: Callable[[TenantId], TenantSweepPasses] | None = None

    def bind(self, open: Callable[[TenantId], TenantSweepPasses]) -> None:
        self._open = open

    def __call__(self, tenant: TenantId) -> TenantSweepPasses:
        assert self._open is not None
        return self._open(tenant)
