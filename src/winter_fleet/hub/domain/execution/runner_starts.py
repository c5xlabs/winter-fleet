"""A runner visit after a movement, and visits waiting for a person or a capable runner."""

from __future__ import annotations

from dataclasses import dataclass

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.domain.accountability.model import chunk_subject
from winter_fleet.hub.domain.accountability.start_check import PersonLeft, StartCheck, StepGrant
from winter_fleet.hub.domain.chunk.event_log import EventLogService, LoggedEvent
from winter_fleet.hub.domain.chunk.model import Chunk, ChunkFacts, RouteReleaseCause
from winter_fleet.hub.domain.chunk.ports.facts import IReadChunkFactsRepository
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.domain.chunk.ports.route import IWriteChunkRouteRepository
from winter_fleet.hub.domain.execution.completion import NextStep
from winter_fleet.hub.domain.execution.eligibility import compatible_shell_holder, requires_hub_access, requires_shell
from winter_fleet.hub.domain.execution.envelope import Envelope
from winter_fleet.hub.domain.graph.model import Graph, IReadManyGraphs
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.runners.registration import IReadRunnerRegistry


@domain_model
@dataclass(frozen=True)
class RunnerVisit:
    """A refused visit either keeps the working files or gives back the route."""

    node_id: str
    user_id: str
    left: bool
    held: bool
    cause: RouteReleaseCause | None
    grant: StepGrant | None

    def released(self) -> bool:
        return self.cause is not None and not self.held


