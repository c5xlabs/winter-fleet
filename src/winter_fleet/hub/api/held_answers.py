"""Authorize answers and decision notes against the chunk owning the prompt."""

from dataclasses import dataclass
from functools import partial

from winter_fleet.hub.api import problems
from winter_fleet.hub.api.held import Held
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.domain.chunk.model import Chunk, ChunkFacts
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction


@dataclass(frozen=True)
class HeldAnswer:
    held: Held
    records: IReadChunkRecordRepository
    chunk_id: str

    def _chunk(self, transaction: LockedTransaction | None = None) -> Chunk:
        chunk = self.records.get(self.chunk_id, transaction=transaction)
        if chunk is None:
            raise ProblemHTTPException(partial(problems.chunk_not_found_problem, self.chunk_id))
        return chunk

    def preflight(self) -> None:
        self.held.chunk(self._chunk())

    def check(self, facts: ChunkFacts, transaction: LockedTransaction) -> None:
        self.held.locked_chunk(None, self._chunk(transaction), facts, transaction)
