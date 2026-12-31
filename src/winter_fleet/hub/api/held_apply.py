"""Judge the work a configuration write steers, before the file changes any of it."""

from collections import defaultdict
from dataclasses import dataclass
from functools import partial

from winter_fleet.foundation.roles import dto
from winter_fleet.hub.api.held import require_held
from winter_fleet.hub.api.held_graphs import HeldGraphs
from winter_fleet.hub.api.problem_exceptions import ProblemFactory, ProblemHTTPException
from winter_fleet.hub.api.run_as import may_not_run_as
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.cadence.services import CadenceReading
from winter_fleet.hub.domain.config.apply import SETTINGS_SECTION, ApplyPlan, PlannedWrite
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


@dto
@dataclass(frozen=True)
class _Target:
    write: PlannedWrite
    cadence: Cadence
    proposed: bool = False


@dataclass(frozen=True)
class HeldApply:
    graphs: HeldGraphs
    cadences: CadenceReading

    def check(self, plan: ApplyPlan, transaction: LockedTransaction) -> None:
        held = self.graphs.held
        if not held.enabled:
            return
        targets = self._targets(plan, transaction)
        creating = frozenset(t.cadence.cadence_id for t in targets if t.write.from_revision is None)
        refusals = held.work.cadence_refusals(
            held.by, [t.cadence for t in targets], creating=creating, transaction=transaction
        )
        for target, refusal in zip(targets, refusals, strict=True):
            if refusal is None:
                continue
            write = target.write
            try:
                if target.proposed:
                    raise may_not_run_as(refusal)
                require_held(target.cadence.run_as, refusal)
            except ProblemHTTPException as exc:
                raise named_refusal(exc, f"{write.section}[{write.index}] {write.name}") from exc

    def _targets(self, plan: ApplyPlan, transaction: LockedTransaction) -> list[_Target]:
        direct: dict[str, str] = {}
        projects: set[str] = set()
        scope_projects: set[str] = set()
        for write in plan.writes:
            record = write.record
            if isinstance(record, Cadence) and write.from_revision is not None:
                direct[record.cadence_id] = record.project_id
            elif isinstance(record, Routine | Scope) and write.change.op is ChangeOp.EDIT:
                projects.add(record.project_id)
                if isinstance(record, Scope):
                    scope_projects.add(record.project_id)
            elif write.section == SETTINGS_SECTION:
                self._default(write, transaction)

        # Index the pre-write state once. Several entries can steer the same cadence;
        # keep the first entry that needs each grant for the refusal's location.
        current: dict[str, Cadence] = {}
        by_routine: dict[tuple[str, str], list[Cadence]] = defaultdict(list)
        for project in sorted(projects):
            for cadence in self.graphs.cadences.list_all(project, transaction=transaction):
                current[cadence.cadence_id] = cadence
                for slug in {chore.spec.routine_slug for chore in cadence.chores}:
                    by_routine[project, slug].append(cadence)
        ids = [key for key, project in direct.items() if project not in projects]
        if ids:
            current.update(self.graphs.cadences.get_many(ids, transaction=transaction))
        scoped = [c for c in current.values() if c.project_id in scope_projects]
        by_scope = self.cadences.by_scope(scoped, transaction=transaction) if scoped else {}
        existing: dict[str, _Target] = {}
        proposed: list[_Target] = []
        for write in plan.writes:
            record = write.record
            if isinstance(record, Cadence):
                before = current.get(record.cadence_id)
                if before is not None and before.run_as != "builder":
                    existing.setdefault(before.cadence_id, _Target(write, before))
                if record.run_as != "builder" and (
                    before is None
                    or (before.run_as, before.run_as_identity_id) != (record.run_as, record.run_as_identity_id)
                ):
                    proposed.append(_Target(write, record, proposed=True))
            elif write.change.op is ChangeOp.EDIT and isinstance(record, Routine | Scope):
                users = (
                    by_routine[record.project_id, record.slug]
                    if isinstance(record, Routine)
                    else by_scope.get(record.scope_id, [])
                )
                for cadence in users:
                    if cadence.run_as != "builder":
                        existing.setdefault(cadence.cadence_id, _Target(write, cadence))

        return [*existing.values(), *proposed]

    def _default(self, write: PlannedWrite, transaction: LockedTransaction) -> None:
        for change in write.change.diff:
            if change.field == DEFAULT_GRAPH_FIELD:
                try:
                    self.graphs.default(str(change.old), str(change.new), transaction)
                except ProblemHTTPException as exc:
                    raise named_refusal(exc, f"{write.section}[{write.index}] {write.name}") from exc
