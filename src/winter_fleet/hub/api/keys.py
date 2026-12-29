"""Create, inspect and revoke tenant access keys."""

from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Response

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api.access import RequestAccess, gate, key_itself, member, people_only
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.members import tenant_of
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.usernames import username_of, usernames
from winter_fleet.hub.auth.automation import IdentityDirectory
from winter_fleet.hub.auth.key_management import KeyListing, KeyManagement, KeyMissing, KeyRefused, key_state
from winter_fleet.hub.auth.keys import (
    ActsAs,
    AsIdentity,
    AsPerson,
    BeyondPerson,
    LifetimeTooLong,
    MayNotActAs,
    NameTaken,
    creation_refusal,
)
from winter_fleet.hub.auth.keys import (
    NewKey as Want,
)
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import TENANT, Area, Grant, Project
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.people import SignInMode
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.wire import keys as wire
from winter_fleet.wire.access import GrantAreaRef
from winter_fleet.wire.act import PersonRef
from winter_fleet.wire.auth import PermissionRequiredProblem
from winter_fleet.wire.me import RoleRef


@inject_sync
def _signed_in(mode: FromDishka[SignInMode], flags: FromDishka[Flags]) -> None:
    def disabled(*, instance: str) -> wire.SignInDisabledProblem:
        return wire.SignInDisabledProblem(
            type="urn:blizzard:problem:sign-in-disabled",
            title="Sign-in disabled",
            detail="Access keys require sign-in.",
            status=409,
            instance=instance,
        )

    if not mode.on and flags.on("access-keys"):
        raise ProblemHTTPException(disabled)


router = APIRouter(
    prefix="/api",
    tags=["keys"],
    dependencies=[Depends(reject_runner_principal), Depends(tenant_bound), Depends(_signed_in)],
)
_Member = Annotated[ResolvedIdentity, Depends(member())]
_OwnerOrManager = Annotated[ResolvedIdentity, Depends(member(else_=Permission.USER_MANAGE))]
_Manager = Annotated[ResolvedIdentity, Depends(gate(Permission.USER_MANAGE))]
_Key = Annotated[ResolvedIdentity, Depends(key_itself())]


def _area(area: Area, directory: IdentityDirectory) -> GrantAreaRef:
    if isinstance(area, Project):
        slug, name = directory.projects.get(area.project_id, (None, None))
        return GrantAreaRef(kind="project", project_id=area.project_id, slug=slug, name=name)
    return GrantAreaRef(kind="tenant")


def _role(role_id: str, directory: IdentityDirectory) -> RoleRef:
    role = directory.roles.get(role_id)
    return RoleRef(role_id=role_id, name=role.name if role else role_id)


def _identity(identity_id: str, directory: IdentityDirectory) -> wire.IdentityKeyView:
    identity = directory.identities.get(identity_id)
    return wire.IdentityKeyView(
        kind="identity",
        identity_id=identity_id,
        name=identity.name if identity else identity_id,
        role=_role(identity.grant.role.role_id, directory) if identity else None,
        area=_area(identity.grant.area, directory) if identity else None,
    )


def _views(listing: KeyListing, users: IReadUserRepository) -> list[wire.KeyView]:
    directory = listing.directory
    people = usernames(users, (key.user_id for key, _ in listing.rows))
    result: list[wire.KeyView] = []
    for key, last in listing.rows:
        grant = key.acts_as
        result.append(
            wire.KeyView(
                key_id=key.key_id,
                name=key.name,
                hint=key.hint,
                person=PersonRef(user_id=key.user_id, name=username_of(people, key.user_id)),
                acts_as=_identity(grant.identity_id, directory)
                if isinstance(grant, AsIdentity)
                else wire.PersonKeyView(
                    kind="person", role=_role(grant.role_id, directory), area=_area(grant.area, directory)
                ),
                created_at=iso_utc(key.created_at),
                expires_at=iso_utc(key.expires_at),
                last_used_at=iso_utc(last) if last else None,
                state=key_state(key, listing.now),
            )
        )
    return result


