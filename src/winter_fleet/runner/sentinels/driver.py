"""Carries one sentinel conversation through its events, one session after one launch: the tools' confirmation, and for
each event the model's first reply, the turn and the wake's close, which hands over the next; then the conversation's
end. The seat's lease is renewed and the turns are sent throughout. Before each further event the runner's throttle gate
and the session's rotation bounds are asked. A close that meets a person's correction of the notes gives the model both
texts in one more turn, within the event's own limit, and a second keeps the person's.

:meth:`SentinelDriver.step` makes one pass; a thread repeats it, and a test calls it."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO

from winter_fleet.foundation.clock import IClock, IMonotonicClock
from winter_fleet.foundation.crash import crashpoint
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import collaborator, domain_model
from winter_fleet.foundation.sentinels import ConversationEnd, RunnerCloseOutcome, RunnerEndCause, WakeOutcome
from winter_fleet.foundation.token_redaction import REDACTED, redact_tokens
from winter_fleet.runner.harness.adapter import HarnessSpawnError
from winter_fleet.runner.harness.json_value import JsonValue, decode_json
from winter_fleet.runner.harness.process_launch import IProcessLauncher, LaunchedProcess
from winter_fleet.runner.harness.sentinel import ModelReply, ProviderRefusal, SentinelTurn
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.sentinel_lease import (
    HubAccess,
    ISentinelHub,
    NotesConflict,
    OfferedWake,
    SeatLost,
    TakenConversation,
)
from winter_fleet.runner.process.child_env import WorkerEnvFileError
from winter_fleet.runner.process.owned_process import IOwnedProcessControl
from winter_fleet.runner.sentinels.bindings import SentinelBindings, SentinelRun, StartRefused
from winter_fleet.runner.sentinels.conversations import (
    IWriteConversationRepository,
    OpenedConversation,
    SessionProcess,
)
from winter_fleet.runner.sentinels.internal.bounded_call import call_within
from winter_fleet.runner.sentinels.internal.conversation_directory import conversation_directory
from winter_fleet.runner.sentinels.internal.conversation_files import (
    conversation_cwd,
    create_private,
    read_captured,
    resumed_paths,
    stderr_path,
    stdout_path,
)
from winter_fleet.runner.sentinels.internal.socket_thread import WakeSocketThread
from winter_fleet.runner.sentinels.internal.wake_socket import Wake
from winter_fleet.runner.sentinels.message import conflict_message, first_message, wake_message
from winter_fleet.runner.sentinels.records import RunIdentity, RunRecords
from winter_fleet.runner.sentinels.teardown import stop_session
from winter_fleet.runner.sentinels.turns import ConversationSender, TurnCollector, TurnSends, TurnStream
from winter_fleet.runner.throttle.marking import LimitedInvocation, UsageLimitMarks

_log = get_logger("winter_fleet.runner.sentinels")

#: How long after the last answered renewal the next is sent.
RENEW_SECONDS = 20.0
#: How long the session outlives the last answered renewal; the hub gives the seat away after 120.
SILENCE_SECONDS = 100.0
#: How long the model may take to reply at all.
START_SECONDS = 300.0
_RETRY_SECONDS = 5.0
_CALL_SECONDS = 2.5
#: A request's connect, write, read and pool wait are each bounded on their own.
_CALL_PHASES = 4
#: How long an ending the hub does not take is sent, with its seat still renewed, before less is asked of it.
SETTLE_SECONDS = 100.0
_DETAIL_CHARS = 2000

_CP_BEFORE_LAUNCH = crashpoint(
    "sentineldrive.open.after-record.before-launch", "the conversation is recorded; nothing of it is launched"
)
_CP_BEFORE_PROCESS_RECORD = crashpoint(
    "sentineldrive.launch.after-launch.before-record", "the session's child is launched, held and armed; not recorded"
)
_CP_BEFORE_DISARM = crashpoint(
    "sentineldrive.launch.after-record.before-disarm", "the session's process is recorded; it is still held and armed"
)
_CP_BEFORE_STARTED = crashpoint(
    "sentineldrive.start.after-reply.before-started", "the model replied in a running session; the hub is not told"
)
_CP_BEFORE_START_RECORD = crashpoint(
    "sentineldrive.start.after-started.before-record", "the hub started the wake; the runner has not recorded it"
)
_CP_BEFORE_USAGE = crashpoint(
    "sentineldrive.end.after-stop.before-usage", "the session is over; its usage is not recorded"
)
_CP_BEFORE_CLEANUP = crashpoint(
    "sentineldrive.end.after-usage.before-cleanup", "the usage is recorded; the directory and socket still stand"
)
_CP_BEFORE_NEXT_RECORD = crashpoint(
    "sentineldrive.next.after-close.before-record", "the hub handed over the next wake; the runner has not recorded it"
)
_CP_BEFORE_END = crashpoint(
    "sentineldrive.end.after-close.before-end", "the wake is closed at the hub; the conversation is not ended there"
)
_CP_BEFORE_END_RECORD = crashpoint(
    "sentineldrive.end.after-end.before-record", "the hub ended the conversation; the runner still holds it open"
)


@dataclass(frozen=True)
class DriverPorts:
    """What every driver of one runner works through."""

    hub: ISentinelHub
    conversations: IWriteConversationRepository
    records: RunRecords
    marks: UsageLimitMarks
    bindings: SentinelBindings
    launcher: IProcessLauncher
    process: IOwnedProcessControl
    clock: IClock
    monotonic: IMonotonicClock
    runner_data: Path
    #: The native hub client the ``winter`` tool runs, pinned before the conversation was taken.
    client: Path
    #: Where the runner's own worker API answers.
    worker_url: str
    sends: TurnSends
    #: Whether a brake or the throttle gate keeps the runner from starting work, asked afresh before each further event.
    held_back: Callable[[], bool]
    #: Whether the runner still takes events: not once it is asked to stop.
    accepting: Callable[[], bool]


@domain_model
@dataclass(frozen=True)
class _Ending:
    """How a stopped conversation is to be settled: the wake's ``outcome``, when it is to be closed, and the cause. A
    ``finished`` wake's close decides the cause afresh."""

    cause: RunnerEndCause
    outcome: RunnerCloseOutcome | None = None
    detail: str | None = None


