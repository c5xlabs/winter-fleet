"""Invitation wire bodies — the create request and response, the invitation view, and the listing."""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import FlagGuarded
from winter_fleet.foundation.invitations import (
    DEFAULT_LIFETIME_DAYS,
    MAX_LIFETIME_DAYS,
    MIN_LIFETIME_DAYS,
    InvitationState,
)
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.problem import ProblemDetails
from winter_fleet.wire.vocabulary import OPEN


class InvitationCreateRequest(BaseModel):
    """Invite ``email`` for ``expires_in`` whole days. Supply exactly one of ``role`` and ``role_id``.
    ``role_id`` and ``project_id`` require ``project-access``. Omit ``project_id`` for a tenant-wide invitation."""

    model_config = ConfigDict(
        json_schema_extra={
            "oneOf": [
                {"required": ["role"], "properties": {"role": {"type": "string"}, "role_id": {"type": "null"}}},
                {"required": ["role_id"], "properties": {"role_id": {"type": "string"}, "role": {"type": "null"}}},
            ]
        }
    )

    #: The one address that may accept the invitation; stored lowercased.
    email: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^@\s]+@[^@\s]+$")]
    #: A membership role: ``guest``, ``contributor`` or ``admin``.
    role: Role | None = Field(default=None, exclude_if=lambda value: value is None)
    role_id: str | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)
    project_id: str | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)
    #: Whole days the invitation stays live.
    expires_in: Annotated[int, Field(strict=True, ge=MIN_LIFETIME_DAYS, le=MAX_LIFETIME_DAYS)] = DEFAULT_LIFETIME_DAYS

    @model_validator(mode="after")
    def check_role(self) -> Self:
        if (self.role is None) == (self.role_id is None):
            raise ValueError("Name exactly one of role and role_id.")
        return self


class InvitationEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_id: str = Field(min_length=1)


class InvitationView(WireModel):
    """One invitation as its tenant's admins see it — never its token."""

    invitation_id: str
    email: str
    role: Annotated[Role | Unrecognized, OPEN]
    role_id: Annotated[str | None, FlagGuarded("project-access")] = None
    project_id: Annotated[str | None, FlagGuarded("project-access")] = None
    #: The issuing user's id.
    created_by: str
    created_at: str
    expires_at: str
    state: Annotated[InvitationState | Unrecognized, OPEN]
    #: The accepting user's id — set only when ``state`` is ``accepted``.
    accepted_by: str | None = None


class InvitationCreateResponse(BaseModel):
    """The issued invitation and its token. The token appears in this response only, once; it cannot be
    read back later."""

    invitation: InvitationView
    token: str


class InvitationListResponse(BaseModel):
    """Every invitation of the request's tenant, oldest first."""

    invitations: list[InvitationView]


INVITATION_NOT_FOUND: Final = "urn:blizzard:problem:invitation-not-found"


INVITATION_ALREADY_RESOLVED: Final = "urn:blizzard:problem:invitation-already-resolved"


class InvitationNotFoundProblem(ProblemDetails[Literal["urn:blizzard:problem:invitation-not-found"]]):
    """The tenant holds no such invitation."""


class InvitationAlreadyResolvedProblem(ProblemDetails[Literal["urn:blizzard:problem:invitation-already-resolved"]]):
    """The invitation was already accepted, revoked, or expired."""


INVITATION_PROBLEM_TYPES: frozenset[str] = frozenset({INVITATION_NOT_FOUND, INVITATION_ALREADY_RESOLVED})
