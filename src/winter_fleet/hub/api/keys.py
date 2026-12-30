"""Create, inspect and revoke tenant access keys."""

from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Query, Response

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.access import RequestAccess, gate, key_itself, member, people_only
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.members import tenant_of
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.usernames import username_of, usernames
from winter_fleet.hub.auth.automation import IdentityDirectory
from winter_fleet.hub.auth.key_management import (
    KeyActorMissing,
    KeyListing,
    KeyManagement,
    KeyMissing,
    KeyRefused,
    key_state,
)
from winter_fleet.hub.auth.keys import (
    ActsAs,
    AsIdentity,
    AsPerson,
    BeyondPerson,
    LifetimeTooLong,
    MayNotActAs,
    NameTaken,
)
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import TENANT, Area, Project
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.domain.accountability.people import SignInMode
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.wire import keys as wire
from winter_fleet.wire.access import GrantAreaRef
from winter_fleet.wire.act import PersonRef
from winter_fleet.wire.auth import PermissionRequiredProblem
from winter_fleet.wire.me import RoleRef


@inject_sync
def signed_in(mode: FromDishka[SignInMode]) -> None:
    def disabled(*, instance: str) -> wire.SignInDisabledProblem:
        return wire.SignInDisabledProblem(
            type="urn:blizzard:problem:sign-in-disabled",
            title="Sign-in disabled",
            detail="Access keys require sign-in.",
            status=409,
            instance=instance,
        )

    if not mode.on:
        raise ProblemHTTPException(disabled, headers={"Cache-Control": "no-store"})


router = APIRouter(prefix="/api", tags=["keys"], **flag_guard("access-keys"))
router.dependencies.extend([Depends(signed_in), Depends(reject_runner_principal), Depends(tenant_bound)])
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


def key_views(listing: KeyListing, users: IReadUserRepository) -> list[wire.KeyView]:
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


@router.get("/keys/choices")
@inject_sync
def key_choices(actor: _Member, service: FromDishka[KeyManagement]) -> wire.KeyChoices:
    choices = service.choices(tenant_of(actor), actor.principal())
    directory = choices.directory
    return wire.KeyChoices(
        roles=[
            wire.KeyRoleChoice(role=_role(role, directory), areas=[_area(area, directory) for area in areas])
            for role, areas in choices.roles.items()
        ],
        identities=[_identity(identity, directory) for identity in choices.identities],
        longest_days=choices.longest_days,
        default_days=choices.default_days,
    )


def key_refused(exc: KeyRefused, access: RequestAccess | None = None) -> ProblemHTTPException:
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
        lacking = (
            access.lacking(exc.missing)
            if access
            else ProblemHTTPException(
                partial(
                    problems.permission_required_problem,
                    exc.missing.verb,
                    "project" if isinstance(exc.missing.area, Project) else "tenant",
                )
            )
        )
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


def key_choice(requested: wire.PersonKeyInput | wire.IdentityKeyInput) -> ActsAs:
    if isinstance(requested, wire.PersonKeyInput):
        project = requested.area.project_id
        return AsPerson(requested.role_id, TENANT if project is None else Project(ProjectId(project)))
    return AsIdentity(requested.identity_id)


@router.post("/keys", status_code=201)
@inject_sync
def create_key(
    body: wire.NewKey,
    actor: _Member,
    access: RequestAccess,
    service: FromDishka[KeyManagement],
    users: FromDishka[IReadUserRepository],
) -> wire.IssuedKey:
    choice = key_choice(body.acts_as)
    try:
        listing, token = service.create(
            tenant_of(actor), actor.principal(), body.name, choice, body.expires_in_days, body.replaces
        )
    except KeyMissing as exc:
        raise grant_refused(404, "Key or grant not found.", missing_actor=isinstance(exc, KeyActorMissing)) from exc
    except KeyRefused as exc:
        raise key_refused(exc, access) from exc
    return wire.IssuedKey(key=key_views(listing, users)[0], value=token.plaintext)


@router.get("/keys")
@inject_sync
def list_keys(
    actor: _Member, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> list[wire.KeyView]:
    return key_views(service.listing(tenant_of(actor), actor.user_id), users)


@router.get("/tenant/keys")
@inject_sync
def tenant_keys(
    actor: _Manager, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> list[wire.KeyView]:
    return key_views(service.listing(tenant_of(actor), None), users)


@router.get("/keys/self")
@inject_sync
def presented_key(
    actor: _Key, service: FromDishka[KeyManagement], users: FromDishka[IReadUserRepository]
) -> wire.PresentedKey:
    tenant = tenant_of(actor)
    key = actor.principal().access_key()
    assert key is not None
    listing = service.listing(tenant, actor.user_id, key_id=key.key_id)
    return wire.PresentedKey(key=key_views(listing, users)[0], tenant=tenant)


@router.delete("/keys/{key_id}", status_code=204)
@inject_sync
def revoke_key(
    key_id: str,
    actor: _OwnerOrManager,
    service: FromDishka[KeyManagement],
    named_key_id: Annotated[
        str | None,
        Query(description="Revoke this unique live personal key named by the path only if no key has the path ID."),
    ] = None,
) -> Response:
    try:
        service.revoke(tenant_of(actor), actor.principal(), key_id, named_key_id=named_key_id)
    except KeyMissing as exc:
        raise grant_refused(404, "Key not found.") from exc
    return Response(status_code=204)
