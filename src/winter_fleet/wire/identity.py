"""Automation identity changes and the uses that prevent removal."""

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from winter_fleet.wire.access import AreaInput, UseRef
from winter_fleet.wire.problem import ProblemDetails

_NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class IdentityCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: _NonBlank
    role_id: _NonBlank
    area: AreaInput


class IdentityEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: _NonBlank | None = None
    role_id: _NonBlank | None = None
    area: AreaInput | None = None

    @model_validator(mode="after")
    def omitted_or_supplied(self) -> Self:
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("omit unchanged fields rather than sending null")
        return self


class IdentityInUseProblem(ProblemDetails[Literal["urn:blizzard:problem:identity-in-use"]]):
    users: list[UseRef]


IDENTITY_IN_USE: Final = "urn:blizzard:problem:identity-in-use"
IDENTITY_PROBLEM_TYPES: frozenset[str] = frozenset({IDENTITY_IN_USE})
