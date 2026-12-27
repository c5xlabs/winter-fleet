"""Whoever a runner's own pause or resume of a chunk is recorded for: the runner, and the person signed in to its page
when the runner names one.

The hub judges the named person by their grants as it holds them now, never by what the runner says of them."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import dto
from winter_fleet.hub.api import problems
from winter_fleet.hub.api.access import Access
from winter_fleet.hub.api.auth import RunnerPrincipal, require_runner_principal
from winter_fleet.hub.api.auth_session import Members, in_tenant
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.usernames import username_of, usernames
from winter_fleet.hub.auth.grants import IReadTenantGrants
from winter_fleet.hub.auth.memberships import IReadMembershipRepository
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.config import AUTH_MODE_NONE, HubConfig
from winter_fleet.hub.domain.accountability.model import RunnerActor
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.domain.projects.model import IReadProjectRepository
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire.chunk import FleetChunkPauseRequest


@dto
@dataclass(frozen=True)
class RunnerAct:
    """Whom a runner's own act is recorded for, and the named person's current username for the live update."""

    actor: RunnerActor
    shown_as: str | None = None


@inject_sync
def runner_controls_chunk(
    chunk_id: str,
    runner: Annotated[RunnerPrincipal, Depends(require_runner_principal)],
    config: FromDishka[HubConfig],
    records: FromDishka[IReadChunkRecordRepository],
    projects: FromDishka[IReadProjectRepository],
    users: FromDishka[IReadUserRepository | None],
    memberships: FromDishka[IReadMembershipRepository],
    grants: FromDishka[IReadTenantGrants],
    body: FleetChunkPauseRequest | None = None,
) -> RunnerAct:
    """The calling runner, acting on ``chunk_id`` for the person the body names: ``403`` when that person does not hold
    ``chunk:control`` in the chunk's project now, ``404`` for an unknown chunk. A body naming nobody, and any body
    while the hub offers no sign-in, leaves the act the runner's alone."""
    named = None if body is None else body.by_user_id
    if named is None or config.auth.mode == AUTH_MODE_NONE:
        return RunnerAct(RunnerActor(runner.runner_id, runner.runner_name))
    chunk = records.get(chunk_id)
    if chunk is None:
        raise ProblemHTTPException(partial(problems.chunk_not_found_problem, chunk_id))
    person = _person(named, runner.tenant_id, users, Members(memberships, grants))
    Access(person, projects).require_named(Permission.CHUNK_CONTROL, chunk.require_project())
    return RunnerAct(RunnerActor(runner.runner_id, runner.runner_name, person.user_id), shown_as=person.username)


def _person(user_id: str, tenant: TenantId, users: IReadUserRepository | None, members: Members) -> ResolvedIdentity:
    """``user_id`` as their grants in ``tenant`` stand now; one the hub does not know, or no member, reaches nothing."""
    people = {} if users is None else usernames(users, [user_id])
    held = members.grants_of_member(tenant, user_id) if user_id in people else None
    username = username_of(people, user_id)
    identity = ResolvedIdentity(
        user_id=user_id,
        username=username,
        display_name=username,
        tenant=None,
        role=None,
        permissions=frozenset(),
        hub_admin=False,
    )
    return in_tenant(identity, tenant, held or ())
