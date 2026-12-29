"""Access keys and the limits a person places on them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from winter_fleet.foundation.key_token import KEY_PATTERN, KeyToken
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.grants import may_act_as
from winter_fleet.hub.auth.reach import (
    EMPTY_REACH,
    AutomationIdentity,
    Grant,
    Principal,
    Project,
    Reach,
    Role,
    Session,
    Tenant,
)
from winter_fleet.hub.auth.reach import reach_of as grant_reach

__all__ = [
    "KEY_PATTERN",
    "AccessKey",
    "ActsAs",
    "AsIdentity",
    "AsPerson",
    "BeyondPerson",
    "EndCause",
    "Ended",
    "KeyRefusal",
    "KeyToken",
    "LifetimeTooLong",
    "MayNotActAs",
    "NameTaken",
    "NewKey",
    "SignInNeeded",
    "creation_refusal",
    "default_days",
    "grant_refusal",
    "reach_of",
]


@domain_model
@dataclass(frozen=True)
class AsPerson:
    role_id: str
    area: Tenant | Project


@domain_model
@dataclass(frozen=True)
class AsIdentity:
    identity_id: str


type ActsAs = AsPerson | AsIdentity
type EndCause = Literal["revoked", "member-removed"]


@domain_model
@dataclass(frozen=True)
class Ended:
    cause: EndCause
    by: str
    at: datetime


@domain_model
@dataclass(frozen=True)
class AccessKey:
    key_id: str
    user_id: str
    name: str
    hint: str
    acts_as: ActsAs
    created_at: datetime
    expires_at: datetime
    ended: Ended | None


def reach_of(key: AccessKey, person: Reach, identity: Reach | None, role: Role | None) -> Reach:
    """Bound the current role or identity by the owner's current grants."""
    if isinstance(key.acts_as, AsIdentity):
        return person.meet(identity) if identity is not None else EMPTY_REACH
    if role is None or role.role_id != key.acts_as.role_id:
        return EMPTY_REACH
    return person.meet(grant_reach([Grant(key.user_id, key.acts_as.area, role)]))


@domain_model
@dataclass(frozen=True)
class NewKey:
    """A resolved request and the person's live keys in this tenant."""

    name: str
    lifetime_days: int
    grant: Grant | AutomationIdentity
    replaces: str | None = None
    live_keys: tuple[AccessKey, ...] = ()


@domain_model
@dataclass(frozen=True)
class SignInNeeded:
    """Only a signed-in person can create a key."""


@domain_model
@dataclass(frozen=True)
class LifetimeTooLong:
    longest_days: int


@domain_model
@dataclass(frozen=True)
class MayNotActAs:
    """The identity holds a verb the person lacks."""


@domain_model
@dataclass(frozen=True)
class BeyondPerson:
    """The role grants more in this area than the person holds."""


@domain_model
@dataclass(frozen=True)
class NameTaken:
    """Another live key has this name."""


type KeyRefusal = SignInNeeded | LifetimeTooLong | MayNotActAs | BeyondPerson | NameTaken


def default_days(limit_days: int) -> int:
    return min(90, limit_days)


def grant_refusal(by: Principal, grant: Grant | AutomationIdentity) -> MayNotActAs | BeyondPerson | None:
    if isinstance(grant, AutomationIdentity):
        return None if may_act_as(by, grant) else MayNotActAs()
    return None if by.reach.includes(grant_reach([grant])) else BeyondPerson()


def creation_refusal(by: Principal, want: NewKey, limit_days: int) -> KeyRefusal | None:
    """Judge a resolved request before issuing any secret."""
    if type(by.via) is not Session:
        return SignInNeeded()
    longest = min(365, limit_days)
    if want.lifetime_days > longest:
        return LifetimeTooLong(longest)
    if refusal := grant_refusal(by, want.grant):
        return refusal
    if any(key.name == want.name and key.key_id != want.replaces for key in want.live_keys):
        return NameTaken()
    return None
