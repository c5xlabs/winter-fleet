"""The record of one declared problem variant."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from winter_fleet.foundation.roles import dto

PROBLEM_MEDIA_TYPE = "application/problem+json"
# Key bearers can receive additional variants without widening released clients' response unions.
KEY_PROBLEM_MEDIA_TYPE = 'application/problem+json; profile="urn:blizzard:access-key"'


@dto
@dataclass(frozen=True)
class ProblemDeclaration:
    """One operation/status/model variant, independent of route registration."""

    method: str
    path: str
    status_code: int
    model: type[BaseModel]
    media_type: str = PROBLEM_MEDIA_TYPE
