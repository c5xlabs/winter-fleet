"""Values resolved for a single harness invocation."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from winter_fleet.foundation.fleet_session import HUB_TOKEN
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.setting_names import HUB_TENANT, HUB_URL
from winter_fleet.runner.harness.autonomy import Autonomy
from winter_fleet.runner.harness.harness_telemetry_plan import HarnessTelemetryPlan
from winter_fleet.runner.process.child_env import AllowlistedEnv, ChildEnv, IEnvFileText, worker_profile

# The environment keys that locate any harness's session/config home; a binding names its own beside them.
_SHARED_HOME_KEYS = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME")


@domain_model
@dataclass(frozen=True)
class StepAccess:
    token: str = field(repr=False)
    hub_url: str
    tenant_id: str


@domain_model
@dataclass(frozen=True)
class SessionEnvironment:
    """A resolved allowlisted tool profile, worker shell, and worker-only layer, frozen at launch."""

    pairs: tuple[tuple[str, str], ...]
    shell: str
    #: The worker-only layer, read once at capture, which :meth:`worker` applies and :meth:`tool` does not.
    overlay: tuple[tuple[str, str], ...] = ()
    #: Whether :meth:`worker` marks what it builds as a fleet session's.
    fleet_session: bool = False
    access: StepAccess | None = None

    @classmethod
    def capture(cls, env: AllowlistedEnv, env_file_text: IEnvFileText) -> "SessionEnvironment":
        """The environment ``env`` resolves to now; reads ``[worker] env_file``, so a launch fails on its error."""
        return cls(tuple(env.variables.items()), env.shell, tuple(env.worker_overlay(env_file_text).items()))

    @property
    def variables(self) -> dict[str, str]:
        return dict(self.pairs)

    def tool(self) -> ChildEnv:
        return ChildEnv(self.pairs)

    def worker(self, identity: Mapping[str, str]) -> ChildEnv:
        env = worker_profile(self.tool(), dict(self.overlay), self.shell, identity)
        # Last, so neither the identity nor the overlay can put a hub credential or address back.
        if not self.fleet_session:
            return env
        clean = env.for_fleet_session()
        if self.access is None:
            return clean
        return clean.adding(
            {HUB_TOKEN: self.access.token, HUB_URL.name: self.access.hub_url, HUB_TENANT.name: self.access.tenant_id}
        )


@domain_model
@dataclass(frozen=True)
class SessionSettings:
    """Immutable values supplied to a single worker, judge, or resume launch."""

    model: str | None = None
    effort: str | None = None
    compaction_window: str | None = None
    binary: str = ""
    default_model: str = ""
    autonomy: Autonomy = Autonomy.Dangerous
    environment: SessionEnvironment = field(kw_only=True)
    settings_path: str | None = None
    settings_argv: tuple[str, ...] = ()
    permission_override: str | None = None
    config_dir: str | None = None
    runner_id: str = ""
    driver_command: tuple[str, ...] = ()
    agent: str | None = None
    telemetry: HarnessTelemetryPlan = field(default_factory=HarnessTelemetryPlan)
    transcript_root: str = ""
    harness_id: str = ""
    bundle_path: str | None = None
    model_aliases: tuple[tuple[str, str], ...] = ()
    effort_aliases: tuple[tuple[str, str], ...] = ()
    supported_models: tuple[str, ...] = ()
    prompt_prefix: str = ""
    #: The binding's own environment keys that, beside the shared ones, locate its session/config home.
    home_environment_keys: tuple[str, ...] = ()

    def for_step(self, *, marked: bool, access: StepAccess | None = None) -> "SessionSettings":
        """These settings for a session a step launches, ``marked`` as a fleet session's or not."""
        return replace(self, environment=replace(self.environment, fleet_session=marked, access=access))

    def resumed(self, origin: "SessionSettings | None", recorded_root: str | None) -> "SessionSettings":
        """The settings to resume a session with: this launch's values, the session's original locating
        values (its home keys and transcript root) where ``origin`` is known, and the transcript root the
        session's own spawn recorded, when there is one, over either."""
        settings = self
        if origin is not None:
            env = self.environment.variables
            original = origin.environment.variables
            for key in (*_SHARED_HOME_KEYS, *self.home_environment_keys):
                if key in original:
                    env[key] = original[key]
                else:
                    env.pop(key, None)
            settings = replace(
                self,
                environment=replace(self.environment, pairs=tuple(env.items())),
                transcript_root=origin.transcript_root,
            )
        if recorded_root:
            settings = replace(settings, transcript_root=recorded_root)
        return settings
