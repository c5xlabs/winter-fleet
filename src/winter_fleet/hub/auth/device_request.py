"""Machine requests and their decisions, serialized by the identity transaction."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol

from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.keys import ActsAs
from winter_fleet.hub.tenancy import TenantId

INTERVAL = 5


@domain_model
@dataclass(frozen=True)
class SessionGrant:
    """Sign in as the approver."""


@domain_model
@dataclass(frozen=True)
class KeyGrant:
    tenant: TenantId
    name: str
    choice: ActsAs
    days: int | None
    replaces: str | None


type DeviceGrant = SessionGrant | KeyGrant


class NoSuchCode(Exception):
    """No live request matches."""


class AlreadyDecided(Exception):
    """The requested transition is no longer available."""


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
    grant: DeviceGrant | None

    def decide(self, person: str, grant: DeviceGrant | None, now: datetime) -> DeviceRequest:
        if self.expires_at <= now:
            raise NoSuchCode
        if grant is None and self.state == "approved" and self.user_id == person:
            return replace(self, state="denied")
        if self.state != "pending":
            raise AlreadyDecided
        return replace(self, state="denied" if grant is None else "approved", user_id=person, grant=grant)


@domain_model
@dataclass(frozen=True)
class PollError:
    error: str
    description: str | None = None
    update: DeviceRequest | None = None


def poll_request(row: DeviceRequest | None, now: datetime) -> PollError | DeviceRequest:
    """Return a refusal and any polling update, or the approval eligible for redemption."""
    if row is None or row.state == "used":
        return PollError("invalid_grant")
    if row.expires_at <= now:
        return PollError("expired_token")
    if row.state == "denied":
        return PollError("access_denied")
    if row.polled_at is not None and now < row.polled_at + timedelta(seconds=row.interval_seconds):
        return PollError(
            "slow_down", update=replace(row, polled_at=now, interval_seconds=row.interval_seconds + INTERVAL)
        )
    if row.state == "pending":
        return PollError("authorization_pending", update=replace(row, polled_at=now))
    return row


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