@collaborator
@dataclass
class _Event:
    """The wake in hand, and how far its event has come. ``notes_revision`` is the one its close names; ``None`` keeps a
    person's notes."""

    wake: OfferedWake
    notes_revision: int | None
    #: When the hub was first asked to start the wake. The event's limit runs from here, answered or not.
    start_asked: tuple[datetime, float] | None = None
    started: bool = False
    start_recorded: bool = False
    #: The conflict the model was given, once it was, and whether what it saved after that was judged.
    merging: NotesConflict | None = None
    merge_judged: bool = False

    def over(self, limit: timedelta, now: float) -> bool:
        """Whether the event has run for ``limit`` at the monotonic instant ``now``."""
        return self.start_asked is not None and now - self.start_asked[1] >= limit / timedelta(seconds=1)


class _Session:
    """The running turn, and what has been read of its output."""

    def __init__(
        self,
        run: SentinelRun,
        turn: SentinelTurn,
        child: LaunchedProcess,
        identity: RunIdentity,
        turns: TurnCollector,
        output: IO[bytes],
        launched_at: float,
        *,
        stdout: Path,
        stderr: Path,
    ) -> None:
        self.run = run
        self.turn = turn
        self.child = child
        self.identity = identity
        self.turns = turns
        self.output = output
        self.launched_at = launched_at
        self.stdout = stdout
        self.stderr = stderr
        #: How many lines the transcript has, once the turn is over.
        self.transcript_lines = identity.lines_before
        #: Whether the turn is over, so that whatever it left unfinished never ends.
        self.over = False
        self.partial = b""
        self.confirmed = False
        self.replied = False
        self.refusal: str | None = None

    @property
    def process(self) -> SessionProcess:
        return SessionProcess(self.child.pid, self.child.pgid, self.child.process_start_time)