class RunnerStarts:
    """Judge inside the movement's lock. Write only after its fence admits the movement."""

    def __init__(
        self,
        *,
        routes: IWriteChunkRouteRepository,
        starts: StartCheck,
        registry: IReadRunnerRegistry,
        events: EventLogService,
        transactions: IHubTransactions,
        records: IReadChunkRecordRepository,
        facts: IReadChunkFactsRepository,
        graphs: IReadManyGraphs,
        clock: IClock,
    ) -> None:
        self._routes = routes
        self._starts = starts
        self._registry = registry
        self._events = events
        self._transactions = transactions
        self._records = records
        self._facts = facts
        self._graphs = graphs
        self._clock = clock

    def replay(self, chunk_id: str, from_node_id: str, epoch: int) -> bool | None:
        return self._routes.withheld_reply(chunk_id, from_node_id=from_node_id, epoch=epoch)

    def plan(
        self, chunk: Chunk, graph: Graph, node_id: str, transaction: LockedTransaction, *, reconciling: bool = False
    ) -> RunnerVisit | None:
        chunk_id = chunk.chunk_id
        step = NextStep.of(graph, node_id)
        if not step.starts_runner_visit():
            return None
        route = self._routes.route_of(chunk_id, transaction=transaction)
        if route is None:
            return None
        assert step.node is not None
        verdict = self._starts.judge(chunk_subject(chunk_id), transaction=transaction)
        left = isinstance(verdict, PersonLeft)
        acting = chunk.needs_step_grant(step.node)
        needs_access = requires_hub_access(chunk, graph)
        check_shell = reconciling and requires_shell(graph)
        cause = None
        if left and (acting or self._starts.enforces()):
            cause = RouteReleaseCause.PERSON_LEFT
        elif needs_access or check_shell:
            registration = self._registry.get_runner(route.runner_id, transaction=transaction)
            if check_shell and not compatible_shell_holder(route, registration, route.runner_id):
                return None
            if needs_access and (registration is None or "hub-access" not in registration.features):
                cause = RouteReleaseCause.RUNNER_CANNOT_SERVE
        held = cause is not None and (
            step.node.mode == "shell" or self._routes.last_runner_shell(chunk_id, transaction=transaction)
        )
        grant = (
            self._starts.grant(verdict, chunk.run_as_identity_id, transaction=transaction)
            if acting and cause is None
            else None
        )
        return RunnerVisit(node_id, verdict.user_id, left, held, cause, grant)

    def record(
        self,
        chunk: Chunk,
        visit: RunnerVisit | None,
        transaction: LockedTransaction,
        *,
        transition_id: str | None = None,
        restart_id: int | None = None,
    ) -> tuple[LoggedEvent, ...]:
        if visit is None or visit.held:
            return ()
        now = self._clock.now()
        if visit.cause is not None:
            self._routes.record_route_released(
                chunk.chunk_id,
                cause=visit.cause,
                reason=transition_id,
                at=now,
                transaction=transaction,
            )
            return ()
        entered_by = None
        if transition_id is not None:
            entered_by = f"transition:{transition_id}"
        elif restart_id is not None:
            entered_by = f"restart:{restart_id}"
        self._routes.start_moved_visit(
            chunk.chunk_id,
            entered_by=entered_by,
            node_id=visit.node_id,
            user_id=visit.user_id,
            step_grant=visit.grant,
            at=now,
            transaction=transaction,
        )
        if visit.left:
            warning = self._events.record_daily(
                kind="start-unattributed",
                chunk_id=chunk.chunk_id,
                project_id=chunk.project_id,
                message=f"chunk {chunk.chunk_id} started a step though its person is no member here",
                at=now,
                transaction=transaction,
            )
            if warning is not None:
                return (warning,)
        return ()

    def withheld(self, envelope: Envelope, *, resume: bool = True) -> RouteReleaseCause | None:
        chunk_id = envelope.chunk.chunk_id
        acting = envelope.chunk.needs_step_grant(envelope.node)
        if (
            not (acting or self._starts.enforces() or requires_hub_access(envelope.chunk, envelope.graph))
            or not NextStep.of(envelope.graph, envelope.node.node_id).starts_runner_visit()
        ):
            return None
        with self._transactions.begin() as unit:
            tx = unit.lock_chunks([chunk_id])
            if self._routes.has_live_step(chunk_id, transaction=tx):
                return None
            chunk = self._records.get(chunk_id, transaction=tx)
            facts = self._facts.load_facts(chunk_id, transaction=tx)
            # Historical replies must not start a different visit to the same node.
            if (
                chunk is None
                or chunk.graph_id != envelope.graph.graph_id
                or facts is None
                or ChunkFacts.terminal_verdict(facts)
                or facts.epoch_floor() != envelope.epoch
                or facts.current_node(envelope.graph) != envelope.node
            ):
                return None
            visit = self.plan(chunk, envelope.graph, envelope.node.node_id, tx)
            if visit is None:
                if (acting or self._starts.enforces()) and isinstance(
                    self._starts.judge(chunk_subject(chunk_id), transaction=tx), PersonLeft
                ):
                    return RouteReleaseCause.PERSON_LEFT
                if requires_hub_access(chunk, envelope.graph) and chunk_id in self._routes.waiting_routes(
                    [chunk_id], transaction=tx
                ):
                    return RouteReleaseCause.RUNNER_CANNOT_SERVE
                return None
            if not resume:
                return visit.cause
            if visit.cause is not None:
                if visit.cause is RouteReleaseCause.RUNNER_CANNOT_SERVE:
                    self.record(chunk, visit, tx)
                return visit.cause
            self.record(chunk, visit, tx)
            return None if self._routes.has_live_step(chunk_id, transaction=tx) else RouteReleaseCause.PERSON_LEFT

    def resume(self) -> None:
        """A missing start is only a candidate. Re-establish the route, visit and person under the lock."""
        ids = self._routes.unstarted_routes()
        if not ids:
            return
        movements = self._facts.movement_facts_for(ids)
        chunks = self._records.get_many(ids)
        graphs = self._graphs.get_many(sorted({chunk.graph_id for chunk in chunks.values()}))
        for chunk_id, prior in chunks.items():
            graph = graphs.get(prior.graph_id)
            movement = movements.get(chunk_id)
            node_id = movement.current_node_id() if movement is not None else None
            if graph is None or not NextStep.of(graph, node_id or graph.entry_node_id).starts_runner_visit():
                continue
            with self._transactions.begin() as unit:
                tx = unit.lock_chunks([chunk_id])
                chunk = self._records.get(chunk_id, transaction=tx)
                facts = self._facts.load_facts(chunk_id, transaction=tx)
                if (
                    chunk is None
                    or chunk.graph_id != graph.graph_id
                    or facts is None
                    or ChunkFacts.terminal_verdict(facts)
                ):
                    continue
                node_id = facts.current_node_id() or graph.entry_node_id
                if self._routes.has_live_step(chunk_id, transaction=tx):
                    continue
                visit = self.plan(chunk, graph, node_id, tx, reconciling=True)
                if visit is None or visit.cause is not None:
                    continue
                warnings = self.record(chunk, visit, tx)
            self._events.publish(*warnings)
