"""Membership, per-area grant, and work handover routes in the request tenant."""

from __future__ import annotations

from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import Flags, without_off_fields
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api import problems_admin
from winter_fleet.hub.api.access import Access, RequestAccess, anywhere, gate
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import TenantBoundAdmitting, tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused, role_not_found
from winter_fleet.hub.api.legacy_grants import require_member_grant
from winter_fleet.hub.api.narrowed import narrowed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.auth.grants import BuiltinRoleMissing, InvalidTaker, LastAdmin, NotAMember, OwnGrant, VerbLacked
from winter_fleet.hub.auth.identities import IReadIdentityRepository
from winter_fleet.hub.auth.memberships import (
    GrantRoleMissing,
    Member,
    MemberDirectory,
    MembershipRoleRefused,
    TenantMembers,
    WorkCounts,
)
from winter_fleet.hub.auth.models import Identity, ResolvedIdentity
from winter_fleet.hub.auth.reach import TENANT, Area, Project, tenant_role
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, ProjectId
from winter_fleet.hub.scopes.narrowed import NarrowedProjectReads, NarrowedReads
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire.access import GrantAreaRef, GrantView
from winter_fleet.wire.me import RoleRef
from winter_fleet.wire.user import (
    AreaGrantRequest,
    HandoverRequest,
    MemberFilter,
    MemberRoleRequest,
    MemberView,
    MemberWork,
    UserIdentityView,
)

router = APIRouter(
    prefix="/api", tags=["members"], dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)]
)
#: The membership changes, which a hub administrator may make in any open tenant without a membership of their own.
grants_router = APIRouter(
    prefix="/api",
    tags=["members"],
    dependencies=[
        Depends(reject_runner_principal),
        Depends(TenantBoundAdmitting(Permission.MEMBERSHIP_GRANT_ANY)),
    ],
)

ManagedReads = Annotated[NarrowedReads, Depends(narrowed(Permission.USER_MANAGE))]
Manager = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, at=anywhere))]
Granter = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE, or_hub=Permission.MEMBERSHIP_GRANT_ANY))]


def tenant_of(actor: ResolvedIdentity) -> TenantId:
    """The tenant a tenant route's principal was resolved for."""
    assert actor.tenant is not None, "a tenant route resolves its principal for the request's tenant"
    return actor.tenant


def identity_views(identities: list[Identity]) -> list[UserIdentityView]:
    return [UserIdentityView(provider_name=i.provider_name, handle=i.handle) for i in identities]


def change_membership(
    users: IReadUserRepository,
    members: TenantMembers,
    access: Access,
    actor: ResolvedIdentity,
    user_id: str,
    to_role: Role | str | None,
    area: Area | None = None,
    *,
    hand_to: str | None = None,
) -> Member:
    """Move ``user_id`` to ``to_role`` (``None`` revokes) in the actor's tenant, answering each refusal: ``404`` for a
    user that does not exist or is no member, alike; ``422`` for a role no membership holds; ``403`` for changing your
    own role, or one that takes a verb you lack; ``409`` for the tenant's last admin."""
    subject = users.get(user_id) or users.get_by_username(user_id)
    if area is None and isinstance(to_role, str) and to_role in Role:
        to_role = Role(to_role)
    if subject is None:
        raise _unknown(NotAMember(user_id), area)
    try:
        return members.change(
            actor=actor,
            subject=members.member(subject, tenant=tenant_of(actor)),
            to_role=to_role,
            area=area,
            hand_to=hand_to,
        )
    except NotAMember as exc:
        raise _unknown(exc, area) from exc
    except BuiltinRoleMissing as exc:
        raise role_not_found() from exc
    except GrantRoleMissing as exc:
        raise grant_refused(422, "Role not found.") from exc
    except (OwnGrant, InvalidTaker) as exc:
        raise ProblemHTTPException(partial(problems_admin.membership_change_refused_problem, str(exc))) from exc
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    except LastAdmin as exc:
        raise ProblemHTTPException(partial(problems_admin.last_admin_kept_problem, str(exc))) from exc


def refuse_membership_role(request: Request, exc: Exception) -> JSONResponse:
    """Answer a membership change or invitation naming a role no membership holds: ``422``."""
    assert isinstance(exc, MembershipRoleRefused)
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": str(exc)})


def _unknown(exc: NotAMember, area: Area | None) -> ProblemHTTPException:
    return ProblemHTTPException(
        partial(problems_admin.member_not_found_problem, "no such member" if area is not None else str(exc))
    )