class SentinelDriver:
    """One conversation's driver. ``counts`` is whether its session takes one of the runner's agents, and ``taken_at``
    the monotonic instant the seat was asked for, from which the lease's silence is measured."""

    def __init__(
        self, conversation: TakenConversation, ports: DriverPorts, *, counts: bool, taken_at: float | None = None
    ) -> None:
        self._conversation = conversation
        self._ports = ports
        self._counts = counts
        self._answered_at = ports.monotonic.monotonic() if taken_at is None else taken_at
        self._renew_after = 0.0
        self._call_after = 0.0
        self._stop = threading.Event()
        #: What the conversation holds open on this host, released together once its session is dead.
        self._resources = ExitStack()
        #: What the turn running holds of its own, released before another is launched.
        self._turn_resources = ExitStack()
        self._socket: WakeSocketThread | None = None
        self._session: _Session | None = None
        self._sender = ConversationSender(ports.conversations, ports.hub)
        self._stream = TurnStream(
            self._sender,
            ports.sends,
            conversation.conversation_id,
            ports.monotonic,
        )
        self._secrets: tuple[str, ...] = () if conversation.access is None else (conversation.access.token,)
        #: The last revision of the seat's notes the model was given.
        self._notes_given: int = conversation.notes.revision
        self._event = _Event(conversation.wake, self._notes_given)
        self._settling_since: float | None = None
        #: Why this driver is stopping the session, kept when a step fails part way through the stop.
        self._cut: _Ending | None = None
        self._ending: _Ending | None = None
        self._done = False

    @property
    def conversation_id(self) -> str:
        return self._conversation.conversation_id

    @property
    def counts(self) -> bool:
        return self._counts

    def request_stop(self) -> None:
        """End the conversation at the next step, killing a turn still running. Safe from any thread."""
        self._stop.set()

    def step(self) -> bool:
        """Make one pass; whether there is more to do."""
        if self._done:
            return False
        self._stream.tend()
        if self._silent():
            self._lose("no renewal was answered")
            return False
        self._renew_if_due()
        if self._done:
            return False
        if self._ending is None:
            if self._cut is not None:
                self._cut_short(self._cut)
            elif self._session is None:
                self._open()
            else:
                self._watch(self._session)
        if self._ending is not None and not self._done:
            self._settle(self._ending)
        return not self._done

    def abandon(self) -> None:
        """Stop the session, charge it and release what it holds after a fault no step recovered from. The conversation
        is left for the runner's next tick to end at the hub."""
        if self._done:
            return
        self._done = True
        try:
            if self._ending is None:
                self._wind_down()
        except Exception:
            _log.exception("abandoned sentinel not wound down", conversation_id=self.conversation_id)
        try:
            self._tear_down()
        finally:
            cut = None if self._event.merging is not None else self._cut
            cause = ConversationEnd.RUNNER_STOPPED if cut is None else cut.cause
            self._ports.conversations.record_stopped(self.conversation_id, cause)

    # -- the lease --------------------------------------------------------------------------------------------------

    def _silent(self) -> bool:
        return self._ports.monotonic.monotonic() - self._answered_at >= SILENCE_SECONDS

    def _renew_if_due(self) -> None:
        now = self._ports.monotonic.monotonic()
        if now - self._answered_at < RENEW_SECONDS or now < self._renew_after:
            return
        try:
            self._ask(
                lambda timeout: self._ports.hub.renew_seat(
                    self.conversation_id, self._conversation.lease_version, timeout=timeout
                )
            )
        except SeatLost as exc:
            self._lose(str(exc))
        except HubClientError as exc:
            _log.warning("sentinel lease not renewed", conversation_id=self.conversation_id, detail=str(exc))
            self._renew_after = self._ports.monotonic.monotonic() + _RETRY_SECONDS
        else:
            # Measured from before the call, never later than the hub's own reckoning.
            self._answered_at = now

    def _call_timeout(self) -> float:
        """A bound on each phase of a call that keeps the whole of it inside the lease's silence."""
        left = SILENCE_SECONDS - (self._ports.monotonic.monotonic() - self._answered_at)
        return max(0.05, min(_CALL_SECONDS, left / _CALL_PHASES))

    def _ask[T](self, call: Callable[[float], T]) -> T:
        """Make a hub call on a thread of its own and wait for it no longer than the lease allows: a request's timeout
        bounds each read, never a name lookup or an answer that trickles in."""
        timeout = self._call_timeout()
        return call_within(timeout * _CALL_PHASES, lambda: call(timeout))

    def _lose(self, why: str) -> None:
        """The seat is another's, or may soon be: stop the session and tell the hub nothing."""
        _log.warning("sentinel seat lost", conversation_id=self.conversation_id, detail=why)
        if self._ending is None:
            self._wind_down()
        self._finish(ConversationEnd.RUNNER_LOST)

    # -- launching --------------------------------------------------------------------------------------------------

    def _open(self) -> None:
        if self._stop.is_set():
            self._ending = _Ending(ConversationEnd.RUNNER_STOPPED)
            return
        access = self._conversation.access
        if access is None:
            self._fail_start("the hub gave the conversation no credential")
            return
        self._starting(lambda: self._launch(access))

    def _starting(self, launch: Callable[[], None]) -> None:
        """Run ``launch``; anything it raises is a failed start."""
        try:
            launch()
        except (StartRefused, HarnessSpawnError, WorkerEnvFileError, OSError) as exc:
            self._fail_start(str(exc))
        except Exception as exc:
            _log.exception("sentinel launch failed", conversation_id=self.conversation_id)
            self._fail_start(f"the launch failed: {type(exc).__name__}")

    def _launch(self, access: HubAccess) -> None:
        ports, conversation = self._ports, self._conversation
        run = ports.bindings.choose(conversation.session)
        env = ports.bindings.environment(run.harness_id)
        opened_at = ports.clock.now()
        session_id = run.launch.mint_session(opened_at)
        socket = WakeSocketThread(ports.client, name=self.conversation_id)
        self._secrets = (access.token, socket.secret)
        wake = conversation.wake
        ports.conversations.open_conversation(
            OpenedConversation(
                conversation_id=self.conversation_id,
                sentinel_name=conversation.sentinel_name,
                project_slug=conversation.project_slug,
                lease_version=conversation.lease_version,
                counts=self._counts,
                harness_id=run.harness_id,
                session_id=session_id,
                secret_hash=hashlib.sha256(socket.secret.encode()).hexdigest(),
                wake_id=wake.wake_id,
                wake_summary=wake.summary,
                queued_behind=wake.queued_behind,
            ),
            opened_at=opened_at,
        )
        _CP_BEFORE_LAUNCH.reached()
        resources = self._resources
        cwd = resources.enter_context(conversation_directory(ports.runner_data, self.conversation_id))
        path = socket.open()
        resources.callback(socket.close)
        self._socket = socket
        self._register_wake(socket, access)
        turn = SentinelTurn(
            binary=run.binary,
            version=run.version,
            cwd=cwd,
            session_id=session_id,
            resume=False,
            prompt=first_message(conversation.instructions, conversation.notes, wake),
            env=env,
            socket=path,
            secret=socket.secret,
            model=run.model,
            effort=run.effort,
            compaction_window=run.compaction_window,
        )
        identity = RunIdentity(
            conversation_id=self.conversation_id,
            harness_id=run.harness_id,
            session_id=session_id,
            cwd=conversation_cwd(ports.runner_data, self.conversation_id),
            opened_at=opened_at,
            version=run.version,
            model=run.model,
            effort=run.effort,
        )
        stdout, stderr = (locate(ports.runner_data, self.conversation_id) for locate in (stdout_path, stderr_path))
        turns = TurnCollector(
            ports.conversations,
            ports.records.transcript(identity),
            identity,
            wake_id=wake.wake_id,
            scrub=self._scrubbed,
        )
        self._launch_turn(run, turn, identity, turns, stdout=stdout, stderr=stderr)

    def _register_wake(self, socket: WakeSocketThread, access: HubAccess) -> None:
        """Hold the session's commands back until the hub knows the wake in hand started."""
        socket.register(
            Wake(
                token=access.token,
                url=access.hub_url,
                tenant=access.tenant_id,
                traceparent="",
                worker_url=self._ports.worker_url,
            )
        )

    def _resume(self, before: _Session, prompt: str) -> None:
        """Launch the session's next turn, in the same transcript, so the collector goes on from the place it
        reached."""
        ports, lines = self._ports, before.transcript_lines
        generation = before.identity.generation + 1
        stdout, stderr = resumed_paths(ports.runner_data, self.conversation_id, generation, lines)
        self._launch_turn(
            before.run,
            replace(before.turn, resume=True, prompt=prompt),
            replace(before.identity, opened_at=ports.clock.now(), generation=generation, lines_before=lines),
            before.turns,
            stdout=stdout,
            stderr=stderr,
        )

    def _launch_turn(
        self,
        run: SentinelRun,
        turn: SentinelTurn,
        identity: RunIdentity,
        turns: TurnCollector,
        *,
        stdout: Path,
        stderr: Path,
    ) -> None:
        """Launch ``turn`` in the conversation's directory, printing to ``stdout`` and ``stderr``, and record it."""
        ports, resources = self._ports, self._turn_resources
        for file in (stdout, stderr):
            resources.callback(file.unlink, missing_ok=True)
        with create_private(stdout) as out, create_private(stderr) as err:
            output = resources.enter_context(stdout.open("rb"))
            child = resources.enter_context(
                run.launch.launch(turn, ports.launcher, stdout=out, stderr=err, defer_disarm=True)
            )
        # Held here at once, so whatever fails from now on still stops the child.
        self._session = _Session(
            run=run,
            turn=turn,
            child=child,
            identity=identity,
            turns=turns,
            output=output,
            launched_at=ports.monotonic.monotonic(),
            stdout=stdout,
            stderr=stderr,
        )
        _CP_BEFORE_PROCESS_RECORD.reached()
        ports.conversations.record_process(self.conversation_id, self._session.process)
        _CP_BEFORE_DISARM.reached()
        child.confirm_durable()
        _log.info(
            "sentinel session launched",
            conversation_id=self.conversation_id,
            wake_id=self._event.wake.wake_id,
            harness_id=run.harness_id,
            pid=child.pid,
            resumed=turn.resume,
        )

    def _fail_start(self, detail: str) -> None:
        self._cut_short(_Ending(ConversationEnd.START_FAILED, detail=detail))

    def _cut_short(self, ending: _Ending) -> None:
        """Stop the session for ``ending``'s cause. A start that failed over a usage limit ends as that instead."""
        self._cut = ending
        limit = self._wind_down()
        if self._event.merging is not None:
            self._keep_the_persons_notes()
            return
        self._release()
        if limit is not None and ending.cause is ConversationEnd.START_FAILED:
            ending = _Ending(ConversationEnd.USAGE_LIMIT, detail=limit)
        self._ending = ending

    # -- the turn ---------------------------------------------------------------------------------------------------

    def _watch(self, session: _Session) -> None:
        ports = self._ports
        # Asked before the output is read, so an exited turn's output is read whole.
        alive = ports.process.is_alive(session.child.pid, session.child.process_start_time)
        try:
            self._read(session, whole=not alive)
        except HarnessSpawnError as exc:
            self._fail_start(str(exc))
            return
        if alive:
            self._send_turns(session)
        now = ports.monotonic.monotonic()
        if not alive:
            self._turn_ended(session)
        elif self._stop.is_set():
            self._cut_short(_Ending(ConversationEnd.RUNNER_STOPPED))
        elif self._event.over(self._conversation.event_time_limit, now):
            self._cut_short(_Ending(ConversationEnd.TIME_LIMIT, outcome=WakeOutcome.TIME_LIMIT))
        elif not session.replied and now - session.launched_at >= START_SECONDS:
            self._fail_start(session.refusal or "the model made no reply in 5 minutes")
        elif self._event.started and not self._event.start_recorded:
            self._record_start()
        elif session.replied and not self._event.started and now >= self._call_after:
            try:
                self._announce_start(session)
            except SeatLost as exc:
                self._lose(str(exc))
            except HubClientError as exc:
                self._call_failed("start", exc)

    def _send_turns(self, session: _Session) -> None:
        """Keep the turns that ended and start sending them; the hub's answer is never waited on. Those of a wake not
        started wait, since one given back to its queue is no longer this conversation's."""
        if self._event.started and session.turns.collect(over=session.over):
            self._stream.more()
            self._stream.tend()

    def _read(self, session: _Session, *, whole: bool) -> None:
        """Take in each event printed since the last pass; raises
        :class:`~winter_fleet.runner.harness.adapter.HarnessSpawnError` when the first confirms no tools."""
        session.partial += session.output.read()
        *lines, session.partial = session.partial.split(b"\n")
        if whole and session.partial:
            lines, session.partial = [*lines, session.partial], b""
        for line in lines:
            if line.strip():
                self._take_in(session, _event(line))

    def _take_in(self, session: _Session, event: JsonValue) -> None:
        launch = session.run.launch
        if not session.confirmed:
            if isinstance(event, dict) and isinstance(refused := launch.reply(event), ProviderRefusal):
                raise HarnessSpawnError(refused.detail)
            launch.confirm_lockdown(event, turn=session.turn, child=session.child, process=self._ports.process)
            session.confirmed = True
            return
        if session.replied or not isinstance(event, dict):
            return
        said = launch.reply(event)
        if isinstance(said, ProviderRefusal):
            session.refusal = said.detail
        elif isinstance(said, ModelReply):
            session.replied = True
            _CP_BEFORE_STARTED.reached()

    def _announce_start(self, session: _Session) -> None:
        """Tell the hub the wake started. Only its answer lets the session's commands through."""
        ports, conversation = self._ports, self._conversation
        if self._event.start_asked is None:
            # Kept by this host's own clock, from before the first call, so a skewed or silent hub cannot stretch it.
            self._event.start_asked = (ports.clock.now(), ports.monotonic.monotonic())
        at, _ = self._event.start_asked
        self._ask(
            lambda timeout: ports.hub.start_wake(
                self.conversation_id,
                self._event.wake.wake_id,
                conversation.lease_version,
                session_id=session.turn.session_id,
                at=at,
                timeout=timeout,
            )
        )
        self._event.started = True
        self._settling_since = None
        if self._ending is None and self._socket is not None:
            self._socket.started()
        self._send_turns(session)
        _log.info("sentinel wake started", conversation_id=self.conversation_id, wake_id=self._event.wake.wake_id)
        _CP_BEFORE_START_RECORD.reached()
        self._record_start()

    def _record_start(self) -> None:
        """Repeated by the next step when the store refuses it: the session's commands never wait on this record."""
        if self._event.start_asked is not None:
            self._ports.conversations.record_wake_started(self.conversation_id, started_at=self._event.start_asked[0])
            self._event.start_recorded = True

    def _turn_ended(self, session: _Session) -> None:
        errors = self._stderr_tail(session)
        limit = self._wind_down()
        if self._event.merging is not None:
            if limit is not None or not session.replied:
                self._keep_the_persons_notes()
                return
            self._ending = _Ending(ConversationEnd.ROTATED, outcome=WakeOutcome.FINISHED)
        elif limit is not None:
            outcome = WakeOutcome.USAGE_LIMIT if session.replied else None
            self._ending = _Ending(ConversationEnd.USAGE_LIMIT, outcome=outcome, detail=limit)
        elif session.replied:
            self._ending = _Ending(ConversationEnd.ROTATED, outcome=WakeOutcome.FINISHED)
        else:
            detail = session.refusal or errors or "the session exited before the model replied"
            self._ending = _Ending(ConversationEnd.START_FAILED, detail=detail)
        if self._ending.outcome is not WakeOutcome.FINISHED:
            self._release()

    def _stderr_tail(self, session: _Session) -> str:
        text = read_captured(session.stderr)
        return self._scrubbed(text.strip())[-_DETAIL_CHARS:]

    # -- the notes --------------------------------------------------------------------------------------------------

    def _conflicted(self, conflict: NotesConflict) -> None:
        """A person corrected the notes since the revision the close named. The first time the model is given both
        texts. The close after that turn names the same revision again, so it is answered with what the model has saved
        by then, and only something new, over a correction that has not moved, is then closed with its revision."""
        self._settling_since = None
        given = self._event.merging
        if given is None:
            self._event.merging = conflict
            now = self._ports.monotonic.monotonic()
            if self._stop.is_set() or self._event.over(self._conversation.event_time_limit, now):
                self._keep_the_persons_notes()
            else:
                self._merge(conflict)
        elif (
            not self._event.merge_judged
            and conflict.revision == given.revision
            and conflict.saved_text != given.saved_text
        ):
            self._event.merge_judged = True
            self._event.notes_revision = conflict.revision
        else:
            self._event.notes_revision = None

    def _merge(self, conflict: NotesConflict) -> None:
        """Resume the session with both texts. The event's limit goes on from where it was."""
        before = self._session
        assert before is not None  # only a turn that finished is closed with notes
        self._ending = None
        self._session = None
        try:
            self._turn_resources.close()
            self._resume(before, conflict_message(conflict))
            self._notes_given = conflict.revision
        except Exception as exc:
            _log.warning("sentinel's notes not merged", conversation_id=self.conversation_id, detail=str(exc))
            self._cut_short(_Ending(ConversationEnd.RUNNER_STOPPED))

    def _keep_the_persons_notes(self) -> None:
        """The event itself finished, so it closes as that, dropping what the model saved."""
        self._event.notes_revision = None
        self._ending = _Ending(ConversationEnd.ROTATED, outcome=WakeOutcome.FINISHED)

    # -- the next event ---------------------------------------------------------------------------------------------

    def _parting(self, session: _Session) -> RunnerEndCause | None:
        """Why the conversation takes no further event, or ``None`` when it does. The runner's ``on_decline`` is not
        asked: between events there is no session to hold."""
        ports = self._ports
        if self._stop.is_set() or not ports.accepting():
            return ConversationEnd.RUNNER_STOPPED
        if ports.held_back():
            return ConversationEnd.HELD_BACK
        breach = ports.records.rotation(session.identity, self._conversation.session)
        if breach is not None:
            _log.info("rotating sentinel conversation", conversation_id=self.conversation_id, breached=breach)
            return ConversationEnd.ROTATED
        return None

    def _take_up(self, before: _Session, wake: OfferedWake) -> None:
        """Resume the session with the wake the hub handed over."""
        self._event = _Event(wake, self._notes_given)
        self._ending = self._cut = self._session = None
        self._settling_since = None
        self._starting(lambda: self._launch_next(before, wake))

    def _launch_next(self, before: _Session, wake: OfferedWake) -> None:
        _CP_BEFORE_NEXT_RECORD.reached()
        # What the finished turn printed goes first: a restart charges the run whose output it finds.
        self._turn_resources.close()
        self._ports.conversations.record_next_wake(
            self.conversation_id, wake.wake_id, summary=wake.summary, queued_behind=wake.queued_behind
        )
        access, socket = self._conversation.access, self._socket
        assert access is not None and socket is not None  # held from the first launch until the conversation is over
        self._register_wake(socket, access)
        before.turns.work_on(wake.wake_id)
        self._resume(before, wake_message(wake))

    # -- ending -----------------------------------------------------------------------------------------------------

    def _wind_down(self) -> str | None:
        """Stop the session, mark a usage limit it met, and charge what it used. Answers the limit's own text, for a
        turn that exited over one. What the conversation holds stays until :meth:`_release`."""
        ports, session = self._ports, self._session
        if session is None:
            return None
        killed = stop_session(ports.process, session.process, ports.monotonic)
        output = None if killed else ports.records.output(session.identity, session.stdout)
        if output is None or not ports.records.concluded(session.identity, output):
            # Its turn can outlive the process, so it is stopped before what it used is read.
            ports.records.orphan(session.identity)
            output = ports.records.output(session.identity, session.stdout)
        session.transcript_lines = session.identity.lines_before + len(output.lines)
        session.over = True
        self._send_turns(session)
        _CP_BEFORE_USAGE.reached()
        limit = ports.records.limit(session.identity, output)
        if limit is not None:
            ports.marks.mark(
                limit,
                harness_id=session.run.harness_id,
                invocation=LimitedInvocation(
                    self.conversation_id, self._conversation.lease_version, session.identity.generation, "worker"
                ),
                at=ports.clock.now(),
            )
        ports.records.charge(session.identity, output)
        self._stream.more()
        self._stream.tend()
        _CP_BEFORE_CLEANUP.reached()
        return None if limit is None else limit.detail

    def _tear_down(self) -> None:
        """Only what must not outlive the driver: the session, then what it held."""
        try:
            if self._session is not None and self._ending is None:
                stop_session(self._ports.process, self._session.process, self._ports.monotonic)
        finally:
            self._release()

    def _release(self) -> None:
        self._socket = None
        for resources in (self._turn_resources, self._resources):
            try:
                resources.close()
            except Exception as exc:
                # Whatever is left is removed when the runner next starts.
                _log.error("sentinel's files not removed", conversation_id=self.conversation_id, detail=str(exc))

    def _settle(self, ending: _Ending) -> None:
        """Close the wake, then end the conversation. What got no answer is sent again until the lease is lost."""
        if self._ports.monotonic.monotonic() < self._call_after and not self._stop.is_set():
            return
        try:
            self._tell(ending)
        except SeatLost as exc:
            self._lose(str(exc))
        except HubClientError as exc:
            self._call_failed("end", exc)
            if self._stop.is_set():
                self._leave_to_the_tick()
            else:
                self._ask_less(ending)

    def _ask_less(self, ending: _Ending) -> None:
        """Hold no seat for good over a call the hub keeps failing: after a while send the end without the close, which
        settles the wake by itself, then leave the end to the tick and the seat to run out."""
        now = self._ports.monotonic.monotonic()
        if self._settling_since is None:
            self._settling_since = now
        if now - self._settling_since < SETTLE_SECONDS:
            return
        current = self._ending or ending
        if current.outcome is None:
            self._leave_to_the_tick()
            return
        self._settling_since = now
        if self._event.started or current.cause is ConversationEnd.USAGE_LIMIT:
            self._ending = replace(current, outcome=None)
        else:
            # The hub still has the wake unstarted and queues it again, so this runner must wait before it is offered.
            detail = "the hub did not acknowledge the model's first reply"
            self._ending = _Ending(ConversationEnd.START_FAILED, detail=detail)

    def _leave_to_the_tick(self) -> None:
        """The hub does not take the end: record the cause for a tick, here or after a restart, to send. A wake whose
        close never arrived ends with the runner's stop, since nothing would say how it closed."""
        ending = self._ending
        cause = ConversationEnd.RUNNER_STOPPED
        if ending is not None and ending.outcome is None:
            cause = ending.cause
        self._release()
        self._ports.conversations.record_stopped(self.conversation_id, cause)
        self._done = True

    def _tell(self, ending: _Ending) -> None:
        ports, conversation = self._ports, self._conversation
        seat = (self.conversation_id, self._event.wake.wake_id, conversation.lease_version)
        cause = ending.cause
        if ending.outcome is not None:
            if not self._event.started and self._session is not None:
                self._announce_start(self._session)
            # First, since the close judges the sentinel's spend limit.
            self._sender.send_invocations(self.conversation_id, self._ask)
            outcome = ending.outcome
            revision = self._event.notes_revision if outcome is WakeOutcome.FINISHED else None
            reply = self._ask(
                lambda timeout: ports.hub.close_wake(*seat, outcome, notes_revision=revision, timeout=timeout)
            )
            if reply.notes_conflict is not None:
                self._conflicted(reply.notes_conflict)
                return
            if outcome is WakeOutcome.FINISHED:
                cause = reply.ends_as()
                if reply.next is not None and self._session is not None:
                    parting = self._parting(self._session)
                    if parting is None:
                        self._take_up(self._session, reply.next)
                        return
                    cause = parting
            # Closed for good, so what is sent again from here is the end alone.
            self._ending = replace(ending, cause=cause, outcome=None)
            self._settling_since = None
            self._release()
            _CP_BEFORE_END.reached()
        detail = None if ending.detail is None else self._scrubbed(ending.detail)[:_DETAIL_CHARS]
        self._ask(
            lambda timeout: ports.hub.end_conversation(
                self.conversation_id, conversation.lease_version, cause, detail, timeout=timeout
            )
        )
        self._finish(cause)

    def _call_failed(self, call: str, exc: HubClientError) -> None:
        _log.warning("sentinel call not answered", conversation_id=self.conversation_id, call=call, detail=str(exc))
        self._call_after = self._ports.monotonic.monotonic() + _RETRY_SECONDS

    def _finish(self, cause: ConversationEnd) -> None:
        self._release()
        _CP_BEFORE_END_RECORD.reached()
        self._ports.conversations.end_conversation(self.conversation_id, cause, ended_at=self._ports.clock.now())
        self._done = True
        _log.info("sentinel conversation ended", conversation_id=self.conversation_id, cause=cause.value)

    def _scrubbed(self, text: str) -> str:
        """``text`` with the conversation's credential and its tool server's secret taken out."""
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return redact_tokens(text)


def _event(line: bytes) -> JsonValue:
    try:
        return decode_json(line)
    except ValueError:
        return None
