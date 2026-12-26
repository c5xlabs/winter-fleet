"""Keep a scoped grant from becoming tenant-wide when legacy request models ignore unknown fields."""

from __future__ import annotations

from typing import Annotated, cast

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends, Request, status

from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.ids import IdPrefix
from winter_fleet.hub.api.grant_problems import grant_refused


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
    return "role_id" in body or "project_id" in body or role_id


@inject_sync
def require_legacy_grant(scoped: Annotated[bool, Depends(_names_scope)], flags: FromDishka[Flags]) -> None:
    if scoped:
        flags.require_on("project-access")
        raise grant_refused(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="This operation accepts only a built-in role across the tenant.",
        )
