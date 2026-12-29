"""The tenant role catalogue and revision-checked changes."""

from __future__ import annotations

from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Header, Request, Response

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.unrecognized import Unrecognized
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.access import RequestAccess, anywhere, gate
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.members import tenant_of
from winter_fleet.hub.api.narrowed import narrowed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.problem_rendering import problem_response
from winter_fleet.hub.api.project_params import project_ref
from winter_fleet.hub.auth.grants import BuiltinAdmin, OwnGrant, VerbLacked
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.roles import (
    ListedRole,
    RoleConflict,
    RoleInUse,
    RoleMissing,
    RoleMoveRefused,
    RoleRefused,
    TenantRoles,
)
from winter_fleet.hub.scopes.narrowed import NarrowedReads
from winter_fleet.wire.access import (
    BlockingHolder,
    GrantAreaRef,
    HolderCounts,
    RefusedHolder,
    RoleCreateRequest,
    RoleEditRequest,
    RoleHolder,
    RoleHolders,
    RoleInUseProblem,
    RoleMoveRefusedProblem,
    RoleMoveRequest,
    RoleMoveResponse,
    RoleView,
)
from winter_fleet.wire.project import ProjectRef

router = APIRouter(
    prefix="/api", tags=["roles"], dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)]
)
_Manager = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE))]


def _view(item: ListedRole) -> RoleView:
    role = item.role
    holders = None
    if item.holders is not None:
        holders = RoleHolders()
        groups = {
            "members": holders.members,
            "identities": holders.identities,
            "invitations": holders.invitations,
            "keys": holders.keys,
        }
        for holder in item.holders:
            area = GrantAreaRef(kind="tenant")
            if holder.project_id is not None:
                slug, name = item.projects[holder.project_id]
                area = GrantAreaRef(kind="project", project_id=holder.project_id, slug=slug, name=name)
            groups[holder.kind].append(RoleHolder(id=holder.id, name=holder.name, area=area))
    return RoleView(
        role_id=role.role_id,
        name=role.name,
        builtin=role.builtin,
        verbs=[*sorted(role.verbs), *(Unrecognized(v) for v in item.unknown)],
        revision=role.revision,
        editable=[*sorted(item.editable)],
        holders=holders,
    )


@router.get("/roles", response_model=list[RoleView])
@inject_sync
def list_roles(
    service: FromDishka[TenantRoles],
    actor: Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, at=anywhere))],
    access: RequestAccess,
) -> list[RoleView]:
    try:
        return [_view(item) for item in service.listing(tenant_of(actor), actor.principal())]
    except VerbLacked as exc:
        raise access.lacking(exc) from exc


@router.get(
    "/roles/projects",
    response_model=list[ProjectRef],
    **flag_guard("project-access", dependencies=[Depends(gate(Permission.USER_MANAGE, at=anywhere))]),
)
def grant_projects(reads: Annotated[NarrowedReads, Depends(narrowed(Permission.USER_MANAGE))]) -> list[ProjectRef]:
    """Project choices for grants, limited to the projects the caller manages."""
    return [project_ref(project) for project in reads.projects.list_all()]


def _change(
    service: TenantRoles,
    actor: ResolvedIdentity,
    access: RequestAccess,
    body: RoleCreateRequest | RoleEditRequest,
    role_id: str | None = None,
    revision: int | None = None,
) -> RoleView:
    try:
        return _view(
            service.change(
                tenant_of(actor),
                actor.principal(),
                name=body.name,
                add=frozenset(body.verbs if isinstance(body, RoleCreateRequest) else body.add),
                remove=frozenset(body.remove) if isinstance(body, RoleEditRequest) else frozenset(),
                role_id=role_id,
                revision=revision,
            )
        )
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except (BuiltinAdmin, OwnGrant) as exc:
        raise grant_refused(403, str(exc)) from exc
    except RoleConflict as exc:
        raise ProblemHTTPException(partial(problems.revision_conflict_problem, str(exc))) from exc
    except RoleMissing as exc:
        raise grant_refused(404, str(exc)) from exc
    except RoleRefused as exc:
        raise grant_refused(422, str(exc)) from exc


@router.post("/roles", response_model=RoleView, status_code=201, **flag_guard("project-access"))
@inject_sync
def create_role(
    body: RoleCreateRequest, service: FromDishka[TenantRoles], actor: _Manager, access: RequestAccess
) -> RoleView:
    return _change(service, actor, access, body)


@router.patch("/roles/{role_id}", response_model=RoleView, **flag_guard("project-access"))
@inject_sync
def edit_role(
    role_id: str,
    body: RoleEditRequest,
    if_match: Annotated[str, Header(alias="If-Match", pattern=r"^[0-9]+$", max_length=20)],
    service: FromDishka[TenantRoles],
    actor: _Manager,
    access: RequestAccess,
) -> RoleView:
    return _change(service, actor, access, body, role_id, int(if_match))


@router.post("/roles/{role_id}/moves", response_model=RoleMoveResponse, **flag_guard("project-access"))
@inject_sync
def move_role(
    role_id: str,
    body: RoleMoveRequest,
    request: Request,
    service: FromDishka[TenantRoles],
    actor: _Manager,
    access: RequestAccess,
) -> RoleMoveResponse | Response:
    try:
        counts = service.move(tenant_of(actor), actor.principal(), role_id, body.to_role_id)
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except RoleMissing as exc:
        raise grant_refused(404, str(exc)) from exc
    except RoleRefused as exc:
        raise grant_refused(422, str(exc)) from exc
    except RoleMoveRefused as exc:
        return problem_response(
            RoleMoveRefusedProblem(
                type="urn:blizzard:problem:role-move-refused",
                title="Role move refused",
                status=409,
                detail=str(exc),
                instance=request.url.path,
                holders=[
                    RefusedHolder(id=h.id, name=h.name, kind=h.kind, project_id=h.project_id, reason=str(reason))
                    for h, reason in exc.holders
                ],
            )
        )
    return RoleMoveResponse(moved=HolderCounts(**counts))


@router.delete("/roles/{role_id}", status_code=204, response_model=None, **flag_guard("project-access"))
@inject_sync
def delete_role(
    role_id: str, request: Request, service: FromDishka[TenantRoles], actor: _Manager, access: RequestAccess
) -> Response:
    try:
        service.remove(tenant_of(actor), actor.principal(), role_id)
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except BuiltinAdmin as exc:
        raise grant_refused(403, str(exc)) from exc
    except RoleMissing as exc:
        raise grant_refused(404, str(exc)) from exc
    except RoleInUse as exc:
        return problem_response(
            RoleInUseProblem(
                type="urn:blizzard:problem:role-in-use",
                title="Role in use",
                status=409,
                detail=str(exc),
                instance=request.url.path,
                holders=[
                    BlockingHolder(id=h.id, name=h.name, kind=h.kind, project_id=h.project_id) for h in exc.holders
                ],
            )
        )
    return Response(status_code=204)
