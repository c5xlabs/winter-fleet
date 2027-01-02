"""A conversation's turns on their way to its hub: read through the harness's own transcript source as each ends, kept
in the runner's store, and sent from there. Neither the session nor the close of its event ever waits on a send."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from winter_fleet.foundation.clock import IMonotonicClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import collaborator
from winter_fleet.foundation.surrogates import without_lone_surrogates
from winter_fleet.runner.harness.json_value import JsonValue, decode_json
from winter_fleet.runner.harness.transcript import IHarnessTranscriptSource, TranscriptPosition
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.sentinel_lease import TurnsRefused
from winter_fleet.runner.sentinels.conversations import IWriteConversationRepository
from winter_fleet.runner.sentinels.records import RunIdentity
from winter_fleet.runner.transcripts.caps import TRANSCRIPT_RECORD_MAX_BYTES
from winter_fleet.runner.transcripts.transcript_pump import shrink_to_cap, turn_wire

_log = get_logger("winter_fleet.runner.sentinels")

#: One call's turns. A single turn past the bytes still goes, alone.
_CALL_TURNS = 50
_CALL_BYTES = 4 * 1024 * 1024
_CALL_SECONDS = 5.0
#: How long after a failed call the next is made.
_RETRY_SECONDS = 5.0
#: The most reads one collection makes of a transcript that keeps saying there is more.
_MAX_READS = 200
#: What bounds the tick's part: conversations, and calls for each.
_LEFTOVER_CONVERSATIONS = 20
_LEFTOVER_CALLS = 20
#: A pass stops at this many failures, so a hub that is down costs the tick little.
_LEFTOVER_FAILURES = 3

#: Ends the runner's own tool's name in every harness; the two web tools' names do not end so.
_TOOL_SUFFIX = "_winter"
#: Inside the command's own quoted output the quotes are escaped, so only the tool's own field matches.
_CALL_ID = re.compile(r'(?<!\\)"call_id"\s*:\s*"(call_[0-9A-Za-z]{1,64})"')

_CP_BEFORE_DROP = crashpoint(
    "sentineldrive.turns.after-accept.before-drop", "the hub took the turns; the runner still keeps them to send"
)


class ShipsTurns(Protocol):
    """The one hub call a send makes."""

    def ship_turns(
        self,
        conversation_id: str,
        version: int,
        from_seq: int,
        turns: Sequence[JsonValue],
        *,
        context_tokens: int | None,
        timeout: float,
    ) -> None: ...


class TurnCollector:
    """Keeps one session's turns from place ``kept`` on, through every run that writes on in its transcript. A tool's
    turn ends when its output is in, and holds back those after it until then, since the hub keeps the first turn it is
    sent for a place."""

    def __init__(
        self,
        conversations: IWriteConversationRepository,
        source: IHarnessTranscriptSource,
        run: RunIdentity,
        *,
        wake_id: str,
        scrub: Callable[[str], str],
        kept: int = 0,
    ) -> None:
        self._conversations = conversations
        self._source = source
        self._run = run
        self._wake_id = wake_id
        self._scrub = scrub
        #: Turns an earlier process kept, passed over when the transcript is read from its start again.
        self._skip = kept
        self._next_seq = kept
        self._since: TranscriptPosition | None = None
        self._pending: list[dict[str, Any]] = []

    def collect(self, *, over: bool = False) -> bool:
        """Keep each turn that ended since the last collection, and, once the run is ``over``, those that never will;
        whether there was any. A transcript that cannot be read costs the turns, never the session."""
        try:
            self._read()
            return self._keep(over=over)
        except Exception:
            _log.exception("sentinel turns not collected", conversation_id=self._run.conversation_id)
            return False

    def _read(self) -> None:
        for _ in range(_MAX_READS):
            batch = self._source.turns_since(self._run.session_id, spawn_cwd=str(self._run.cwd), since=self._since)
            if not batch.available:
                return
            if self._skip and batch.truncated:
                # The places already kept cannot be counted off a transcript read from its middle.
                _log.warning("sentinel transcript too long to go on with", conversation_id=self._run.conversation_id)
                self._skip = len(batch.turns)
            self._pending += [turn_wire(turn, 0) for turn in batch.turns]
            late = {each.tool_use_id: each for each in batch.late_tool_outputs}
            for tool in (turn["tool"] for turn in self._pending):
                if tool is not None and tool["output"] is None and (found := late.get(tool["tool_use_id"])) is not None:
                    tool["output"], tool["output_truncated"] = found.output, found.output_truncated
            passed = min(self._skip, len(self._pending))
            self._skip -= passed
            del self._pending[:passed]
            moved = batch.next_position is not None and batch.next_position != self._since
            self._since = batch.next_position or self._since
            if batch.complete or not moved:
                return

    def _keep(self, *, over: bool) -> bool:
        ready = len(self._pending)
        if not over:
            ready = next((place for place, turn in enumerate(self._pending) if _runs(turn)), ready)
        if not ready:
            return False
        turns = [self._sent_as(turn, self._next_seq + place) for place, turn in enumerate(self._pending[:ready])]
        tokens = self._source.context_tokens(self._run.session_id, spawn_cwd=str(self._run.cwd))
        self._conversations.keep_turns(self._run.conversation_id, self._next_seq, turns, context_tokens=tokens)
        del self._pending[:ready]
        self._next_seq += ready
        return True

    def _sent_as(self, turn: dict[str, Any], seq: int) -> str:
        # Scrubbed before it is cut, since a secret the cut went through would no longer be found.
        whole = json.loads(self._scrub(json.dumps({**turn, "index": seq})))
        (cut,) = shrink_to_cap({"turns": [whole]}, TRANSCRIPT_RECORD_MAX_BYTES)["turns"]
        # A cut can leave half a surrogate pair, which no request body can carry.
        return json.dumps(without_lone_surrogates({**cut, "wake_id": self._wake_id, "call_ids": _call_ids(whole)}))


def _runs(turn: dict[str, Any]) -> bool:
    return turn["tool"] is not None and turn["tool"]["output"] is None


def _call_ids(turn: dict[str, Any]) -> list[str]:
    """The call a turn of the runner's own tool made, named in the tool's answer."""
    tool = turn["tool"]
    if tool is None or not tool["name"].endswith(_TOOL_SUFFIX) or not tool["output"]:
        return []
    found = _CALL_ID.search(tool["output"])
    return [] if found is None else [found.group(1)]


@collaborator
@dataclass
class LeftoverCursor:
    """The conversation the last pass tried last. The next goes on after it, so ones that keep failing hold up no
    others; a restart safely begins anew."""

    last: str = ""

    def advance(self, conversation_id: str) -> None:
        self.last = conversation_id


@dataclass(frozen=True)
class TurnSender:
    """Sends the turns kept, oldest first, each batch dropped once the hub has it."""

    conversations: IWriteConversationRepository
    hub: ShipsTurns

    def send(
        self, conversation_id: str, *, max_calls: int | None = None, stopping: Callable[[], bool] = lambda: False
    ) -> None:
        """Send until none is left, ``max_calls`` are made or ``stopping`` says so. Raises
        :class:`~winter_fleet.runner.hub.client.HubClientError` when a call got no answer, with its turns still kept."""
        calls = 0
        while (max_calls is None or calls < max_calls) and not stopping():
            batch = self.conversations.turns_to_send(conversation_id, max_turns=_CALL_TURNS, max_bytes=_CALL_BYTES)
            if batch is None:
                return
            calls += 1
            try:
                self.hub.ship_turns(
                    conversation_id,
                    batch.lease_version,
                    batch.from_seq,
                    [decode_json(turn) for turn in batch.turns],
                    context_tokens=batch.context_tokens,
                    timeout=_CALL_SECONDS,
                )
            except TurnsRefused as exc:
                _log.warning("sentinel turns refused for good", conversation_id=conversation_id, detail=str(exc))
                self.conversations.drop_turns(conversation_id)
                return
            _CP_BEFORE_DROP.reached()
            self.conversations.drop_turns(conversation_id, through=batch.last_seq)

    def send_leftovers(self, running: Sequence[str], cursor: LeftoverCursor) -> None:
        """Send what conversations other than the ``running`` ones left. What fails waits for a later tick."""
        try:
            left = self.conversations.ids_with_turns(after=cursor.last, limit=_LEFTOVER_CONVERSATIONS + len(running))
        except Exception:
            _log.exception("kept sentinel turns not read")
            return
        failures = 0
        for conversation_id in left:
            if conversation_id in running:
                continue
            cursor.advance(conversation_id)
            try:
                self.send(conversation_id, max_calls=_LEFTOVER_CALLS)
            except Exception as exc:
                if isinstance(exc, HubClientError):
                    _log.warning("sentinel turns wait for the hub", conversation_id=conversation_id, detail=str(exc))
                else:
                    _log.exception("sentinel turns not sent", conversation_id=conversation_id)
                failures += 1
                if failures == _LEFTOVER_FAILURES:
                    return


class TurnSends:
    """One runner's sends under way, each on a thread of its own. A send outlives its conversation's driver, so a runner
    that stops ends them here, before its store closes. What was not sent stays in the store."""

    def __init__(self, clock: IMonotonicClock) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._running: set[threading.Thread] = set()
        self._stopping = threading.Event()

    def start(self, conversation_id: str, send: Callable[[], None]) -> bool:
        """Run ``send`` on a thread; ``False``, starting nothing, once the runner is stopping."""

        def run() -> None:
            try:
                send()
            finally:
                with self._lock:
                    self._running.discard(thread)

        thread = threading.Thread(target=run, name=f"sentinel-turns-{conversation_id}", daemon=True)
        with self._lock:
            if self._stopping.is_set():
                return False
            self._running.add(thread)
            thread.start()
            return True

    def stopping(self) -> bool:
        return self._stopping.is_set()

    def stop(self, seconds: float) -> None:
        """Start no more, and wait at most ``seconds`` in all for each send to finish the call it is in."""
        with self._lock:
            self._stopping.set()
            running = list(self._running)
        deadline = self._clock.monotonic() + seconds
        for thread in running:
            thread.join(max(0.0, deadline - self._clock.monotonic()))
            if thread.is_alive():
                _log.error("sentinel turns still being sent as the runner stops", thread=thread.name)


class TurnStream:
    """Sends one running conversation's turns on a thread of its own, one send at a time."""

    def __init__(self, sender: TurnSender, sends: TurnSends, conversation_id: str, clock: IMonotonicClock) -> None:
        self._sender = sender
        self._sends = sends
        self._conversation_id = conversation_id
        self._clock = clock
        self._lock = threading.Lock()
        self._owed = False
        self._sending = False
        self._retry_at = 0.0

    def more(self) -> None:
        """There are turns to send."""
        with self._lock:
            self._owed = True

    def tend(self) -> None:
        """Start a send when turns are owed, none is under way, and the last failure is long enough ago."""
        with self._lock:
            if not self._owed or self._sending or self._clock.monotonic() < self._retry_at:
                return
            self._sending = self._sends.start(self._conversation_id, self._run)

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._owed or self._sends.stopping():
                    self._sending = False
                    return
                self._owed = False
            try:
                self._sender.send(self._conversation_id, stopping=self._sends.stopping)
            except Exception as exc:
                _log.warning("sentinel turns not sent yet", conversation_id=self._conversation_id, detail=str(exc))
                with self._lock:
                    self._owed, self._sending = True, False
                    self._retry_at = self._clock.monotonic() + _RETRY_SECONDS
                return
