"""Automation identities and their single grants, in the request's tenant."""

from __future__ import annotations

from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Request, Response, status

from winter_fleet.auth_core import Permission
from winter_fleet.hub.api.access import RequestAccess, anywhere, gate, in_body, project_path
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.members import tenant_of
from winter_fleet.hub.api.problem_rendering import problem_response
from winter_fleet.hub.api.project_params import ManagedProject
from winter_fleet.hub.auth.automation import (
    AutomationIdentities,
    IdentityChange,
    IdentityInUse,
    IdentityListing,
    IdentityMissing,
    IdentityNameTaken,
    IdentityUse,
    RoleMissing,
)
from winter_fleet.hub.auth.grants import OwnGrant, VerbLacked
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import TENANT, Area, Project
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.wire.access import AreaInput, GrantAreaRef, GrantView, IdentityProjectView, IdentityView, UseRef
from winter_fleet.wire.identity import IdentityCreateRequest, IdentityEditRequest, IdentityInUseProblem
from winter_fleet.wire.me import RoleRef

router = APIRouter(
    prefix="/api", tags=["identities"], dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)]
)
_Manager = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, at=anywhere))]
_Writer = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, at=in_body))]


def _area(area: AreaInput) -> Area:
    return TENANT if area.project_id is None else Project(ProjectId(area.project_id))


def _users(users: list[IdentityUse]) -> list[UseRef]:
    return [UseRef(kind=user.kind, id=user.id, name=user.name) for user in users]


def _view(item: IdentityListing) -> IdentityView:
    identity = item.identity
    grant = identity.grant
    if isinstance(grant.area, Project):
        assert item.project is not None
        slug, name = item.project
        area = GrantAreaRef(kind="project", project_id=grant.area.project_id, slug=slug, name=name)
    else:
        area = GrantAreaRef(kind="tenant")
    return IdentityView(
        identity_id=identity.identity_id,
        name=identity.name,
        grant=GrantView(
            area=area,
            role=RoleRef(role_id=grant.role.role_id, name=grant.role.name),
            assignable_role_ids=item.assignable,
            revocable=item.revocable,
        ),
        used_by=_users(item.users),
        usable=item.usable,
    )


def _change(
    service: AutomationIdentities,
    actor: ResolvedIdentity,
    access: RequestAccess,
    key: str | None,
    change: IdentityChange | None,
) -> IdentityListing | None:
    try:
        return service.change(tenant_of(actor), actor.principal(), key, change)
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except OwnGrant as exc:
        raise grant_refused(403, str(exc)) from exc
    except IdentityMissing as exc:
        raise grant_refused(404, "Identity or project not found.") from exc
    except RoleMissing as exc:
        raise grant_refused(422, "Role not found.") from exc
    except IdentityNameTaken as exc:
        raise grant_refused(409, "Identity name already in use.") from exc


@router.get(
    "/identity-projects/{project}",
    response_model=IdentityProjectView,
    **flag_guard("project-access"),
)
def identity_project(
    _actor: Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, at=project_path))], target: ManagedProject
) -> IdentityProjectView:
    """Resolve a project for an identity grant."""
    return IdentityProjectView(project_id=target.project_id)


@router.get("/identities", response_model=list[IdentityView], **flag_guard("project-access"))
@inject_sync
def list_identities(
    service: FromDishka[AutomationIdentities], actor: _Manager, access: RequestAccess
) -> list[IdentityView]:
    """The identities in areas the caller manages."""
    projects = access.project_limit(Permission.USER_MANAGE)
    return [_view(item) for item in service.listing(tenant_of(actor), actor.principal(), projects)]


@router.post(
    "/identities",
    status_code=status.HTTP_201_CREATED,
    response_model=IdentityView,
    **flag_guard("project-access"),
)
@inject_sync
def create_identity(
    body: IdentityCreateRequest, service: FromDishka[AutomationIdentities], actor: _Writer, access: RequestAccess
) -> IdentityView:
    """Create an identity holding one role in one area."""
    item = _change(service, actor, access, None, IdentityChange(body.name, body.role_id, _area(body.area)))
    assert item is not None
    return _view(item)


@router.patch(
    "/identities/{identity_id}",
    response_model=IdentityView,
    **flag_guard("project-access"),
)
@inject_sync
def edit_identity(
    identity_id: str,
    body: IdentityEditRequest,
    service: FromDishka[AutomationIdentities],
    actor: _Writer,
    access: RequestAccess,
) -> IdentityView:
    """Rename, move or regrant an identity."""
    change = IdentityChange(body.name, body.role_id, None if body.area is None else _area(body.area))
    item = _change(service, actor, access, identity_id, change)
    assert item is not None
    return _view(item)


@router.delete(
    "/identities/{identity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    **flag_guard("project-access"),
)
@inject_sync
def delete_identity(
    identity_id: str,
    request: Request,
    service: FromDishka[AutomationIdentities],
    actor: _Manager,
    access: RequestAccess,
) -> Response:
    """Remove an identity, or name everything still acting as it."""
    try:
        _change(service, actor, access, identity_id, None)
    except IdentityInUse as exc:
        return problem_response(
            IdentityInUseProblem(
                type="urn:blizzard:problem:identity-in-use",
                title="Identity in use",
                detail=str(exc),
                instance=request.url.path,
                status=409,
                users=_users(exc.users),
            )
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
