"""A binding opts into sentinel work with both a restricted launch and a tool report reader."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from winter_fleet.foundation.roles import domain_model
from winter_fleet.runner.harness.adapter import HarnessSpawnError
from winter_fleet.runner.harness.json_value import JsonObject, JsonValue
from winter_fleet.runner.harness.process_launch import IProcessLauncher, LaunchedProcess
from winter_fleet.runner.process.child_env import ChildEnv
from winter_fleet.runner.process.child_processes import StreamTarget
from winter_fleet.runner.process.owned_process import IOwnedProcessControl, kill_owned_process


@domain_model
@dataclass(frozen=True)
class SentinelTurn:
    """Inputs to one launch, deliberately independent of the worker's settings and bundle."""

    binary: str
    version: str
    #: A file the launch keeps beside it is named ``<its name>.*``, so a restart finds what a crash left.
    cwd: Path
    session_id: str
    resume: bool
    prompt: str = field(repr=False)
    env: ChildEnv = field(repr=False)
    socket: Path
    secret: str = field(repr=False)
    #: The harness's own names for what the definition's session asked; ``None`` sends nothing.
    model: str | None = None
    effort: str | None = None
    compaction_window: str | None = None


@domain_model
@dataclass(frozen=True)
class ProviderRefusal:
    """A turn's output saying that the provider, not the model, answered: its own text, never the model's."""

    detail: str


@domain_model
@dataclass(frozen=True)
class ModelReply:
    """The model answered: the turn has begun."""


@domain_model
@dataclass(frozen=True)
class SentinelLaunch:
    """The binding owns the server config for the lifetime of the turn."""

    command: Callable[[SentinelTurn], AbstractContextManager[list[str]]]
    reported_tools: Callable[[JsonObject], tuple[str, ...]]
    tools: tuple[str, str, str]
    #: What one later event says of the model: its reply, the provider's refusal to run it, or ``None`` for neither.
    reply: Callable[[JsonObject], ModelReply | ProviderRefusal | None]
    #: A new session's id, in the harness's own form, for a session opened at an instant.
    mint_session: Callable[[datetime], str]
    session_key: str | None = None
    supports: Callable[[str], bool] = lambda _: True

    def matches(self, opening: JsonObject, session_id: str) -> bool:
        return (self.session_key is None or opening.get(self.session_key) == session_id) and sorted(
            self.reported_tools(opening)
        ) == sorted(self.tools)

    @contextmanager
    def launch(
        self,
        turn: SentinelTurn,
        launcher: IProcessLauncher,
        *,
        stdout: StreamTarget,
        stderr: StreamTarget,
        defer_disarm: bool = False,
    ) -> Generator[LaunchedProcess]:
        """Run the turn while the context is held. ``defer_disarm`` holds the session until ``confirm_durable()``."""
        with self.command(turn) as argv:
            child = launcher.launch(
                argv,
                cwd=str(turn.cwd),
                env=turn.env,
                stdin=turn.prompt,
                stdout=stdout,
                stderr=stderr,
                defer_disarm=defer_disarm,
            )
            yield child

    def confirm_lockdown(
        self, opening: JsonValue, *, turn: SentinelTurn, child: LaunchedProcess, process: IOwnedProcessControl
    ) -> None:
        """Gate start on an exact report, including multiplicity. Never quote untrusted event text."""
        if isinstance(opening, dict) and self.supports(turn.version) and self.matches(opening, turn.session_id):
            return
        kill_owned_process(process, pid=child.pid, process_start_time=child.process_start_time, pgid=child.pgid)
        raise HarnessSpawnError(f"{turn.version}: this harness cannot be held to a sentinel's tools")
