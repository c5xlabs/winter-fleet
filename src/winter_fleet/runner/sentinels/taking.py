"""Taking up sentinels: the tick asks the hub for a conversation until it offers none, and hands each to a driver of its
own. Nothing here waits for a session."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from winter_fleet.foundation.clock import IClock, IMonotonicClock
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.sentinels import ConversationEnd, SentinelServes
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability
from winter_fleet.runner.harness.process_launch import IProcessLauncher
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.flags import FlagsHolder
from winter_fleet.runner.hub.sentinel_lease import ISentinelHub, TakenConversation
from winter_fleet.runner.hub.sentinels import SentinelDeclaration
from winter_fleet.runner.process.owned_process import IOwnedProcessControl
from winter_fleet.runner.sentinels.bindings import SentinelBindings
from winter_fleet.runner.sentinels.conversations import IWriteConversationRepository
from winter_fleet.runner.sentinels.driver import DriverPorts, SentinelDriver
from winter_fleet.runner.sentinels.drivers import SentinelDrivers
from winter_fleet.runner.sentinels.hub_client import HubClientCheck
from winter_fleet.runner.sentinels.records import RecordsConversationUsage, RunRecords
from winter_fleet.runner.throttle.marking import UsageLimitMarks

_log = get_logger("winter_fleet.runner.sentinels")

_END_SECONDS = 5.0


class HeldBack:
    """Whether a brake or the throttle gate keeps the runner from starting work, asked by the settings of the newest
    tick: a conversation outlives the tick that took it, and the settings it was taken by."""

    def __init__(self) -> None:
        self._ask: Callable[[], bool] = lambda: False

    def follow(self, ask: Callable[[], bool]) -> None:
        self._ask = ask

    def __call__(self) -> bool:
        return self._ask()


@dataclass(frozen=True)
class SentinelSeats:
    """What one runner holds its sentinels' seats with, for its whole life: no tick's client or settings are in it,
    since a conversation outlives the tick that took it."""

    drivers: SentinelDrivers
    client: HubClientCheck
    hub: ISentinelHub
    conversations: IWriteConversationRepository
    usage: RecordsConversationUsage
    launcher: IProcessLauncher
    process: IOwnedProcessControl
    clock: IClock
    monotonic: IMonotonicClock
    runner_data: Path
    held_back: HeldBack = field(default_factory=HeldBack)

    def ports(
        self, bindings: SentinelBindings, marks: UsageLimitMarks, *, client: Path, worker_url: str
    ) -> DriverPorts:
        return DriverPorts(
            hub=self.hub,
            conversations=self.conversations,
            records=RunRecords(bindings.harnesses, self.usage, self.clock),
            marks=marks,
            bindings=bindings,
            launcher=self.launcher,
            process=self.process,
            clock=self.clock,
            monotonic=self.monotonic,
            runner_data=self.runner_data,
            client=client,
            worker_url=worker_url,
            sends=self.drivers.sends,
            held_back=self.held_back,
            accepting=self.drivers.accepting,
        )


@dataclass(frozen=True)
class SentinelOutfit:
    """What the tick's own settings decide of the conversations it takes."""

    bindings: SentinelBindings
    marks: UsageLimitMarks


class TakingConfig(Protocol):
    @property
    def sentinels(self) -> tuple[SentinelDeclaration, ...]: ...
    @property
    def local_api_url(self) -> str: ...


class TakingContext(Protocol):
    @property
    def config(self) -> TakingConfig: ...
    @property
    def flags(self) -> FlagsHolder: ...
    @property
    def sentinel_hub(self) -> ISentinelHub: ...
    @property
    def sentinel_seats(self) -> SentinelSeats | None: ...
    @property
    def sentinel_outfit(self) -> SentinelOutfit | None: ...
    def capability_snapshot(self) -> tuple[HarnessCapability, ...]: ...
    def free_agents(self) -> int: ...


@dataclass(frozen=True)
class SentinelTaking:
    """One tick's takes. ``held_back`` asks the gate Fill asks, and is asked only when there is something to take
    with. The conversations already running ask it before each further event, until the next tick's replaces it."""

    ctx: TakingContext
    held_back: Callable[[], bool]

    def run(self) -> None:
        ctx, seats, outfit = self.ctx, self.ctx.sentinel_seats, self.ctx.sentinel_outfit
        if seats is None or outfit is None:
            return
        seats.held_back.follow(self.held_back)
        harnesses = self._harnesses(outfit)
        if not harnesses:
            seats.client.not_needed()
            return
        if not seats.drivers.accepting():
            return
        client = seats.client.find()
        if client is None or self.held_back():
            return
        ports = seats.ports(outfit.bindings, outfit.marks, client=client, worker_url=ctx.config.local_api_url)
        try:
            while self._take_one(seats, ports, harnesses):
                pass
        except HubClientError as exc:
            _log.warning("no sentinel taken: the hub did not answer", detail=str(exc))

    def _harnesses(self, outfit: SentinelOutfit) -> list[HarnessCapability]:
        """The available harnesses that can be held to a sentinel's tools; none while the runner serves no sentinel."""
        ctx = self.ctx
        if not ctx.config.sentinels or not ctx.flags.current().on("sentinels"):
            return []
        launch = outfit.bindings.declarations.sentinel_launch
        return [
            each
            for each in ctx.capability_snapshot()
            if each.available and each.version is not None and launch(each.harness_id, each.version) is not None
        ]

    def _take_one(self, seats: SentinelSeats, ports: DriverPorts, harnesses: Sequence[HarnessCapability]) -> bool:
        ctx = self.ctx
        # The lease runs from the hub's answer, never earlier than the asking.
        asked_at = seats.monotonic.monotonic()
        taken = ctx.sentinel_hub.take_sentinel(harnesses, counted_free=ctx.free_agents() > 0)
        if taken is None:
            return False
        driver = SentinelDriver(taken, ports, counts=counts(ctx.config.sentinels, taken), taken_at=asked_at)
        if seats.drivers.start(driver):
            _log.info("sentinel taken", conversation_id=taken.conversation_id, sentinel=taken.sentinel_name)
            return True
        # The runner began to stop meanwhile: the seat goes back at once.
        ctx.sentinel_hub.end_conversation(
            taken.conversation_id, taken.lease_version, ConversationEnd.RUNNER_STOPPED, None, timeout=_END_SECONDS
        )
        return False


def counts(entries: Sequence[SentinelDeclaration], taken: TakenConversation) -> bool:
    """Whether the entry the hub offered ``taken`` through counts: a project's own entry wins over the one for all
    projects, as the hub chooses."""
    if taken.project_id is None:
        return any(each.counts for each in entries if each.serves is SentinelServes.TENANT)
    names = (taken.project_id, taken.project_slug)
    own = [each for each in entries if each.serves is SentinelServes.PROJECT and each.project in names]
    return any(each.counts for each in own or [e for e in entries if e.serves is SentinelServes.ALL_PROJECTS])