def managed_project_id(
    project: str, projects: IReadProjectRepository | NarrowedProjectReads, access: Access
) -> ProjectId:
    found = projects.resolve(project)
    detail = f"unknown project {project!r}"
    if found is None:
        if isinstance(projects, NarrowedProjectReads) and (hidden := projects.hidden(project)) is not None:
            access.require(
                Permission.USER_MANAGE,
                Project(hidden),
                not_found=partial(problems_admin.project_not_found_problem, detail),
            )
        raise ProblemHTTPException(partial(problems_admin.project_not_found_problem, detail))
    access.require(
        Permission.USER_MANAGE,
        Project(found.project_id),
        not_found=partial(problems_admin.project_not_found_problem, detail),
    )
    return found.project_id


def member_limit(
    project: str | None, projects: NarrowedProjectReads, access: Access, flags: Flags
) -> frozenset[ProjectId] | None:
    project = without_off_fields(MemberFilter(project=project), flags).project
    if project is None:
        return access.project_limit(Permission.USER_MANAGE)
    return frozenset({managed_project_id(project, projects, access)})


def _member_view(member: Member, *, identities: list[Identity], directory: MemberDirectory) -> MemberView:
    user = member.user
    choices = directory.choices
    person = choices.standing.person(user.user_id)
    grants: list[GrantView] = []
    for grant in person.grants:
        area = grant.area
        if isinstance(area, Project):
            if area.project_id not in directory.projects:
                continue
            slug, name = directory.projects[area.project_id]
            ref = GrantAreaRef(kind="project", project_id=area.project_id, slug=slug, name=name)
        elif directory.limit is None:
            ref = GrantAreaRef(kind="tenant")
        else:
            continue
        assignable, revocable = directory.grant_options(user.user_id, area)
        grants.append(
            GrantView(
                area=ref,
                role=RoleRef(role_id=grant.role.role_id, name=grant.role.name),
                assignable_role_ids=assignable,
                revocable=revocable,
            )
        )
    removable = choices.revocable(user.user_id)
    return MemberView(
        user_id=user.user_id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        role=tenant_role(person.grants) if directory.limit is None else Role.PENDING,
        grants=grants,
        removable=removable,
        can_hand_to=choices.can_hand_to(user.user_id),
        hub_admin=member.hub_admin,
        created_at=iso_utc(user.created_at),
        identities=identity_views(identities),
        assignable_roles=[*choices.assignable(user.user_id)],
        revocable=removable,
    )


@router.get("/members", response_model=list[MemberView])
@inject_sync
def list_members(
    members_of: FromDishka[TenantMembers],
    flags: FromDishka[Flags],
    actor: Manager,
    access: RequestAccess,
    reads: ManagedReads,
    project: str | None = None,
) -> list[MemberView]:
    """List members and grants within the caller's management reach. Project managers see only grants in the
    projects they manage and the holders of those grants. With ``project-access`` enabled, ``project`` narrows the
    listing to one managed project by ID or slug. Otherwise the selector is ignored."""
    limit = member_limit(project, reads.projects, access, flags)
    directory, members, identities = members_of.listing(actor, tenant_of(actor), limit)
    return [
        without_off_fields(_member_view(m, identities=identities.get(m.user.user_id, []), directory=directory), flags)
        for m in members
    ]


@grants_router.put("/members/{user_id}", response_model=MemberView, dependencies=[Depends(require_member_grant)])
@inject_sync
def grant_membership(
    user_id: str,
    body: MemberRoleRequest,
    users: FromDishka[IReadUserRepository],
    members_of: FromDishka[TenantMembers],
    identity_reads: FromDishka[IReadIdentityRepository],
    flags: FromDishka[Flags],
    access: RequestAccess,
    actor: Granter,
) -> MemberView:
    """Grant ``user_id`` ``role`` in the request's tenant, or change the role they hold there. A role equal to the one
    in force writes nothing. Refused: a user that does not exist or — without ``membership:grant-any`` — is no member
    (``404``, alike), a role that is no membership role (``422``, after the user is found), your own role (``403``),
    and demoting the tenant's last admin (``409``)."""
    member = change_membership(users, members_of, access, actor, user_id, body.role)
    view = _member_view(
        member,
        identities=identity_reads.list_for_user(member.user.user_id),
        directory=members_of.directory(actor, member.tenant, None),
    )
    return without_off_fields(view, flags)


