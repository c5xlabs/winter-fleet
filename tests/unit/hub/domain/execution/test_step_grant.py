"""An acting visit gets only what its person and identity both hold at that start."""

from winter_fleet.auth_core import Permission, Role
from winter_fleet.hub.auth.permissions import ROLE_PERMISSIONS
from winter_fleet.hub.auth.reach import TENANT_VERBS, Project, Reach
from winter_fleet.hub.domain.accountability.start_check import Admitted, StepGrant
from winter_fleet.hub.domain.projects.model import ProjectId

_BLIZZARD = ProjectId("blizzard")
_CONTRIBUTOR = ROLE_PERMISSIONS[Role.CONTRIBUTOR]


def test_project_identity_narrows_its_admin_to_one_projects_contributor() -> None:
    person = Admitted("user", Reach(projects={_BLIZZARD: TENANT_VERBS}))
    identity = Reach(projects={_BLIZZARD: _CONTRIBUTOR})

    grant = StepGrant.as_identity(person, "bot", identity)

    assert grant.reach.verbs_in(Project(_BLIZZARD)) == _CONTRIBUTOR
    assert not grant.reach.covers(ProjectId("winter"))
    assert not grant.hub_permissions


def test_a_new_identity_verb_counts_only_from_a_start_where_the_person_holds_it_too() -> None:
    extra = Permission.CHUNK_CONTROL
    person = Admitted("user", Reach(projects={_BLIZZARD: _CONTRIBUTOR - {extra}}))
    identity = Reach(projects={_BLIZZARD: _CONTRIBUTOR})
    first = StepGrant.as_identity(person, "bot", identity)
    promoted = Admitted("user", Reach(tenant=frozenset({extra}), projects=person.reach.projects))
    second = StepGrant.as_identity(promoted, "bot", identity)

    assert not first.reach.allows(extra, Project(_BLIZZARD))
    assert second.reach.allows(extra, Project(_BLIZZARD))