@router.get("/keys/choices", **flag_guard("access-keys"))
@inject_sync
def key_choices(actor: _Member, service: FromDishka[KeyManagement]) -> wire.KeyChoices:
    directory, limit = service.choices(tenant_of(actor))
    principal = actor.principal()
    areas: list[Area] = [TENANT, *(Project(ProjectId(pid)) for pid in directory.projects)]
    roles: list[wire.KeyRoleChoice] = []
    for role in directory.roles.values():
        allowed = [
            _area(area, directory)
            for area in areas
            if creation_refusal(principal, Want("", 1, Grant(actor.user_id, area, role)), limit) is None
        ]
        if allowed:
            roles.append(wire.KeyRoleChoice(role=_role(role.role_id, directory), areas=allowed))
    identities = [
        _identity(item.identity_id, directory)
        for item in directory.identities.values()
        if creation_refusal(principal, Want("", 1, item), limit) is None
    ]
    return wire.KeyChoices(roles=roles, identities=identities, longest_days=limit, default_days=min(90, limit))


def _refused(exc: KeyRefused, access: RequestAccess) -> ProblemHTTPException:
    reason = exc.reason
    if isinstance(reason, LifetimeTooLong):

        def lifetime(*, instance: str) -> wire.KeyLifetimeProblem:
            return wire.KeyLifetimeProblem(
                type="urn:blizzard:problem:key-lifetime",
                title="Key lifetime too long",
                detail=f"Choose at most {reason.longest_days} days.",
                longest_days=reason.longest_days,
                status=422,
                instance=instance,
            )

        return ProblemHTTPException(lifetime)
    if isinstance(reason, NameTaken):

        def taken(*, instance: str) -> wire.KeyNameTakenProblem:
            return wire.KeyNameTakenProblem(
                type="urn:blizzard:problem:key-name-taken",
                title="Key name taken",
                detail="A live key already has this name.",
                status=409,
                instance=instance,
            )

        return ProblemHTTPException(taken)
    if isinstance(reason, (BeyondPerson, MayNotActAs)):
        assert exc.missing is not None
        lacking = access.lacking(exc.missing)
        if isinstance(reason, BeyondPerson):
            return lacking

        def may_not_act_as(*, instance: str) -> wire.MayNotActAsProblem:
            fields = lacking.problem(instance=instance)
            assert isinstance(fields, PermissionRequiredProblem)
            return wire.MayNotActAsProblem(
                type="urn:blizzard:problem:may-not-act-as",
                title="Cannot act as this identity",
                detail=fields.detail,
                verb=fields.verb,
                area=fields.area,
                status=403,
                instance=instance,
            )

        return ProblemHTTPException(may_not_act_as)

    return ProblemHTTPException(people_only)


@router.post("/keys", status_code=201, **flag_guard("access-keys"))
@inject_sync
def create_key(
    body: wire.NewKey,
    actor: _Member,
    access: RequestAccess,
    service: FromDishka[KeyManagement],
    users: FromDishka[IReadUserRepository],
) -> wire.IssuedKey:
    requested = body.acts_as
    choice: ActsAs
    if isinstance(requested, wire.PersonKeyInput):
        project = requested.area.project_id
        choice = AsPerson(requested.role_id, TENANT if project is None else Project(ProjectId(project)))
    else:
        choice = AsIdentity(requested.identity_id)
    try:
        listing, token = service.create(
            tenant_of(actor), actor.principal(), body.name, choice, body.expires_in_days, body.replaces
        )
    except KeyMissing as exc:
        raise grant_refused(404, "Key or grant not found.") from exc
    except KeyRefused as exc:
        raise _refused(exc, access) from exc
    return wire.IssuedKey(key=_views(listing, users)[0], value=token.plaintext)


@router.get("/keys", **flag_guard("access-keys"))
@inject_sync
def list_keys(
    actor: _Member, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> list[wire.KeyView]:
    return _views(service.listing(tenant_of(actor), actor.user_id), users)


@router.get("/tenant/keys", **flag_guard("access-keys"))
@inject_sync
def tenant_keys(
    actor: _Manager, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> list[wire.KeyView]:
    return _views(service.listing(tenant_of(actor), None), users)


@router.get("/keys/self", **flag_guard("access-keys"))
@inject_sync
def presented_key(
    actor: _Key, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> wire.PresentedKey:
    tenant = tenant_of(actor)
    key = actor.principal().access_key()
    assert key is not None
    listing = service.listing(tenant, actor.user_id, key_id=key.key_id)
    return wire.PresentedKey(key=_views(listing, users)[0], tenant=tenant)


@router.delete("/keys/{key_id}", status_code=204, **flag_guard("access-keys"))
@inject_sync
def revoke_key(key_id: str, actor: _OwnerOrManager, service: FromDishka[KeyManagement]) -> Response:
    try:
        service.revoke(tenant_of(actor), actor.principal(), key_id)
    except KeyMissing as exc:
        raise grant_refused(404, "Key not found.") from exc
    return Response(status_code=204)