def _work_user_id(users: IReadUserRepository, selector: str) -> str:
    """Resolve former members too. Leave an unknown selector to the same rules as an unknown ID."""
    user = users.get(selector) or users.get_by_username(selector)
    return user.user_id if user is not None else selector


@grants_router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
@inject_sync
def revoke_membership(
    user_id: str,
    users: FromDishka[IReadUserRepository],
    members_of: FromDishka[TenantMembers],
    access: RequestAccess,
    actor: Granter,
    hand_to: str | None = None,
) -> Response:
    """Revoke ``user_id``'s membership in the request's tenant. Refused as a grant is: a user that is no member
    (``404``, unless the actor holds ``membership:grant-any``, for whom it writes nothing), your own (``403``), and the
    tenant's last admin (``409``)."""
    target = _work_user_id(users, hand_to) if hand_to is not None else None
    change_membership(users, members_of, access, actor, user_id, None, hand_to=target)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _area(area: str, projects: IReadProjectRepository, access: Access) -> Area:
    if area == "tenant":
        access.require(Permission.USER_MANAGE, TENANT)
        return TENANT
    return Project(managed_project_id(area, projects, access))


@router.put("/members/{user_id}/grants/{area}", response_model=MemberView, **flag_guard("project-access"))
@inject_sync
def grant_area(
    user_id: str,
    area: str,
    body: AreaGrantRequest,
    actor: Manager,
    access: RequestAccess,
    projects: FromDishka[IReadProjectRepository],
    users: FromDishka[IReadUserRepository],
    members_of: FromDishka[TenantMembers],
    identity_reads: FromDishka[IReadIdentityRepository],
    flags: FromDishka[Flags],
) -> MemberView:
    """Set one grant for an existing member named by id or exact username.

    ``area`` is ``tenant`` for the whole tenant, otherwise a project ID or slug. Use the project ID for a project
    whose slug is ``tenant``."""
    target = _area(area, projects, access)
    member = change_membership(users, members_of, access, actor, user_id, body.role_id, target)
    directory = members_of.directory(actor, member.tenant, access.project_limit(Permission.USER_MANAGE))
    view = _member_view(member, identities=identity_reads.list_for_user(member.user.user_id), directory=directory)
    return without_off_fields(view, flags)


@router.delete("/members/{user_id}/grants/{area}", status_code=204, response_model=None, **flag_guard("project-access"))
@inject_sync
def revoke_area(
    user_id: str,
    area: str,
    actor: Manager,
    access: RequestAccess,
    projects: FromDishka[IReadProjectRepository],
    users: FromDishka[IReadUserRepository],
    members_of: FromDishka[TenantMembers],
) -> Response:
    """Revoke just this grant, retaining membership even when no grants remain.

    ``area`` is ``tenant`` for the whole tenant, otherwise a project ID or slug. Use the project ID for a project
    whose slug is ``tenant``."""
    change_membership(users, members_of, access, actor, user_id, None, _area(area, projects, access))
    return Response(status_code=204)


def _work(counts: WorkCounts, flags: Flags) -> MemberWork:
    view = MemberWork(chunks=counts.chunks, cadences=counts.cadences, sentinels=counts.sentinels)
    return without_off_fields(view, flags)


@router.get("/members/{user_id}/work", response_model=MemberWork)
@inject_sync
def member_work(
    user_id: str,
    members: FromDishka[TenantMembers],
    users: FromDishka[IReadUserRepository],
    flags: FromDishka[Flags],
    actor: Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE))],
) -> MemberWork:
    """Count unfinished work, including work left waiting after removal."""
    counts = members.work(tenant_of(actor), _work_user_id(users, user_id))
    return _work(counts, flags)


@router.post("/handovers", response_model=MemberWork)
@inject_sync
def hand_over(
    body: HandoverRequest,
    members: FromDishka[TenantMembers],
    access: RequestAccess,
    flags: FromDishka[Flags],
    actor: Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE))],
) -> MemberWork:
    """Pass unfinished work to the caller or a tenant administrator."""
    try:
        counts = members.hand_over(actor, tenant_of(actor), body.from_user_id, body.to_user_id)
    except InvalidTaker as exc:
        raise ProblemHTTPException(partial(problems_admin.membership_change_refused_problem, str(exc))) from exc
    except VerbLacked as exc:
        raise access.lacking(exc) from exc
    return _work(counts, flags)
