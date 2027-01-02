"""Pin the installed native client before a conversation can receive a wake."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from packaging.version import InvalidVersion, Version

from winter_fleet import __version__
from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.process.child_env import ChildEnv
from winter_fleet.runner.process.child_processes import ChildLaunchError, IChildProcesses

_log = get_logger("winter_fleet.runner.sentinels")
_PROBE_SECONDS = 5


class HubClientUnusable(RuntimeError):
    """This host has no hub client a sentinel may run; its text says why."""


def hub_client(data_dir: Path, children: IChildProcesses, service_env: Mapping[str, str]) -> Path:
    """Resolve once with the service's PATH and HOME. Only the returned executable may receive a wake token. Raises
    :class:`HubClientUnusable` when there is none to trust."""
    env = ChildEnv(tuple((name, service_env.get(name, "")) for name in ("PATH", "HOME")))
    try:
        selected = children.run(["winter", "--offline", "which", "hub"], cwd=data_dir, env=env, timeout=_PROBE_SECONDS)
    except ChildLaunchError:
        raise HubClientUnusable("the winter launcher is not on the runner service's PATH") from None
    path = Path(selected.stdout.rstrip("\n"))
    if selected.exit_code != 0 or not path.is_absolute():
        raise HubClientUnusable("the native hub client is not installed")
    try:
        client = path.resolve(strict=True)
        probe = children.run([str(client), "--version"], cwd=data_dir, env=env, timeout=_PROBE_SECONDS)
    except (OSError, ValueError):
        raise HubClientUnusable("the installed native hub client cannot be run") from None
    name, _, release = probe.stdout.strip().partition(" ")
    if probe.exit_code != 0 or name != "winter-hub":
        raise HubClientUnusable("the installed native hub client does not answer with its version")
    try:
        version = Version(release)
    except InvalidVersion:
        raise HubClientUnusable("the installed native hub client answers a version that does not parse") from None
    if version < Version(__version__):
        raise HubClientUnusable(f"the native hub client, {version}, is older than the runner, {__version__}")
    return client


class HubClientCheck:
    """One runner's check of its host's hub client, and why the last one found none to use."""

    def __init__(self, data_dir: Path, children: IChildProcesses, service_env: Mapping[str, str]) -> None:
        self._data_dir = data_dir
        self._children = children
        self._service_env = service_env
        #: Why this runner takes no sentinel for want of a client; ``None`` while it has one or needs none.
        self.refusal: str | None = None

    def find(self) -> Path | None:
        """The client to run now. Why there is none is logged when it changes, not at every tick."""
        try:
            client = hub_client(self._data_dir, self._children, self._service_env)
        except HubClientUnusable as exc:
            if str(exc) != self.refusal:
                _log.warning("the runner takes no sentinels", reason=str(exc))
            self.refusal = str(exc)
            return None
        self.refusal = None
        return client

    def not_needed(self) -> None:
        """The runner serves no sentinel now, so nothing waits on a client."""
        self.refusal = None
