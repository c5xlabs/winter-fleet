"""The route holder's grant-bound token writes."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.roles import domain_model


class StepTokenError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@domain_model
@dataclass(frozen=True)
class IssuedStepToken:
    token: str = field(repr=False)
    expires_at: datetime


class StepTokens(Protocol):
    def issue(self, *, chunk_id: str, runner_id: str, route_token: str, now: datetime) -> IssuedStepToken: ...

    def renew(self, *, chunk_id: str, runner_id: str, route_token: str, now: datetime) -> datetime: ...
