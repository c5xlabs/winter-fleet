"""The person signed in to the runner's pages, as a route that records who acted reads them."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends

from winter_fleet.runner.api.federation import require_human_api
from winter_fleet.runner.auth.session import IMPLICIT_SESSION, RunnerSession
from winter_fleet.runner.throttle.acted_by import ActedBy

#: The session the human gate admitted: a person's, or :data:`IMPLICIT_SESSION`, which names nobody.
SignedIn = Annotated[RunnerSession, Depends(require_human_api)]


def acted_by(session: RunnerSession, *, claimed: str) -> ActedBy:
    """The person ``session`` signed in, whatever name the client ``claimed``; ``claimed`` as sent when nobody is."""
    if session is IMPLICIT_SESSION:
        return ActedBy(claimed)
    return ActedBy(session.username, session.user_id)
