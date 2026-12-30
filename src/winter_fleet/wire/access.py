"""Roles, grant areas and automation identities."""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.foundation.verb_area import VerbArea
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.me import RoleRef
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.vocabulary import OPEN


class ReservedGrantFields(BaseModel):
    """Fields whose presence must be checked before validating a legacy grant."""

    role_id: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Reserved. Omit this field: a role ID is refused even with project-access enabled.",
    )
    project_id: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Reserved. Omit this field: a project grant is refused even with project-access enabled.",
    )


class AreaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: VerbArea
    project_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_project(self) -> Self:
        if (self.kind == "project") != (self.project_id is not None):
            raise ValueError("only a project area requires a project_id")
        return self


class GrantAreaRef(WireModel):
    kind: Annotated[VerbArea | Unrecognized, OPEN]
    project_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    slug: str | None = Field(default=None, exclude_if=lambda value: value is None)
    name: str | None = Field(default=None, exclude_if=lambda value: value is None)


class GrantView(WireModel):
    area: GrantAreaRef
    role: RoleRef
    assignable_role_ids: list[str]
    revocable: bool


class UseRef(WireModel):
    kind: str
    id: str
    name: str


class IdentityProjectView(WireModel):
    project_id: str


class IdentityView(WireModel):
    identity_id: str
    name: str
    grant: GrantView
    used_by: list[UseRef]
    usable: bool


class RoleHolder(WireModel):
    id: str
    name: str
    area: GrantAreaRef


class RoleHolders(WireModel):
    members: list[RoleHolder] = []
    invitations: list[RoleHolder] = []
    identities: list[RoleHolder] = []
    keys: list[RoleHolder] = []


class RoleView(RoleRef):
    builtin: str | None
    verbs: list[Annotated[Permission | Unrecognized, OPEN]]
    revision: int
    editable: list[Annotated[Permission | Unrecognized, OPEN]]
    holders: RoleHolders | None


_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RoleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: _Name
    verbs: list[Permission]


class RoleEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: _Name | None = None
    add: list[Permission] = []
    remove: list[Permission] = []


class GrantRefusedProblem(ProblemDetails[Literal["urn:blizzard:problem:grant-refused"]]):
    """The requested role or grant change is not allowed."""

    missing_actor: bool = Field(
        default=False,
        description="True only when key issuance failed because the requested role or automation identity was missing.",
    )


GRANT_REFUSED: Final = "urn:blizzard:problem:grant-refused"


class RoleMoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_role_id: str = Field(min_length=1)


class HolderCounts(WireModel):
    members: int
    identities: int
    invitations: int
    keys: int = 0


class RoleMoveResponse(WireModel):
    moved: HolderCounts


class BlockingHolder(WireModel):
    id: str
    name: str
    project_id: str | None
    kind: str


class RefusedHolder(BlockingHolder):
    reason: str


class RoleMoveRefusedProblem(ProblemDetails[Literal["urn:blizzard:problem:role-move-refused"]]):
    holders: list[RefusedHolder]


class RoleInUseProblem(ProblemDetails[Literal["urn:blizzard:problem:role-in-use"]]):
    holders: list[BlockingHolder]


class RoleNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:role-not-found"]]):
    """The requested built-in role has been removed."""


ROLE_MOVE_REFUSED: Final = "urn:blizzard:problem:role-move-refused"
ROLE_IN_USE: Final = "urn:blizzard:problem:role-in-use"
ROLE_NOT_FOUND: Final = "urn:blizzard:problem:role-not-found"
ACCESS_PROBLEM_TYPES: frozenset[str] = frozenset({GRANT_REFUSED, ROLE_MOVE_REFUSED, ROLE_IN_USE, ROLE_NOT_FOUND})
