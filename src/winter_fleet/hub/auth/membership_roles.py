"""The roles a tenant membership may carry, apart from the memberships themselves so a client verb naming one loads
no hub domain."""

from __future__ import annotations

from typing import Final

from winter_fleet.auth_core import Role

#: ``pending`` and ``superuser`` are never one.
MEMBERSHIP_ROLES: Final[tuple[Role, ...]] = (Role.GUEST, Role.CONTRIBUTOR, Role.ADMIN)
