"""Tenant administration routes — hub-level, under ``TENANT_ADMIN``: create, list, rename and delete the hub's tenants,
and reconcile the packaged graphs into every open tenant. No route resolves a request tenant,
since each names the tenants it acts on itself."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Response, status

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.tenants import TenantDeletionState
from winter_fleet.hub.api import problems, problems_admin
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import require_hub
from winter_fleet.hub.api.door import RequestDoor
from winter_fleet.hub.api.held import Held
from winter_fleet.hub.api.held_graphs import HeldGraphs
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.held import HeldWork
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.domain.graph.model import Graph
from winter_fleet.hub.domain.tenancy.administration import (
    Tenant,
    TenantAdministration,
    TenantAdminUnknown,
    TenantMemberUnknown,
    TenantNameRefused,
)
from winter_fleet.hub.domain.tenancy.teardown import LastTenant, TenantAlreadyDeleted, TenantTeardown
from winter_fleet.hub.graph_sync import (
    GraphReconciliation,
    GraphReconciliations,
    GraphSyncStatus,
    reconcile_open_tenants,
)
from winter_fleet.hub.open_tenants import OpenTenants
from winter_fleet.hub.tenancy import TenantId, UnknownTenant
from winter_fleet.wire.graph import GraphSyncEntry
from winter_fleet.wire.tenant import (
    AdminGraphSyncResponse,
    TenantCarryOverRequest,
    TenantCreateRequest,
    TenantDeletionResponse,
    TenantGraphSync,
    TenantRenameRequest,
    TenantView,
)

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(reject_runner_principal)])

TenantAdmin = Annotated[ResolvedIdentity, Depends(require_hub(Permission.TENANT_ADMIN))]


def _view(tenant: Tenant) -> TenantView:
    return TenantView(
        tenant_id=tenant.tenant_id,
        name=tenant.name,
        created_at=iso_utc(tenant.created_at),
        created_by=tenant.created_by,
        state=tenant.state,
        closed_at=iso_utc(tenant.closed_at) if tenant.closed_at is not None else None,
    )


@router.post("/tenants", response_model=TenantView, status_code=status.HTTP_201_CREATED)
@inject_sync
def create_tenant(
    body: TenantCreateRequest, actor: TenantAdmin, door: RequestDoor, admin: FromDishka[TenantAdministration]
) -> TenantView:
    """Create a tenant in one transaction, its packaged graphs minted, its default project created through the
    request's door and, when named, its first admin granted; it is usable the moment this answers. ``404`` when
    ``admin_user_id`` names no user, ``422`` when the name is not a tenant name's shape — nothing is created."""
    try:
        tenant = admin.create(
            body.name, admin_user_id=body.admin_user_id, by=actor.principal(), door=door, origin=actor.tenant
        )
    except TenantNameRefused as exc:
        raise ProblemHTTPException(partial(problems_admin.tenant_name_refused_problem, str(exc))) from exc
    except TenantAdminUnknown as exc:
        raise ProblemHTTPException(partial(problems_admin.user_not_found_problem, "no such user")) from exc
    return _view(tenant)


@router.get("/tenants", response_model=list[TenantView])
@inject_sync
def list_tenants(admin: FromDishka[TenantAdministration], actor: TenantAdmin) -> list[TenantView]:
    """List open and deleting tenants by id. A step bearer sees only its issuing tenant."""
    return [_view(t) for t in admin.list_tenants() if actor.tenant is None or actor.tenant == t.tenant_id]


@router.post(
    "/tenants/{tenant_id}/carry-over",
    response_model=None,
    status_code=status.HTTP_204_NO_CONTENT,
)
@inject_sync
def carry_over(
    tenant_id: str, body: TenantCarryOverRequest, admin: FromDishka[TenantAdministration], actor: TenantAdmin
) -> Response:
    """Give the tenant's carried-over chunks and cadences to a member. Refuse an unknown tenant or member with 404."""
    try:
        admin.carry_over(TenantId(tenant_id), body.user_id, by=actor.principal() if actor.tenant else None)
    except TenantMemberUnknown as exc:
        raise ProblemHTTPException(partial(problems_admin.member_not_found_problem, "no such member")) from exc
    except UnknownTenant as exc:
        raise ProblemHTTPException(problems.tenant_not_found_problem) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/tenants/{tenant_id}",
    response_model=TenantView,
)
@inject_sync
def rename_tenant(
    tenant_id: str, body: TenantRenameRequest, admin: FromDishka[TenantAdministration], actor: TenantAdmin
) -> TenantView:
    """Rename an open tenant; ``404`` when no open tenant has the id, ``422`` when the name is not a tenant name's
    shape."""
    try:
        return _view(admin.rename(TenantId(tenant_id), body.name, by=actor.principal() if actor.tenant else None))
    except TenantNameRefused as exc:
        raise ProblemHTTPException(partial(problems_admin.tenant_name_refused_problem, str(exc))) from exc
    except UnknownTenant as exc:
        raise ProblemHTTPException(problems.tenant_not_found_problem) from exc


