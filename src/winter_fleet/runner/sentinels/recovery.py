"""What a runner owes the conversations an earlier process of it left open: stopping them as it starts, and telling the
hub once it can. None is resumed."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from winter_fleet.foundation.clock import IClock, IMonotonicClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.foundation.token_redaction import redact_tokens
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.flags import FlagsHolder
from winter_fleet.runner.hub.sentinel_lease import ISentinelHub, SeatLost
from winter_fleet.runner.process.owned_process import IOwnedProcessControl
from winter_fleet.runner.sentinels.conversations import HeldConversation, IWriteConversationRepository
from winter_fleet.runner.sentinels.internal.conversation_files import (
    clear_leftovers,
    conversation_cwd,
    merging_output,
    stdout_path,
)
from winter_fleet.runner.sentinels.records import MERGING_INVOCATION, RunIdentity, RunRecords
from winter_fleet.runner.sentinels.teardown import stop_session
from winter_fleet.runner.sentinels.turns import LeftoverCursor, TurnCollector, TurnSender

_log = get_logger("winter_fleet.runner.sentinels")

_CALL_SECONDS = 5.0

_CP_BEFORE_SETTLE_RECORD = crashpoint(
    "sentineldrive.settle.after-end.before-record", "the hub ended a stopped conversation; the runner still holds it"
)


@dataclass(frozen=True)
class SentinelRecovery:
    """Runs before any driver of the runner can, over its own store and processes. It calls no hub: the runner's token
    is not verified yet, and a hub that is down must not hold up the start."""

    conversations: IWriteConversationRepository
    records: RunRecords
    process: IOwnedProcessControl
    clock: IMonotonicClock
    runner_data: Path

    def run(self) -> int:
        """Stop every conversation still running, charge what each used and keep the turns left to send; how many there
        were. Files are cleared for every conversation on record, since an ended one's may have withstood their
        removal."""
        held = self.conversations.open_conversations()
        stopped = [each for each in held if each.end_cause is None]
        for each in stopped:
            self._stop(each)
        clear_leftovers(self.runner_data, self.conversations.recorded_ids())
        for each in stopped:
            self.conversations.record_stopped(each.conversation_id, ConversationEnd.RUNNER_STOPPED)
        return len(stopped)

    def _stop(self, held: HeldConversation) -> None:
        if held.process is not None:
            stop_session(self.process, held.process, self.clock)
        if held.session_id is None:
            return
        run = RunIdentity(
            conversation_id=held.conversation_id,
            harness_id=held.harness_id,
            session_id=held.session_id,
            cwd=conversation_cwd(self.runner_data, held.conversation_id),
            opened_at=held.opened_at,
        )
        output = stdout_path(self.runner_data, held.conversation_id)
        merging = merging_output(self.runner_data, held.conversation_id)
        if merging is not None:
            # The turn before it was charged before it was launched.
            output, lines_before = merging
            run = replace(run, generation=MERGING_INVOCATION, lines_before=lines_before)
        try:
            self.records.orphan(run)
            self.records.charge(run, self.records.output(run, output))
        except Exception:
            # A start never waits on figures: the session is already stopped.
            _log.exception("stopped sentinel's usage not recorded", conversation_id=held.conversation_id)
        if held.wake_id is not None:
            # Its credential and its tool server's secret died with the process that held them.
            TurnCollector(
                self.conversations,
                self.records.transcript(run),
                run,
                wake_id=held.wake_id,
                scrub=redact_tokens,
                kept=held.turns,
            ).collect(over=True)


class SettlementStores(Protocol):
    @property
    def conversations(self) -> IWriteConversationRepository: ...


class SettlementContext(Protocol):
    @property
    def stores(self) -> SettlementStores: ...
    @property
    def sentinel_hub(self) -> ISentinelHub: ...
    @property
    def clock(self) -> IClock: ...
    @property
    def flags(self) -> FlagsHolder: ...
    @property
    def leftover_cursor(self) -> LeftoverCursor: ...
    def running_sentinels(self) -> Sequence[str]: ...


@dataclass(frozen=True)
class SentinelSettlement:
    """Ends at the hub each conversation already over here, and sends the turns it left. A seat the hub took back
    meanwhile is settled by that."""

    ctx: SettlementContext

    def run(self) -> None:
        self._end_stopped()
        if self.ctx.flags.current().on("sentinels"):
            TurnSender(self.ctx.stores.conversations, self.ctx.sentinel_hub).send_leftovers(
                self.ctx.running_sentinels(), self.ctx.leftover_cursor
            )

    def _end_stopped(self) -> None:
        """One call for each, and none when there is none. What fails waits for the next tick, alone."""
        try:
            held_open = self.ctx.stores.conversations.open_conversations()
        except Exception:
            _log.exception("stopped sentinel conversations not read")
            return
        for held in held_open:
            if held.end_cause is None:
                continue
            try:
                self._settle(held, held.end_cause)
            except HubClientError as exc:
                _log.warning(
                    "sentinel conversation not ended at the hub yet",
                    conversation_id=held.conversation_id,
                    detail=str(exc),
                )
            except Exception:
                _log.exception("settling a sentinel conversation failed", conversation_id=held.conversation_id)

    def _settle(self, held: HeldConversation, cause: ConversationEnd) -> None:
        ctx = self.ctx
        try:
            # A lost seat is the hub's own to end.
            if cause is not ConversationEnd.RUNNER_LOST:
                ctx.sentinel_hub.end_conversation(
                    held.conversation_id, held.lease_version, cause, None, timeout=_CALL_SECONDS
                )
        except SeatLost as exc:
            _log.info("sentinel seat was already taken back", conversation_id=held.conversation_id, detail=str(exc))
        _CP_BEFORE_SETTLE_RECORD.reached()
        ctx.stores.conversations.end_conversation(held.conversation_id, cause, ended_at=ctx.clock.now())
