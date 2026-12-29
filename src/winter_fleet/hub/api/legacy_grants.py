"""Reject reserved grant inputs before validation or defaults can erase the caller's intent."""

from __future__ import annotations

from typing import Annotated, cast

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends, Request

from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.ids import IdPrefix
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.wire.access import ReservedGrantFields


async def _reserved(request: Request) -> bool:
    try:
        body = await request.json()
    except ValueError:
        return False
    return isinstance(body, dict) and any(field in body for field in ReservedGrantFields.model_fields)


async def _names_scope(request: Request) -> bool:
    # Inspect before body validation: even a role id in place of the required enum gets the flag refusal.
    try:
        body = await request.json()
    except ValueError:
        return False  # Leave malformed bodies to FastAPI.
    if not isinstance(body, dict):
        return False
    role = cast(dict[str, object], body).get("role")
    # Migrated built-ins have compound ids rather than prefixed ULIDs.
    role_id = isinstance(role, str) and role.startswith(f"{IdPrefix.ROLE}_")
    return role_id or any(field in body for field in ReservedGrantFields.model_fields)


@inject_sync
def require_invitation_grant(scoped: Annotated[bool, Depends(_names_scope)], flags: FromDishka[Flags]) -> None:
    if scoped:
        flags.require_on("project-access")


@inject_sync
def require_member_grant(
    reserved: Annotated[bool, Depends(_reserved)],
    scoped: Annotated[bool, Depends(_names_scope)],
    flags: FromDishka[Flags],
) -> None:
    if scoped:
        flags.require_on("project-access")
        if reserved:
            raise grant_refused(422, "Use role for a tenant grant or the area grant route for a project.")
