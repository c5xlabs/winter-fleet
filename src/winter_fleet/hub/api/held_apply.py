"""Judge the work a configuration write steers, before the file changes any of it."""

from dataclasses import dataclass
from functools import partial

from winter_fleet.hub.api.held_graphs import HeldGraphs
from winter_fleet.hub.api.problem_exceptions import ProblemFactory, ProblemHTTPException
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.cadence.services import CadenceReading
from winter_fleet.hub.domain.config.apply import PlannedWrite
from winter_fleet.hub.domain.config.changes import ChangeOp
from winter_fleet.hub.domain.garden.routines import Routine
from winter_fleet.hub.domain.garden.scopes import Scope
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.urgency.settings import DEFAULT_GRAPH_FIELD
from winter_fleet.wire.problem import ProblemDetails


def _named(problem: ProblemFactory, entry: str, *, instance: str) -> ProblemDetails[str]:
    body = problem(instance=instance)
    return body.model_copy(update={"detail": f"{entry}: {body.detail}"})


def named_refusal(exc: ProblemHTTPException, entry: str) -> ProblemHTTPException:
    return ProblemHTTPException(partial(_named, exc.problem, entry))


@dataclass(frozen=True)
class HeldApply:
    graphs: HeldGraphs
    cadences: CadenceReading

    def check(self, write: PlannedWrite, transaction: LockedTransaction) -> None:
        if not self.graphs.held.enabled or write.from_revision is None:
            return
        record = write.record
        try:
            if isinstance(record, Cadence):
                current = self.graphs.cadences.get(record.cadence_id, transaction=transaction)
                if current is not None:
                    self.graphs.held.cadence(current, transaction=transaction)
            elif isinstance(record, Routine) and write.change.op is ChangeOp.EDIT:
                for cadence in self.cadences.using_routine(record, transaction=transaction):
                    self.graphs.held.cadence(cadence, transaction=transaction)
            elif isinstance(record, Scope) and write.change.op is ChangeOp.EDIT:
                for cadence in self.cadences.using_scope(record, transaction=transaction):
                    self.graphs.held.cadence(cadence, transaction=transaction)
            elif write.section == "settings":
                for change in write.change.diff:
                    if change.field == DEFAULT_GRAPH_FIELD:
                        self.graphs.default(str(change.old), str(change.new), transaction)
        except ProblemHTTPException as exc:
            raise named_refusal(exc, f"{write.section}[{write.index}] {write.name}") from exc
