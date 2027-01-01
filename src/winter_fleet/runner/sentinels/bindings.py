"""Which harness runs a sentinel's session, and at what settings: chosen as a graph node's fresh session is, among the
harnesses that can be held to a sentinel's tools."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.runner.harness.capability_snapshot import HarnessVersionCache, default_harness_id
from winter_fleet.runner.harness.health_cache import IReadHarnessHealth
from winter_fleet.runner.harness.registry import HarnessRegistry, UnavailableHarnessError, UnknownHarnessError
from winter_fleet.runner.harness.sentinel import SentinelLaunch
from winter_fleet.runner.hub.sentinel_lease import SentinelSession
from winter_fleet.runner.lifecycle.session import HarnessSelector
from winter_fleet.runner.process.child_env import AllowlistedEnv, ChildEnv, IEnvFileText

__all__ = ["ISentinelDeclarations", "SentinelBindings", "SentinelRun", "StartRefused"]


class StartRefused(RuntimeError):
    """This runner cannot launch the session; its text is the failed start's detail."""


class SignsIn(Protocol):
    @property
    def sign_in_env(self) -> tuple[str, ...]: ...


class ISentinelDeclarations(Protocol):
    """The declaration chosen for each harness, and the launch it holds a sentinel with."""

    def of(self, harness_id: str) -> SignsIn: ...

    def sentinel_launch(self, harness_id: str, version: str) -> SentinelLaunch | None: ...


@domain_model
@dataclass(frozen=True)
class SentinelRun:
    """The settled choice: the harness, its restricted launch, and the settings in its own names."""

    harness_id: str
    launch: SentinelLaunch
    binary: str
    version: str
    model: str | None
    effort: str | None
    compaction_window: str | None


@dataclass(frozen=True)
class SentinelBindings:
    """One harness set's answers, held for a conversation's whole life, so a set replaced meanwhile changes nothing."""

    declarations: ISentinelDeclarations
    harnesses: HarnessRegistry
    versions: HarnessVersionCache
    health: IReadHarnessHealth | None
    worker_env: AllowlistedEnv
    #: The names beside the harness's own sign-in ones that the runner's ``sentinel_env`` lets through.
    sentinel_env: Sequence[str]
    env_files: IEnvFileText

    def choose(self, session: SentinelSession) -> SentinelRun:
        """The run ``session`` asks for; raises :class:`StartRefused` when no harness here can serve it."""
        harness_id = self._owner(session)
        try:
            lifecycle = self.harnesses.lifecycle(harness_id)
            resolution = self.harnesses.model_resolution(harness_id)
        except (UnknownHarnessError, UnavailableHarnessError) as exc:
            raise StartRefused(str(exc)) from exc
        version = self.versions.get(harness_id, lifecycle.observe_version)
        if version is None:
            raise StartRefused(f"{harness_id}: its version cannot be read")
        launch = self.declarations.sentinel_launch(harness_id, version)
        if launch is None:
            raise StartRefused(f"{harness_id} {version}: this harness cannot be held to a sentinel's tools")
        return SentinelRun(
            harness_id=harness_id,
            launch=launch,
            binary=lifecycle.launch_settings().binary,
            version=version,
            model=resolution.resolve_model(session.session_model),
            effort=resolution.resolve_effort(session.session_effort),
            compaction_window=resolution.resolve_compaction_window(session.session_compaction_window),
        )

    def environment(self, harness_id: str) -> ChildEnv:
        return self.worker_env.sentinel(
            self.env_files,
            sign_in_env=self.declarations.of(harness_id).sign_in_env,
            sentinel_env=self.sentinel_env,
        )

    def _owner(self, session: SentinelSession) -> str:
        if not session.session_harnesses:
            default = default_harness_id(self.harnesses)
            if default is None:
                raise StartRefused("the runner has no harness")
            return default
        selection = HarnessSelector(self.harnesses, self.health).select(session)
        if selection.harness_id is None:
            skipped = ", ".join(f"{each.harness_id} {each.reason}" for each in selection.skipped)
            raise StartRefused(f"no harness of the session can run here: {skipped}")
        return selection.harness_id
