"""A graph gate opens a decision as a chunk lands on it, and a requeue reopens one at the (chunk, node, epoch) an
escalation closed."""

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.trace_ids import StepKey
from winter_fleet.hub.domain.chunk.model import ChunkFacts, CloseEnqueueDecision
from winter_fleet.hub.domain.chunk.ports.decisions import IWriteChunkDecisionsRepository
from winter_fleet.hub.domain.chunk.ports.facts import IReadChunkFactsRepository
from winter_fleet.hub.domain.chunk.ports.fence import Claimant, EpochAdmission, FenceRefusal
from winter_fleet.hub.domain.execution.completion import NextStep, NextStepKind, decision_choices
from winter_fleet.hub.domain.graph.model import Graph
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.wakes import IQueueWakes, gate_opened


def open_graph_gate_on_arrival(
    decisions: IWriteChunkDecisionsRepository,
    facts: IReadChunkFactsRepository,
    transaction: LockedTransaction,
    clock: IClock,
    wakes: IQueueWakes,
    *,
    chunk_id: str,
    project_id: ProjectId | None,
    graph: Graph,
    node_id: str,
    epoch: int,
    step: StepKey | None,
    close_decision: CloseEnqueueDecision,
    claimant: Claimant | None = None,
) -> tuple[int, ...]:
    """Join the landing or requeue write's unit, claimant-less for a restart or requeue, and queue the wakes an opened
    gate causes, naming the ``step`` whose exit opened it, when one did. Answers the
    ``work-item-close-skipped`` event ids for the unit's owner to publish. The terminal verdict and vacated keys are
    read in ``transaction``, after what the unit already wrote (``bzh:write-reestablishes-read``)."""
    arrived = NextStep.of(graph, node_id)
    if arrived.kind is not NextStepKind.GATE or arrived.node is None:
        return ()
    current = facts.load_facts(chunk_id, transaction=transaction)
    decision_id = Id.mint(IdPrefix.DECISION, clock).value
    at = clock.now()
    result = decisions.record_decision(
        decision_id=decision_id,
        chunk_id=chunk_id,
        node_id=arrived.node.node_id,
        node_name=arrived.node.name,
        epoch=epoch,
        admission=EpochAdmission.CURRENT,
        terminal=ChunkFacts.terminal_verdict(current),
        claimant=claimant,
        choices=decision_choices(arrived.node),
        at=at,
        artifacts=[],
        imposed_by_runner_id=None,
        close_decision=close_decision,
        vacated=ChunkFacts.or_default(current).vacated_decision_ids(),
        transaction=transaction,
    )
    if isinstance(result, FenceRefusal):
        raise RuntimeError(f"gate arrival refused after movement: {result.detail}")
    if result.wrote:
        wakes.queue(gate_opened(project_id, decision_id, step=step), at=at, transaction=transaction)
    return result.close_skipped
