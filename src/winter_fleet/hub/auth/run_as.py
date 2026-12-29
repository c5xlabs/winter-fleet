"""Run-as rules over resolved holders. The caller resolves an identity in the work's tenant."""

from dataclasses import dataclass
from typing import Literal

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.reach import (
    EMPTY_REACH,
    TENANT,
    AutomationIdentity,
    Principal,
    Project,
    Reach,
    Tenant,
    reach_of,
)

type RunAs = Literal["builder", "person"] | AutomationIdentity


@domain_model
@dataclass(frozen=True)
class RunGrant:
    reach: Reach = EMPTY_REACH
    hub_permissions: frozenset[Permission] = frozenset()


@domain_model
@dataclass(frozen=True)
class MayNotRunAs:
    verb: Permission
    area: Tenant | Project | Literal["hub"]


def run_grant(run_as: RunAs, person: Principal) -> RunGrant:
    """The full grant, before any later loss of reach narrows it."""
    if run_as == "builder":
        return RunGrant()
    if run_as == "person":
        return RunGrant(person.reach, person.hub_permissions)
    return RunGrant(reach_of((run_as.grant,)))


def covers(by: Principal, grant: RunGrant) -> bool:
    return by.reach.includes(grant.reach) and grant.hub_permissions <= by.hub_permissions


def choice_refusal(by: Principal, run_as: RunAs, answers_to: Principal) -> MayNotRunAs | None:
    """Name the first missing verb, tenant first and then in project order."""
    grant = run_grant(run_as, answers_to)
    if covers(by, grant):
        return None
    for area in (TENANT, *(Project(p) for p in sorted(grant.reach.projects))):
        if missing := grant.reach.verbs_in(area) - by.reach.verbs_in(area):
            return MayNotRunAs(min(missing), area)
    return MayNotRunAs(min(grant.hub_permissions - by.hub_permissions), "hub")
