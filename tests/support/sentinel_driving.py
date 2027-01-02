"""One runner's sentinel drivers over a real store, a real stub session and a scripted hub, on clocks the test moves."""

from __future__ import annotations

import json
import shutil
import sys
import time
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.support import stub_claude
from tests.support.child_launch import CHILDREN
from tests.support.claude_code_adapter import adapter
from tests.support.runner_fakes import make_host_stores, make_store, make_stores
from tests.support.sentinel_hub import FakeSentinelHub
from winter_fleet.foundation.clock import FixedClock, IMonotonicClock, ManualMonotonicClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.harness.binding_selection import BindingSelection
from winter_fleet.runner.harness.capability_snapshot import HarnessVersionCache
from winter_fleet.runner.harness.claude_code.declaration import CLAUDE_CODE_DECLARATION
from winter_fleet.runner.harness.claude_code.section import CLAUDE_CODE_HARNESS_ID
from winter_fleet.runner.harness.claude_code.transcript import ClaudeCodeTranscriptSource
from winter_fleet.runner.harness.internal.process_launcher import ProcessLauncher
from winter_fleet.runner.harness.registry import HarnessBinding, HarnessRegistry
from winter_fleet.runner.harness.transcript import TranscriptErrorFactory
from winter_fleet.runner.hub.sentinel_lease import TakenConversation
from winter_fleet.runner.process.child_env import AllowlistedEnv
from winter_fleet.runner.process.internal.linux_process_probe import LinuxProcessProbe
from winter_fleet.runner.sentinels.bindings import SentinelBindings
from winter_fleet.runner.sentinels.driver import DriverPorts, SentinelDriver
from winter_fleet.runner.sentinels.records import RunRecords
from winter_fleet.runner.sentinels.recovery import SentinelRecovery
from winter_fleet.runner.sentinels.turns import TurnSends
from winter_fleet.runner.throttle.marking import UsageLimitMarks

TOOLS = ["WebSearch", "WebFetch", "mcp__winter__winter"]
MODEL = "claude-opus-4-8"
NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
WAIT_SECONDS = 20.0


def reply(text: str = "On it.", *, message_id: str = "msg_1", tokens: int = 100) -> dict[str, Any]:
    """One assistant message, as both the printed stream and the transcript spell it."""
    usage = {"input_tokens": tokens, "output_tokens": tokens}
    message = {"id": message_id, "model": MODEL, "content": [{"type": "text", "text": text}], "usage": usage}
    return {"type": "assistant", "message": message}


def calls_winter(use_id: str, *args: str) -> dict[str, Any]:
    """The transcript's line for one call of the runner's own tool."""
    use = {"type": "tool_use", "id": use_id, "name": "mcp__winter__winter", "input": {"args": list(args)}}
    return {"type": "assistant", "message": {"id": f"msg_{use_id}", "model": MODEL, "content": [use]}}


def answers(use_id: str, answer: object) -> dict[str, Any]:
    """The transcript's line for what that call answered."""
    text = json.dumps(answer)
    return {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use_id, "content": text}]},
    }


def provider_error(kind: str, text: str) -> dict[str, Any]:
    """The assistant message the CLI makes itself when the provider refuses a turn."""
    message = {"id": "msg_error", "model": "<synthetic>", "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "error": kind, "is_api_error_message": True, "isApiErrorMessage": True} | {
        "message": message
    }


