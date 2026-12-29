"""The route holder's credentials for a single visit."""

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, Field

from winter_fleet.wire.base import WireModel
from winter_fleet.wire.problem import ProblemDetails

NO_HUB_ACCESS: Final = "urn:blizzard:problem:no-hub-access"
ROUTE_LOST: Final = "urn:blizzard:problem:route-lost"
HUB_ACCESS_PROBLEM_TYPES: Final = frozenset({NO_HUB_ACCESS, ROUTE_LOST})


class HubAccessRequest(BaseModel):
    route_token: str = Field(repr=False)


class HubAccessRenewal(WireModel):
    expires_at: datetime


class HubAccessResponse(HubAccessRenewal):
    token: str = Field(repr=False)
    tenant_id: str
    hub_url: str


class NoHubAccessProblem(ProblemDetails[Literal["urn:blizzard:problem:no-hub-access"]]):
    """This visit runs as a builder."""


class RouteLostProblem(ProblemDetails[Literal["urn:blizzard:problem:route-lost"]]):
    """The caller cannot prove it holds the live route."""