@router.delete(
    "/tenants/{tenant_id}",
    response_model=TenantDeletionResponse,
    responses={
        status.HTTP_202_ACCEPTED: {"model": TenantDeletionResponse, "description": "The deletion is underway."},
        status.HTTP_404_NOT_FOUND: {"description": "No tenant has the id."},
        status.HTTP_409_CONFLICT: {"description": "The tenant is the hub's only open tenant."},
        status.HTTP_410_GONE: {"description": "The tenant was deleted."},
    },
)
@inject_sync
def delete_tenant(
    tenant_id: str, actor: TenantAdmin, teardown: FromDishka[TenantTeardown], response: Response
) -> TenantDeletionResponse:
    """Close a tenant and drain it inline under a row budget: ``200`` with the rows removed when the drain finishes
    inside it, else ``202`` while the ``tenant_teardown`` sweep carries on. A tenant whose deletion is underway answers
    ``202`` and is left as it is; one already deleted answers ``410``; the hub's only open tenant is refused ``409``."""
    tenant = TenantId(tenant_id)
    try:
        progress = teardown.delete(tenant, by=actor.principal() if actor.tenant else actor.user_id)
    except UnknownTenant as exc:
        raise ProblemHTTPException(problems.tenant_not_found_problem) from exc
    except LastTenant as exc:
        raise ProblemHTTPException(problems_admin.last_tenant_problem) from exc
    except TenantAlreadyDeleted as exc:
        raise ProblemHTTPException(partial(problems_admin.tenant_deleted_problem, "tenant deleted")) from exc
    if progress.state is TenantDeletionState.DELETING:
        response.status_code = status.HTTP_202_ACCEPTED
    return TenantDeletionResponse(tenant_id=tenant, state=progress.state, rows_removed=progress.rows_removed)


@router.post(
    "/graphs/sync",
    response_model=AdminGraphSyncResponse,
)
@inject_sync
def sync_every_tenant(
    open_tenants: FromDishka[OpenTenants],
    reconciliations: FromDishka[GraphReconciliations],
    actor: TenantAdmin,
    flags: FromDishka[Flags],
    identities: FromDishka[AutomationIdentities],
    members: FromDishka[TenantMembers],
) -> AdminGraphSyncResponse:
    """Reconcile packaged graphs in every open tenant, or only the issuing tenant for a step bearer.
    A held mint returns 403. Definition failures appear as ``failed`` rows in the report."""
    targets = open_tenants.refresh()
    if actor.tenant is not None:
        targets = {key: name for key, name in targets.items() if key == actor.tenant}

    def check_for(tenant: TenantId, reconciliation: GraphReconciliation) -> Callable[[Graph], None]:
        reads = reconciliation.work
        assert reads is not None
        work = HeldWork(tenant, identities, members, reads.accountable)
        # A step retains its issued grant. A hub session needs its own reach in each target tenant.
        by = actor.principal() if actor.tenant is not None else work.person(actor.user_id)
        held = Held(True, by, work, reconciliation.graphs, reads.facts)
        return HeldGraphs(held, reconciliation.graphs, reads.chunks, reads.cadences, reads.routines).check

    reports = reconcile_open_tenants(
        targets, reconciliations, by=actor.principal(), check_for=check_for if flags.on("agent-access") else None
    )
    tenants = [
        TenantGraphSync(
            tenant_id=report.tenant,
            name=report.name,
            ok=all(o.status is not GraphSyncStatus.FAILED for o in report.outcomes),
            entries=[
                GraphSyncEntry(name=o.name, status=o.status.value, graph_id=o.graph_id, detail=o.detail)
                for o in report.outcomes
            ],
        )
        for report in reports
    ]
    return AdminGraphSyncResponse(ok=all(t.ok for t in tenants), tenants=tenants)
