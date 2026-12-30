"""The operator's verb table matches the hub catalogue and initial role grants (unit tier)."""

from tests.support.repo_files import repo_root
from winter_fleet.auth_core import Role
from winter_fleet.hub.auth.grants import BUILTIN_ROLE_VERBS
from winter_fleet.hub.auth.permissions import VERB_HELP, held_in
from winter_fleet.hub.auth.reach import TENANT_VERBS


def test_tenant_verbs_and_builtin_roles() -> None:
    page = (repo_root() / "docs/deployment/tenants.md").read_text(encoding="utf-8")
    section = page.split("### Tenant verbs and built-in roles\n", 1)[1].split("\n#", 1)[0]
    header, _, *rows = [
        [cell.strip() for cell in line.strip("|").split("|")] for line in section.splitlines() if line.startswith("|")
    ]
    assert header == ["Verb", "Area", "Action", *(f"`{role.value}`" for role in BUILTIN_ROLE_VERBS)]
    # Admin has no stored list: it includes even newly introduced tenant verbs.
    bundles = {**BUILTIN_ROLE_VERBS, Role.ADMIN: TENANT_VERBS}
    expected = [
        [
            f"`{verb.value}`",
            held_in(verb),
            VERB_HELP[verb],
            *("yes" if verb in verbs else "no" for verbs in bundles.values()),
        ]
        for verb in TENANT_VERBS
    ]
    assert sorted(rows) == sorted(expected)
