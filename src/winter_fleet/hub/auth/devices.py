"""Short-lived device grants. All transitions share the identity writer's lock."""

import hashlib
import secrets
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.ids import Id, IdPrefix
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.device_request import (
    INTERVAL,
    DeviceGrant,
    DeviceRequest,
    KeyGrant,
    NoSuchCode,
    PollError,
    SessionGrant,
    poll_request,
)
from winter_fleet.hub.auth.identity_transaction import IdentityWrites, IIdentityTransactions
from winter_fleet.hub.auth.key_management import KeyListing, KeyManagement, KeyMissing, KeyRefused
from winter_fleet.hub.auth.keys import (
    BeyondPerson,
    KeyToken,
    LifetimeTooLong,
    MayNotActAs,
    NameTaken,
    SignInNeeded,
)
from winter_fleet.hub.auth.service import AuthService, DeviceApproverMissing
from winter_fleet.hub.auth.throttle import IpThrottle
from winter_fleet.hub.tenancy import TenantClosed, TenantId, UnknownTenant

LIFETIME = 600


class Limited(Exception):
    """The address or person has exhausted the admission limit."""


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

    def decide(self, request_id: str, person: str, grant: DeviceGrant | None) -> None:
        with self._transactions.begin() as writes:
            row = writes.devices.by_id(request_id)
            if row is None:
                raise NoSuchCode
            decided = row.decide(person, grant, self._clock.now())
            if isinstance(grant, KeyGrant):
                self._key(writes, person, grant, issue=False)
            writes.devices.save(decided)

    def _key(
        self, writes: IdentityWrites, person: str, grant: KeyGrant, *, issue: bool
    ) -> tuple[KeyListing, KeyToken] | None:
        return self._keys.device(
            writes,
            grant.tenant,
            person,
            grant.name,
            grant.choice,
            grant.days,
            grant.replaces,
            issue=issue,
        )

    def poll(self, code: str) -> PollError | Issued:
        with self._transactions.begin() as writes:
            request = writes.devices.by_device(_digest(code))
            now = self._clock.now()
            row = poll_request(request, now)
            if isinstance(row, PollError):
                if row.update is not None:
                    writes.devices.save(row.update)
                return row
            assert row.user_id is not None and row.grant is not None
            try:
                if isinstance(row.grant, SessionGrant):
                    result = Issued(self._auth.mint_device_session(writes, row.user_id, now))
                else:
                    issued = self._key(writes, row.user_id, row.grant, issue=True)
                    assert issued is not None
                    listing, token = issued
                    result = Issued(token.plaintext, listing, row.grant.tenant)
            except (KeyMissing, KeyRefused, UnknownTenant, TenantClosed, DeviceApproverMissing) as exc:
                writes.devices.save(replace(row, state="denied"))
                return PollError("access_denied", _refusal(exc) if isinstance(exc, KeyRefused) else "grant-unavailable")
            writes.devices.save(replace(row, state="used", polled_at=now))
            return result
