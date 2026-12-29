"""A run-as choice is bounded by its chooser, not clipped to the accountable person."""

from dataclasses import replace

from winter_fleet.auth_core import Role as Builtin
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS, PROJECT_VERBS, expand
from winter_fleet.hub.auth.reach import (
    EVERY_VERB,
    TENANT,
    Area,
    AutomationIdentity,
    Grant,
    Principal,
    Project,
    Reach,
    Role,
    Session,
)
from winter_fleet.hub.auth.run_as import MayNotRunAs, RunGrant, choice_refusal, covers, run_grant
from winter_fleet.hub.domain.projects.model import ProjectId

_PROJECT = ProjectId("blizzard")
_AREA = Project(_PROJECT)
_ADMIN = Role("admin", "Admin", "admin", EVERY_VERB.tenant, 1)
_PERSON = Principal("ada", Session(), None, Reach(expand(Builtin.CONTRIBUTOR)), frozenset())


def _bot(area: Area) -> AutomationIdentity:
    return AutomationIdentity("bot", "Bot", Grant("bot", area, _ADMIN))


def test_grants_keep_hub_permissions_only_when_running_as_the_administrator() -> None:
    admin = replace(_PERSON, hub_permissions=HUB_PERMISSIONS)
    assert run_grant("builder", admin) == RunGrant()
    assert run_grant("person", _PERSON) == RunGrant(_PERSON.reach)
    assert run_grant("person", admin) == RunGrant(admin.reach, HUB_PERMISSIONS)
    assert run_grant(_bot(TENANT), admin) == RunGrant(EVERY_VERB)
    assert not covers(_PERSON, run_grant("person", admin))
    assert choice_refusal(_PERSON, "person", admin) == MayNotRunAs(min(HUB_PERMISSIONS), "hub")


def test_choosing_admin_requires_its_verbs_in_the_granted_area() -> None:
    project_admin = replace(_PERSON, reach=Reach(expand(Builtin.GUEST), {_PROJECT: PROJECT_VERBS}))
    tenant_admin = replace(_PERSON, reach=EVERY_VERB)
    assert choice_refusal(tenant_admin, _bot(TENANT), _PERSON) is None
    assert choice_refusal(project_admin, _bot(_AREA), _PERSON) is None
    assert choice_refusal(project_admin, _bot(TENANT), _PERSON) == MayNotRunAs(
        min(EVERY_VERB.tenant - project_admin.reach.tenant), TENANT
    )
    assert choice_refusal(_PERSON, _bot(_AREA), _PERSON) == MayNotRunAs(
        min(PROJECT_VERBS - _PERSON.reach.tenant), _AREA
    )