def result(cost: float = 0.25, *, error: bool = False) -> dict[str, Any]:
    usage = {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    return {"type": "result", "is_error": error, "result": "Done.", "total_cost_usd": cost, "usage": usage}


class SteppedMonotonicClock(ManualMonotonicClock):
    """Moves only when a test advances it or something sleeps, and a sleep also really waits, so a real process has the
    time it is given."""

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        time.sleep(seconds)


@dataclass(frozen=True)
class Run:
    """One launch of the stub."""

    argv: list[str]
    prompt: str
    env: dict[str, str]
    cwd: str
    pid: int


class DrivingWorld:
    def __init__(
        self,
        root: Path,
        executor: Executor,
        *,
        monotonic: IMonotonicClock | None = None,
        hub: FakeSentinelHub | None = None,
    ) -> None:
        self.root = root
        self.stub = root / "stub"
        self.stub.mkdir(parents=True, exist_ok=True)
        self.data = root / "runner"
        self.data.mkdir(exist_ok=True)
        script = self.stub / "stub_claude.py"
        shutil.copyfile(stub_claude.__file__, script)
        binary = self.stub / "claude"
        binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{script}" "$@"\n')
        binary.chmod(0o700)
        self.hub = hub or FakeSentinelHub()
        self.clock = FixedClock(NOW)
        self.stepped = SteppedMonotonicClock()
        self.monotonic: IMonotonicClock = monotonic or self.stepped
        self.process = LinuxProcessProbe()
        self.store = make_store(f"sqlite:///{root / 'runner.db'}")
        self.stores = make_stores(self.store)
        worker_env = AllowlistedEnv.of(())
        launcher = ProcessLauncher(self.process, executor=executor, children=CHILDREN)
        source = ClaudeCodeTranscriptSource(str(self.stub / "projects"), TranscriptErrorFactory(get_logger("tests")))
        claude = adapter(
            executor,
            binary=str(binary),
            process=self.process,
            launcher=launcher,
            worker_env=worker_env,
            transcript_source=source,
        )
        self.registry = HarnessRegistry({CLAUDE_CODE_HARNESS_ID: HarnessBinding(claude, source)})
        self.records = RunRecords(self.registry, self.stores.usage, self.clock)
        host = make_host_stores(self.store)
        #: What the runner's gate and its stop say between events.
        self.held_back = False
        self.accepting = True
        self.ports = DriverPorts(
            hub=self.hub,
            conversations=self.stores.conversations,
            records=self.records,
            marks=UsageLimitMarks(None, self.stores.usage_limits, host.usage_limits, host.external_usage),
            bindings=SentinelBindings(
                declarations=BindingSelection({CLAUDE_CODE_HARNESS_ID: CLAUDE_CODE_DECLARATION}),
                harnesses=self.registry,
                versions=HarnessVersionCache(self.clock),
                health=None,
                worker_env=worker_env,
                sentinel_env=(),
                env_files=_NoEnvFiles(),
            ),
            launcher=launcher,
            process=self.process,
            clock=self.clock,
            monotonic=self.monotonic,
            runner_data=self.data,
            client=Path("/bin/echo"),
            worker_url="http://127.0.0.1:1",
            sends=TurnSends(self.monotonic),
            held_back=lambda: self.held_back,
            accepting=lambda: self.accepting,
        )
        self.plan()

    def close(self) -> None:
        """End the sends under way, so none opens the store again after the test."""
        self.hub.resume.set()
        self.ports.sends.stop(WAIT_SECONDS)

    def plan(self, **plan: Any) -> None:
        """What the next session does; with nothing said, one reply and a finished turn."""
        default = {"tools": TOOLS, "says": [reply()], "result": result(), "transcript": [reply()]}
        (self.stub / "plan.json").write_text(json.dumps(default | plan))

    def writes(self, *lines: dict[str, Any]) -> None:
        """Add ``lines`` to the newest session's transcript, as the session does while its turn runs."""
        run = self.runs()[-1]
        named = "--resume" if "--resume" in run.argv else "--session-id"
        session = run.argv[run.argv.index(named) + 1]
        with (self.stub / "projects" / run.cwd.replace("/", "-") / f"{session}.jsonl").open("a") as transcript:
            transcript.write("".join(json.dumps(line) + "\n" for line in lines))

    def plan_resumed(self, **plan: Any) -> None:
        """What a session resumed for a second turn does, by the same default."""
        again = [reply("Saved.", message_id="msg_again")]
        default = {"tools": TOOLS, "says": again, "result": result(), "transcript": again}
        (self.stub / "resumed.json").write_text(json.dumps(default | plan))

    def release(self) -> None:
        (self.stub / "release").touch()

    def driver(self, conversation: TakenConversation) -> SentinelDriver:
        return SentinelDriver(conversation, self.ports, counts=False)

    def recovery(self) -> SentinelRecovery:
        return SentinelRecovery(
            self.stores.conversations, self.records, self.process, self.monotonic, runner_data=self.data
        )

    def runs(self) -> list[Run]:
        path = self.stub / "runs.jsonl"
        return [Run(**json.loads(line)) for line in path.read_text().splitlines()] if path.exists() else []

    def alive(self, pid: int) -> bool:
        start = self.process.start_time(pid)
        return start is not None and self.process.is_alive(pid, start)

    def step_until(self, driver: SentinelDriver, done: Callable[[], bool]) -> None:
        """Step ``driver`` until ``done``, leaving the monotonic clock where it stands."""
        deadline = time.monotonic() + WAIT_SECONDS
        while not done():
            assert time.monotonic() < deadline, f"never came: answered {self.hub.answered}"
            driver.step()
            time.sleep(0.01)

    def finish(self, driver: SentinelDriver) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while driver.step():
            assert time.monotonic() < deadline, f"never ended: answered {self.hub.answered}"
            time.sleep(0.01)

    def start(self, driver: SentinelDriver) -> Run:
        """Step ``driver`` until the hub was told its wake started; the run that replied."""
        before = len(self.calls("started"))
        self.step_until(driver, lambda: len(self.calls("started")) > before)
        return self.runs()[-1]

    def calls(self, *kinds: str) -> list[tuple[str, ...]]:
        return [call for call in self.hub.answered if call[0] in kinds]

    def leftovers(self) -> list[Path]:
        """Every file and directory conversations left in the runner's own directory."""
        return sorted((self.data / "sentinels").rglob("*")) if (self.data / "sentinels").exists() else []


class _NoEnvFiles:
    def read(self, path: str) -> str:
        raise FileNotFoundError(path)


def wait_until(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.01)
