"""Device authorization and browser decisions."""

from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field

from winter_fleet.wire.base import WireModel
from winter_fleet.wire.keys import KeyView, NewKey
from winter_fleet.wire.problem import ProblemDetails


class DeviceCode(WireModel):
    device_code: str = Field(repr=False)
    user_code: str = Field(repr=False)
    verification_uri: str
    expires_in: int
    interval: int


class DeviceError(WireModel):
    error: str
    error_description: str | None = Field(default=None, exclude_if=lambda value: value is None)


class SessionToken(WireModel):
    access_token: str = Field(repr=False)
    token_type: Literal["Bearer"]
    kind: Literal["session"]


class DeviceKeyToken(WireModel):
    access_token: str = Field(repr=False)
    token_type: Literal["Bearer"]
    kind: Literal["key"]
    key: KeyView
    tenant_id: str


class DeviceLookup(BaseModel):
    user_code: str = Field(repr=False)


class PendingDevice(WireModel):
    request_id: str
    machine_name: str
    address: str
    asked_at: str
    expires_at: str


class SessionGrant(BaseModel):
    kind: Literal["session"]


class DeviceKeyGrant(BaseModel):
    kind: Literal["key"]
    tenant_id: str
    key: NewKey


class DeviceApproval(BaseModel):
    grant: Annotated[SessionGrant | DeviceKeyGrant, Field(discriminator="kind")]


NO_SUCH_CODE: Final = "urn:blizzard:problem:no-such-code"
ALREADY_DECIDED: Final = "urn:blizzard:problem:already-decided"
DEVICE_ORIGIN: Final = "urn:blizzard:problem:device-origin"
CODE_ENTRY_LIMIT: Final = "urn:blizzard:problem:code-entry-limit"
DEVICE_PROBLEM_TYPES: frozenset[str] = frozenset({NO_SUCH_CODE, ALREADY_DECIDED, DEVICE_ORIGIN, CODE_ENTRY_LIMIT})


class NoSuchCodeProblem(ProblemDetails[Literal["urn:blizzard:problem:no-such-code"]]):
    pass


class AlreadyDecidedProblem(ProblemDetails[Literal["urn:blizzard:problem:already-decided"]]):
    pass


class DeviceOriginProblem(ProblemDetails[Literal["urn:blizzard:problem:device-origin"]]):
    pass


class CodeEntryLimitProblem(ProblemDetails[Literal["urn:blizzard:problem:code-entry-limit"]]):
    pass
