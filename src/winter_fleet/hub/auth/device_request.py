"""Machine requests and their decisions, serialized by the identity transaction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.tenancy import TenantId


@domain_model
@dataclass(frozen=True)
class DeviceRequest:
    """One device grant attempt. Neither code is retained in plaintext."""

    request_id: str
    device_code_hash: str
    user_code_hash: str
    machine_name: str
    address: str
    asked_at: datetime
    expires_at: datetime
    polled_at: datetime | None
    interval_seconds: int
    state: Literal["pending", "approved", "denied", "used"]
    user_id: str | None
    grant: dict[str, Any] | None


class IDeviceRequestRepository(Protocol):
    """Access to device requests inside one identity unit."""

    def add(self, row: DeviceRequest) -> None: ...
    def by_id(self, request_id: str) -> DeviceRequest | None: ...
    def by_device(self, device_code_hash: str) -> DeviceRequest | None: ...
    def by_user(self, user_code_hash: str) -> DeviceRequest | None:
        """Only a pending request owns its user code."""
        ...

    def save(self, row: DeviceRequest) -> None: ...
    def deny_membership(self, tenant: TenantId, user_id: str) -> None: ...
