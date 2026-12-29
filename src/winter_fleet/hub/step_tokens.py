"""The route holder's grant-bound token writes."""

import hmac
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.tokens import TokenHash
from winter_fleet.hub.domain.chunk.model import RouteHistory


class StepTokenError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@domain_model
@dataclass(frozen=True)
class IssuedStepToken:
    token: str = field(repr=False)
    expires_at: datetime


@domain_model
@dataclass(frozen=True)
class StepTokenEligibility:
    routes: RouteHistory
    route_id: str | None
    holder: str | None
    start_id: str | None
    granted: bool

    def authorize(self, runner_id: str, route_token: str) -> tuple[str, str]:
        live = self.routes.newest_token
        if self.route_id is None or self.holder != runner_id or live is None:
            raise StepTokenError("route-lost")
        if not hmac.compare_digest(TokenHash(route_token).hex, live.token_hash):
            raise StepTokenError("route-lost")
        if self.start_id is None:
            raise StepTokenError("person-left")
        if not self.granted:
            raise StepTokenError("no-hub-access")
        return self.start_id, self.route_id

    @staticmethod
    def require_issued(renewed: int) -> None:
        if not renewed:
            raise StepTokenError("no-hub-access")


class StepTokens(Protocol):
    def issue(self, *, chunk_id: str, runner_id: str, route_token: str, clock: IClock) -> IssuedStepToken: ...

    def renew(self, *, chunk_id: str, runner_id: str, route_token: str, clock: IClock) -> datetime: ...
