"""Access key requests, public metadata and the single issuance response."""

from typing import Annotated, Final, Literal

from pydantic import Field, StringConstraints

from winter_fleet.foundation.key_state import KeyState
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.access import AreaInput, GrantAreaRef
from winter_fleet.wire.act import PersonRef
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.me import RoleRef
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.vocabulary import OPEN


class PersonKeyInput(WireModel):
    kind: Literal["person"]
    role_id: str
    area: AreaInput


class IdentityKeyInput(WireModel):
    kind: Literal["identity"]
    identity_id: str


class NewKey(WireModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    acts_as: Annotated[PersonKeyInput | IdentityKeyInput, Field(discriminator="kind")]
    expires_in_days: int | None = Field(default=None, ge=1, strict=True)
    replaces: str | None = None


class KeyRoleChoice(WireModel):
    role: RoleRef
    areas: list[GrantAreaRef]


class PersonKeyView(WireModel):
    kind: Literal["person"]
    role: RoleRef
    area: GrantAreaRef


class IdentityKeyView(WireModel):
    kind: Literal["identity"]
    identity_id: str
    name: str
    role: RoleRef | None
    area: GrantAreaRef | None


class KeyChoices(WireModel):
    roles: list[KeyRoleChoice]
    identities: list[IdentityKeyView]
    longest_days: int
    default_days: int


class KeyView(WireModel):
    key_id: str
    name: str
    hint: str
    person: PersonRef
    acts_as: PersonKeyView | IdentityKeyView
    created_at: str
    expires_at: str
    last_used_at: str | None
    state: Annotated[KeyState | Unrecognized, OPEN]


class IssuedKey(WireModel):
    key: KeyView
    value: str = Field(repr=False)


class PresentedKey(WireModel):
    key: KeyView
    tenant: str


KEY_LIFETIME: Final = "urn:blizzard:problem:key-lifetime"
KEY_NAME_TAKEN: Final = "urn:blizzard:problem:key-name-taken"
PEOPLE_ONLY: Final = "urn:blizzard:problem:people-only"
MAY_NOT_ACT_AS: Final = "urn:blizzard:problem:may-not-act-as"
SIGN_IN_DISABLED: Final = "urn:blizzard:problem:sign-in-disabled"
KEY_EXPIRED: Final = "urn:blizzard:problem:key-expired"
KEY_REVOKED: Final = "urn:blizzard:problem:key-revoked"


class KeyLifetimeProblem(ProblemDetails[Literal["urn:blizzard:problem:key-lifetime"]]):
    longest_days: int


class KeyNameTakenProblem(ProblemDetails[Literal["urn:blizzard:problem:key-name-taken"]]):
    pass


class PeopleOnlyProblem(ProblemDetails[Literal["urn:blizzard:problem:people-only"]]):
    pass


class MayNotActAsProblem(ProblemDetails[Literal["urn:blizzard:problem:may-not-act-as"]]):
    verb: str
    area: str


class SignInDisabledProblem(ProblemDetails[Literal["urn:blizzard:problem:sign-in-disabled"]]):
    pass


class KeyExpiredProblem(ProblemDetails[Literal["urn:blizzard:problem:key-expired"]]):
    name: str
    at: str


class KeyRevokedProblem(ProblemDetails[Literal["urn:blizzard:problem:key-revoked"]]):
    name: str
    at: str


KEY_PROBLEM_TYPES: frozenset[str] = frozenset(
    {
        KEY_EXPIRED,
        KEY_REVOKED,
        KEY_LIFETIME,
        KEY_NAME_TAKEN,
        PEOPLE_ONLY,
        MAY_NOT_ACT_AS,
        SIGN_IN_DISABLED,
    }
)
