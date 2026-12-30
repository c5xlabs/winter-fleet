"""Short-lived device grants. All transitions share the identity writer's lock."""

import hashlib
import secrets
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.device_request import DeviceRequest
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.key_management import KeyListing, KeyManagement, KeyMissing, KeyRefused
from winter_fleet.hub.auth.keys import (
    ActsAs,
    AsIdentity,
    AsPerson,
    BeyondPerson,
    KeyToken,
    LifetimeTooLong,
    MayNotActAs,
    NameTaken,
    SignInNeeded,
)
from winter_fleet.hub.auth.reach import TENANT, Project
from winter_fleet.hub.auth.service import AuthService, DeviceApproverMissing
from winter_fleet.hub.auth.throttle import IpThrottle
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.tenancy import TenantClosed, TenantId, UnknownTenant

LIFETIME = 600
INTERVAL = 5


class Limited(Exception):
    """The address or person has exhausted the admission limit."""


class NoSuchCode(Exception):
    """No live request matches."""


class AlreadyDecided(Exception):
    """The requested transition is no longer available."""


@domain_model
@dataclass(frozen=True)
class PollError:
    error: str
    description: str | None = None


@domain_model
@dataclass(frozen=True)
class Issued:
    token: str = field(repr=False)
    listing: KeyListing | None = None
    tenant: TenantId | None = None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _refusal(exc: KeyRefused) -> str:
    match exc.reason:
        case BeyondPerson():
            return "permission-required"
        case LifetimeTooLong():
            return "key-lifetime"
        case MayNotActAs():
            return "may-not-act-as"
        case NameTaken():
            return "key-name-taken"
        case SignInNeeded():
            return "people-only"


class Devices:
    def __init__(
        self, transactions: IIdentityTransactions, clock: IClock, keys: KeyManagement, auth: AuthService
    ) -> None:
        self._auth = auth
        self._transactions = transactions
        self._clock = clock
        self._keys = keys
        self._requests = IpThrottle(clock=clock)
        self._failures: deque[tuple[datetime, str, str]] = deque()

    def request(self, machine: str, address: str) -> tuple[str, str]:
        with self._transactions.begin() as writes:
            if not self._requests.allow(address):
                raise Limited
            now = self._clock.now()
            device = secrets.token_urlsafe(32)
            while True:
                user = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
                if writes.devices.by_user(_digest(user)) is None:
                    break
            writes.devices.add(
                DeviceRequest(
                    request_id=Id.mint_at(IdPrefix.DEVICE_REQUEST, now).value,
                    device_code_hash=_digest(device),
                    user_code_hash=_digest(user),
                    machine_name=machine,
                    address=address,
                    asked_at=now,
                    expires_at=now + timedelta(seconds=LIFETIME),
                    polled_at=None,
                    interval_seconds=INTERVAL,
                    state="pending",
                    user_id=None,
                    grant=None,
                )
            )
            return device, f"{user[:4]}-{user[4:]}"

    def lookup(self, code: str, person: str, address: str) -> DeviceRequest:
        with self._transactions.begin() as writes:
            now = self._clock.now()
            while self._failures and self._failures[0][0] <= now - timedelta(seconds=LIFETIME):
                self._failures.popleft()
            if (
                sum(uid == person for _, uid, _ in self._failures) >= 10
                or sum(ip == address for _, _, ip in self._failures) >= 30
            ):
                raise Limited
            row = writes.devices.by_user(_digest(code.replace("-", "").upper()))
            if row is None or row.state != "pending" or row.expires_at <= now:
                self._failures.append((now, person, address))
                raise NoSuchCode
            return row

    def decide(self, request_id: str, person: str, grant: dict[str, Any] | None) -> None:
        with self._transactions.begin() as writes:
            row = writes.devices.by_id(request_id)
            if row is None or row.expires_at <= self._clock.now():
                raise NoSuchCode
            if grant is None and row.state == "approved" and row.user_id == person:
                writes.devices.save(replace(row, state="denied"))
                return
            if row.state != "pending":
                raise AlreadyDecided
            if grant is not None and grant["kind"] == "key":
                self._key(writes, person, grant, issue=False)
            writes.devices.save(
                replace(row, state="denied" if grant is None else "approved", user_id=person, grant=grant)
            )

    def _key(
        self, writes: IdentityWrites, person: str, grant: dict[str, Any], *, issue: bool
    ) -> tuple[KeyListing, KeyToken] | None:
        key = grant["key"]
        requested = key["acts_as"]
        choice: ActsAs
        if requested["kind"] == "person":
            project = requested["area"].get("project_id")
            choice = AsPerson(requested["role_id"], TENANT if project is None else Project(ProjectId(project)))
        else:
            choice = AsIdentity(requested["identity_id"])
        return self._keys.device(
            writes,
            TenantId(grant["tenant_id"]),
            person,
            key["name"],
            choice,
            key.get("expires_in_days"),
            key.get("replaces"),
            issue=issue,
        )

    def poll(self, code: str) -> PollError | Issued:
        with self._transactions.begin() as writes:
            row = writes.devices.by_device(_digest(code))
            now = self._clock.now()
            if row is None or row.state == "used":
                return PollError("invalid_grant")
            if row.expires_at <= now:
                return PollError("expired_token")
            if row.state == "denied":
                return PollError("access_denied")
            if row.polled_at is not None and now < row.polled_at + timedelta(seconds=row.interval_seconds):
                writes.devices.save(replace(row, polled_at=now, interval_seconds=row.interval_seconds + INTERVAL))
                return PollError("slow_down")
            if row.state == "pending":
                writes.devices.save(replace(row, polled_at=now))
                return PollError("authorization_pending")
            assert row.user_id is not None and row.grant is not None
            try:
                if row.grant["kind"] == "session":
                    result = Issued(self._auth.mint_device_session(writes, row.user_id, now))
                else:
                    issued = self._key(writes, row.user_id, row.grant, issue=True)
                    assert issued is not None
                    listing, token = issued
                    result = Issued(token.plaintext, listing, TenantId(row.grant["tenant_id"]))
            except (KeyMissing, KeyRefused, UnknownTenant, TenantClosed, DeviceApproverMissing) as exc:
                writes.devices.save(replace(row, state="denied"))
                return PollError("access_denied", _refusal(exc) if isinstance(exc, KeyRefused) else "grant-unavailable")
            writes.devices.save(replace(row, state="used", polled_at=now))
            return result
