"""The pre-admission reads that name a machine credential's tenant."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.keys import AccessKey
from winter_fleet.hub.auth.reach import Sentinel
from winter_fleet.hub.domain.accountability.start_check import StepGrant
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.tenancy import TenantId


class RunnerCredentialTarget(Protocol):
    """A credential's runner and its tenant."""

    @property
    def tenant(self) -> TenantId: ...

    @property
    def runner_id(self) -> str: ...


class HostCredentialTarget(Protocol):
    """A credential's host and its tenant."""

    @property
    def tenant(self) -> TenantId: ...

    @property
    def host_id(self) -> str: ...


class KeyTarget(Protocol):
    @property
    def tenant(self) -> TenantId: ...

    @property
    def key(self) -> AccessKey: ...

    @property
    def last_used_at(self) -> datetime | None: ...


@domain_model
@dataclass(frozen=True)
class ResolvedStep:
    tenant: TenantId
    chunk_id: str
    node_name: str
    epoch: int
    grant: StepGrant


@domain_model
@dataclass(frozen=True)
class ResolvedSentinel:
    tenant: TenantId
    via: Sentinel
    grant: StepGrant


class MachineCredentialReads(Protocol):
    """Resolve a machine credential or hub-minted identity before a tenant is known."""

    def access_key_for_token_hash(self, token_hash: str) -> KeyTarget | None: ...

    def step_for_token_hash(self, token_hash: str, now: datetime) -> ResolvedStep | None: ...

    def sentinel_for_token_hash(self, token_hash: str, now: datetime) -> ResolvedSentinel | None: ...

    def runner_for_token_hash(self, token_hash: str) -> RunnerCredentialTarget | None: ...

    def revoked_token_runner(self, token_hash: str) -> RunnerCredentialTarget | None: ...

    def runner_by_id(self, runner_id: str) -> RunnerCredentialTarget | None: ...

    def host_for_token_hash(self, token_hash: str) -> HostCredentialTarget | None: ...

    def revoked_token_host(self, token_hash: str) -> HostCredentialTarget | None: ...

    def host_by_id(self, host_id: str) -> HostCredentialTarget | None: ...


SnapshotCredentials = Callable[[HubStoreConnections], MachineCredentialReads]
