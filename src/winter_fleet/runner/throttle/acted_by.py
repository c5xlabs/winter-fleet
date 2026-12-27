"""Who a runner's own record names for a pause, a start, or a floor opened by hand."""

from __future__ import annotations

from dataclasses import dataclass

from winter_fleet.foundation.roles import domain_model


@domain_model
@dataclass(frozen=True)
class ActedBy:
    """``by`` is the name the runner's pages show; ``user_id`` the signed-in person's hub user id, ``None`` when nobody
    was signed in or their session holds no id."""

    by: str
    user_id: str | None = None
