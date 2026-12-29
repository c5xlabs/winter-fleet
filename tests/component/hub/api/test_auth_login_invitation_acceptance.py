"""Accepting an invitation: a sign-in started from the link carries only the token's hash through the provider round
trip, and on the callback one identity unit of work admits the person — the user and identity link when new, the
membership the invitation grants unless they already hold one there, the ``accepted`` fact, and the session — then
lands them in the invited tenant. A provider that does not vouch for every address it reports, an account carrying no
invited address, and an invitation no longer live or naming nothing admit nobody, write nothing and land on the login
page naming why — the invitation stays live when only the address was wrong; a failure part way leaves nothing behind.
An identity the hub has not linked joins the account the invited address already names — the one holding it exactly,
else the one account holding it in another case; several holding it in other cases and none exactly name no one, which
an auth fact records, and the person resolves as a sign-in resolves them.
An invitation accepted or revoked between a reader's check and its write goes to whichever outcome was recorded first:
the acceptance that loses is refused as no longer usable, the revocation that loses answers 409. A person already
signed in who opens an invitation goes through the same check. An acceptance claims a configured, still-unclaimed
``auth.superuser`` only when the accepting identity vouches for the address — never on the account's stored email
alone."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
import sqlalchemy as sa
import structlog

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.invitation_reads import resolved_after_first_read
from tests.support.oauth_login_double import FakeOAuthProvider, state_from_redirect
from tests.support.reach_seeds import builtin_role, seed_role
from tests.support.scaffolding import (
    HubHarness,
    build_hub,
    close_tenant,
    default_tenant,
    hub_scoped,
    hub_store_connections,
    seed_invitation,
    seed_project,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.foundation.sign_in_refusal import SignInRefusal
from winter_fleet.hub.auth.errors import RepoErrorFactory
from winter_fleet.hub.auth.internal.identity_repository import IdentityRepository
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.invitations import InvitationToken, TenantInvitation
from winter_fleet.hub.auth.models import Identity, ProviderIdentity
from winter_fleet.hub.auth.service import AuthService
from winter_fleet.hub.store import schema
from winter_fleet.hub.tenancy import TenantClosed, TenantId

_WORK = "Ada.Work@Example.com"


def _ada(*, emails: tuple[str, ...] = ("ada@home.example", "ADA.WORK@example.com"), authoritative: bool = True):
    return ProviderIdentity(
        subject="4242",
        handle="ada",
        email=emails[0],
        email_verified=True,
        verified_emails=emails,
        emails_authoritative=authoritative,
    )


def _hub(tmp_path: Path, identity: ProviderIdentity) -> tuple[HubHarness, FakeOAuthProvider]:
    github = FakeOAuthProvider(name="github", type="github")
    github.codes["code"] = identity
    return build_hub(tmp_path, auth_mode="oauth", oauth_providers={"github": github}), github


def _sign_in(hub: HubHarness, token: str, *, session: str | None = None) -> httpx2.Response:
    if session is not None:
        hub.client.cookies.set("bz_session", session)
    authorize = hub.client.get(f"/api/auth/github/authorize?invite={token}", follow_redirects=False)
    state = state_from_redirect(authorize.headers["location"])
    return hub.client.get(f"/api/auth/github/callback?code=code&state={state}", follow_redirects=False)


@pytest.fixture
def access_hub(tmp_path: Path) -> HubHarness:
    github = FakeOAuthProvider(name="github", type="github")
    github.codes["code"] = _ada()
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True}).flags
    return build_hub(tmp_path, auth_mode="oauth", oauth_providers={"github": github}, flags=flags)


@pytest.fixture
def issuer(access_hub: HubHarness) -> dict[str, str]:
    admin = seed_user(access_hub, username="issuer", role=Role.ADMIN)
    return {"Authorization": f"Bearer {seed_session(access_hub, admin)}"}


def _issue(hub: HubHarness, issuer: dict[str, str], **grant: str) -> tuple[str, str]:
    issued = hub.client.post("/api/invitations", headers=issuer, json={"email": _WORK, **grant})
    assert issued.status_code == 201, issued.text
    body = issued.json()
    return f"/api/invitations/{body['invitation']['invitation_id']}", body["token"]


def _accept(hub: HubHarness, token: str) -> Any:
    hub.client.cookies.clear()
    landed = _sign_in(hub, token)
    assert urlsplit(landed.headers["location"]).path == "/invite/accepted"
    me = hub.client.get("/api/me")
    assert me.status_code == 200, me.text
    return me.json()


@pytest.mark.parametrize("legacy", [False, True], ids=["role-id", "builtin-only"])
def test_expired_invitation_can_be_revoked_after_role_removal(
    access_hub: HubHarness, issuer: dict[str, str], legacy: bool
) -> None:
    hub = access_hub
    if legacy:
        role = builtin_role(hub, Role.CONTRIBUTOR)
        invitation_id, _ = seed_invitation(hub.engine, hub.tenant, _WORK, Role.CONTRIBUTOR, at=hub.clock.now())
        path = f"/api/invitations/{invitation_id}"
    else:
        role = seed_role(hub, [Permission.FLEET_VIEW])
        path, _ = _issue(hub, issuer, role_id=role)
    assert hub.client.delete(f"/api/roles/{role}", headers=issuer).status_code == 409
    hub.clock.advance(timedelta(days=8))
    admin = seed_user(hub, username="later", role=Role.ADMIN)
    issuer = {"Authorization": f"Bearer {seed_session(hub, admin)}"}
    assert hub.client.delete(f"/api/roles/{role}", headers=issuer).status_code == 204
    revoked = hub.client.post(f"{path}/revocations", headers=issuer)
    assert revoked.status_code == 201, revoked.text
    assert revoked.json()["state"] == "revoked"
    assert hub.client.post(f"{path}/revocations", headers=issuer).status_code == 409


def test_moved_invitation_admits_with_replacement_after_source_deletion(
    access_hub: HubHarness, issuer: dict[str, str]
) -> None:
    hub = access_hub
    winter = seed_project(hub.engine, "winter")
    source = seed_role(hub, [Permission.FLEET_VIEW])
    target = builtin_role(hub, Role.CONTRIBUTOR)
    _, token = _issue(hub, issuer, role_id=source, project_id=winter)
    hub.clock.advance(timedelta(seconds=1))
    path = f"/api/roles/{source}"
    moved = hub.client.post(f"{path}/moves", headers=issuer, json={"to_role_id": target})
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"]["invitations"] == 1
    assert hub.client.delete(path, headers=issuer).status_code == 204
    [grant] = _accept(hub, token)["grants"]
    assert (grant["area"]["project_id"], grant["role"]["role_id"]) == (winter, target)


def test_the_original_link_grants_only_the_edited_role_in_its_project(
    access_hub: HubHarness, issuer: dict[str, str]
) -> None:
    hub = access_hub
    winter = seed_project(hub.engine, "winter")
    role_id = seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])
    path, token = _issue(hub, issuer, role="guest", project_id=winter)

    edited = hub.client.patch(path, headers=issuer, json={"role_id": role_id})
    assert edited.status_code == 200, edited.text
    assert token not in edited.text
    [view] = hub.client.get("/api/invitations", headers=issuer).json()["invitations"]
    assert (view["role_id"], view["project_id"], view["role"]) == (role_id, winter, "pending")
    [stored] = _rows(hub, schema.invitations)
    assert stored.role == "guest"

    me = _accept(hub, token)
    assert me["role"] == "pending"
    [grant] = me["grants"]
    assert (grant["area"]["project_id"], grant["role"]["role_id"]) == (winter, role_id)
    assert me["reach"]["tenant"] == []
    assert Permission.CHUNK_CONTROL in me["reach"]["projects"][winter]
    projects = hub.client.get("/api/projects").json()["projects"]
    assert [project["slug"] for project in projects] == ["winter"]
    hub.client.cookies.clear()
    refused = hub.client.patch(path, headers=issuer, json={"role_id": builtin_role(hub, Role.ADMIN)})
    assert refused.status_code == 409, refused.text


@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_a_settled_invitation_cannot_change_role(access_hub: HubHarness, issuer: dict[str, str], state: str) -> None:
    hub = access_hub
    path, _ = _issue(hub, issuer, role="guest")
    if state == "revoked":
        assert hub.client.post(f"{path}/revocations", headers=issuer).status_code == 201
    else:
        hub.clock.advance(timedelta(days=8))
        admin = seed_user(hub, username="later", role=Role.ADMIN)
        issuer = {"Authorization": f"Bearer {seed_session(hub, admin)}"}

    refused = hub.client.patch(path, headers=issuer, json={"role_id": builtin_role(hub, Role.ADMIN)})

    assert refused.status_code == 409, refused.text
    [view] = hub.client.get("/api/invitations", headers=issuer).json()["invitations"]
    assert (view["state"], view["role"]) == (state, "guest")


@pytest.mark.parametrize("role", [Role.GUEST, Role.ADMIN])
def test_a_project_invitation_keeps_the_members_tenant_reach(
    access_hub: HubHarness, issuer: dict[str, str], role: Role
) -> None:
    hub = access_hub
    winter = seed_project(hub.engine, "winter")
    member = seed_user(hub, username="ada", email=_WORK.lower(), role=role)
    headers = {"Authorization": f"Bearer {seed_session(hub, member)}"}
    before = hub.client.get("/api/me", headers=headers).json()
    _, token = _issue(hub, issuer, role_id=builtin_role(hub, Role.CONTRIBUTOR), project_id=winter)

    me = _accept(hub, token)

    assert (me["user_id"], me["role"]) == (member.user_id, role.value)
    assert me["reach"]["tenant"] == before["reach"]["tenant"]
    if role is Role.GUEST:
        assert Permission.FLEET_VIEW in me["reach"]["tenant"]
        assert Permission.CHUNK_CONTROL not in me["reach"]["tenant"]
        assert set(me["reach"]["projects"]) == {winter}
        assert Permission.CHUNK_CONTROL in me["reach"]["projects"][winter]


def test_a_defined_role_can_be_invited_across_the_tenant(access_hub: HubHarness, issuer: dict[str, str]) -> None:
    hub = access_hub
    role_id = seed_role(hub, [Permission.FLEET_VIEW])
    _, token = _issue(hub, issuer, role_id=role_id)

    me = _accept(hub, token)

    [grant] = me["grants"]
    assert (grant["area"]["kind"], grant["role"]["role_id"]) == ("tenant", role_id)
    assert me["reach"]["tenant"] == [Permission.FLEET_VIEW]


@pytest.mark.parametrize("initial", [Role.ADMIN, Role.GUEST])
def test_contributor_replaces_only_a_weaker_project_grant(
    access_hub: HubHarness, issuer: dict[str, str], initial: Role
) -> None:
    hub = access_hub
    winter = seed_project(hub.engine, "winter")
    _, first = _issue(hub, issuer, role=initial.value, project_id=winter)
    before = _accept(hub, first)
    hub.client.cookies.clear()
    _, second = _issue(hub, issuer, role="contributor", project_id=winter)

    after = _accept(hub, second)

    [grant] = after["grants"]
    expected = Role.ADMIN if initial is Role.ADMIN else Role.CONTRIBUTOR
    assert (grant["area"]["project_id"], grant["role"]["role_id"]) == (winter, builtin_role(hub, expected))
    if initial is Role.ADMIN:
        assert after["reach"] == before["reach"]


def test_accepting_an_incomparable_project_role_keeps_the_original_grant(
    access_hub: HubHarness, issuer: dict[str, str]
) -> None:
    hub = access_hub
    winter = seed_project(hub.engine, "winter")
    control = seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_CONTROL])
    ingest = seed_role(hub, [Permission.FLEET_VIEW, Permission.CHUNK_INGEST])
    _, first = _issue(hub, issuer, role_id=control, project_id=winter)
    before = _accept(hub, first)
    hub.client.cookies.clear()
    _, second = _issue(hub, issuer, role_id=ingest, project_id=winter)

    after = _accept(hub, second)

    [grant] = after["grants"]
    assert (grant["area"]["project_id"], grant["role"]["role_id"]) == (winter, control)
    assert after["reach"] == before["reach"]


def _me(hub: HubHarness, session: str) -> Any:
    """``/api/me`` as the holder of ``session``, the cookie set on the client rather than per request."""
    hub.client.cookies.set("bz_session", session)
    return hub.client.get("/api/me")


def _refused(landed: httpx2.Response, refusal: SignInRefusal) -> None:
    """``landed`` is a refused sign-in: the login page naming ``refusal``, and no session handed out."""
    assert landed.status_code == 302, landed.text
    location = urlsplit(landed.headers["location"])
    assert (location.path, parse_qs(location.query)) == ("/login", {"refusal": [refusal.value]})
    assert "bz_session" not in landed.cookies


def _rows(hub: HubHarness, table: sa.Table) -> list[sa.Row[Any]]:
    with hub.engine.connect() as conn:
        return list(conn.execute(hub_scoped(sa.select(table))).all())


def _written(hub: HubHarness) -> dict[str, int]:
    tables = (schema.users, schema.identities, schema.sessions, schema.membership_facts, schema.invitation_facts)
    return {table.name: len(_rows(hub, table)) for table in tables}


def test_the_sign_in_carries_only_the_tokens_hash_through_the_round_trip(tmp_path: Path) -> None:
    hub, _github = _hub(tmp_path, _ada())

    hub.client.get("/api/auth/github/authorize?invite=plain-token", follow_redirects=False)

    [entry] = _rows(hub, schema.auth_state)
    assert entry.invitation_token_hash == InvitationToken("plain-token").hash
    assert "plain-token" not in {str(value) for value in entry}


def test_a_new_person_lands_in_the_invited_tenant_with_the_invited_role(tmp_path: Path) -> None:
    hub, _github = _hub(tmp_path, _ada())
    other = hub.add_tenant("other")
    invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.CONTRIBUTOR)

    landed = _sign_in(hub, token)

    assert landed.status_code == 302, landed.text
    location = urlsplit(landed.headers["location"])
    assert location.path == "/invite/accepted"
    assert parse_qs(location.query) == {"tenant": [other.tenant]}
    [user] = _rows(hub, schema.users)
    assert (user.username, user.email) == ("ada", "ada@home.example")
    [link] = _rows(hub, schema.identities)
    assert (link.provider_name, link.subject, link.user_id) == ("github", "4242", user.id)
    [membership] = _rows(hub, schema.membership_facts)
    assert (membership.tenant_id, membership.user_id, membership.role, membership.set_by) == (
        other.tenant,
        user.id,
        "contributor",
        invitation_id,
    )
    [grant] = _rows(hub, schema.grant_facts)
    contributor = next(
        r.role_id for r in _rows(hub, schema.roles) if (r.tenant_id, r.builtin) == (other.tenant, "contributor")
    )
    assert (grant.tenant_id, grant.holder_id, grant.project_id, grant.role_id, grant.set_by) == (
        other.tenant,
        user.id,
        None,
        contributor,
        invitation_id,
    )
    [fact] = _rows(hub, schema.invitation_facts)
    assert (fact.tenant_id, fact.invitation_id, fact.kind, fact.actor_user_id) == (
        other.tenant,
        invitation_id,
        "accepted",
        user.id,
    )
    me = _me(hub, landed.cookies["bz_session"])
    assert me.status_code == 200, me.text
    assert me.json()["username"] == "ada"


def test_an_existing_member_records_the_acceptance_and_keeps_their_role(tmp_path: Path) -> None:
    hub, _github = _hub(tmp_path, _ada(emails=("ada@example.com",)))
    member = seed_user(hub, username="ada", role=Role.ADMIN, email="ada@example.com")
    tenant = default_tenant(hub.engine)
    invitation_id, token = seed_invitation(hub.engine, tenant, "ada@example.com", Role.GUEST)
    memberships_before = _rows(hub, schema.membership_facts)

    landed = _sign_in(hub, token)

    assert landed.status_code == 302, landed.text
    assert parse_qs(urlsplit(landed.headers["location"]).query) == {"tenant": [tenant]}
    assert _rows(hub, schema.membership_facts) == memberships_before
    assert hub.resolve_hub(MembershipRepository).role_in(tenant, member.user_id) is Role.ADMIN
    [fact] = _rows(hub, schema.invitation_facts)
    assert (fact.invitation_id, fact.kind, fact.actor_user_id) == (invitation_id, "accepted", member.user_id)


@pytest.mark.parametrize("stored", ["ada.work@example.com", "ADA.WORK@EXAMPLE.COM"])
def test_an_unlinked_identity_joins_the_account_holding_the_invited_address_in_any_case(
    tmp_path: Path, stored: str
) -> None:
    hub, _github = _hub(tmp_path, _ada(emails=(_WORK,)))
    member = seed_user(hub, username="ada", role=Role.CONTRIBUTOR, email=stored)
    other = hub.add_tenant("other")
    invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)

    landed = _sign_in(hub, token)

    assert parse_qs(urlsplit(landed.headers["location"]).query) == {"tenant": [other.tenant]}
    assert [user.id for user in _rows(hub, schema.users)] == [member.user_id]
    [link] = _rows(hub, schema.identities)
    assert (link.provider_name, link.subject, link.user_id) == ("github", "4242", member.user_id)
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, member.user_id) is Role.GUEST
    assert hub.resolve_hub(MembershipRepository).role_in(default_tenant(hub.engine), member.user_id) is Role.CONTRIBUTOR
    [fact] = _rows(hub, schema.invitation_facts)
    assert (fact.invitation_id, fact.actor_user_id) == (invitation_id, member.user_id)


def test_the_account_holding_the_invited_address_exactly_wins_over_one_holding_it_in_another_case(
    tmp_path: Path,
) -> None:
    hub, _github = _hub(tmp_path, _ada())
    other_case = seed_user(hub, username="ada-old", role=Role.CONTRIBUTOR, email=_WORK)
    exact = seed_user(hub, username="ada", role=Role.CONTRIBUTOR, email=_WORK.lower())
    other = hub.add_tenant("other")
    _invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)

    _sign_in(hub, token)

    assert len(_rows(hub, schema.users)) == 2
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, exact.user_id) is Role.GUEST
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, other_case.user_id) is None


def test_several_accounts_holding_the_invited_address_in_other_cases_name_no_one_and_are_recorded(
    tmp_path: Path,
) -> None:
    hub, _github = _hub(tmp_path, _ada())
    holders = [
        seed_user(hub, username=f"ada-{n}", role=Role.CONTRIBUTOR, email=email)
        for n, email in enumerate((_WORK, _WORK.upper()))
    ]
    other = hub.add_tenant("other")
    invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)

    landed = _sign_in(hub, token)

    assert parse_qs(urlsplit(landed.headers["location"]).query) == {"tenant": [other.tenant]}
    [minted] = [user for user in _rows(hub, schema.users) if user.id not in {h.user_id for h in holders}]
    assert (minted.username, minted.email) == ("ada", "ada@home.example")
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, minted.id) is Role.GUEST
    assert all(hub.resolve_hub(MembershipRepository).role_in(other.tenant, h.user_id) is None for h in holders)
    [ambiguous] = [fact for fact in _rows(hub, schema.auth_facts) if fact.kind == "invitation_address_ambiguous"]
    assert (ambiguous.actor, ambiguous.subject) == (invitation_id, _WORK.lower())


@pytest.mark.parametrize(
    "identity",
    [
        pytest.param(_ada(authoritative=False), id="provider-not-authoritative"),
        pytest.param(_ada(emails=("ada@home.example",)), id="no-invited-address"),
    ],
)
def test_an_identity_the_invitation_does_not_admit_writes_nothing_and_leaves_it_live(
    tmp_path: Path, identity: ProviderIdentity
) -> None:
    hub, github = _hub(tmp_path, identity)
    tenant = default_tenant(hub.engine)
    _invitation_id, token = seed_invitation(hub.engine, tenant, _WORK, Role.GUEST)
    before = _written(hub)

    _refused(_sign_in(hub, token), SignInRefusal.INVITATION_EMAIL_MISMATCH)

    assert _written(hub) == before
    github.codes["code"] = _ada()
    landed = _sign_in(hub, token)
    assert urlsplit(landed.headers["location"]).path == "/invite/accepted"


def _expired(hub: HubHarness, tenant: TenantId) -> str:
    _invitation_id, token = seed_invitation(
        hub.engine, tenant, _WORK, Role.GUEST, at=hub.clock.now() - timedelta(days=8), lifetime=timedelta(days=7)
    )
    return token


def _revoked(hub: HubHarness, tenant: TenantId) -> str:
    invitation_id, token = seed_invitation(hub.engine, tenant, _WORK, Role.GUEST)
    with hub.engine.begin() as conn:
        conn.execute(
            hub_scoped(
                sa.insert(schema.invitation_facts).values(
                    tenant_id=tenant,
                    invitation_id=invitation_id,
                    kind="revoked",
                    actor_user_id="usr_admin",
                    recorded_at=hub.clock.now(),
                )
            )
        )
    return token


def _used(hub: HubHarness, tenant: TenantId) -> str:
    _invitation_id, token = seed_invitation(hub.engine, tenant, _WORK, Role.GUEST)
    assert urlsplit(_sign_in(hub, token).headers["location"]).path == "/invite/accepted"
    return token


def _names_nothing(_hub: HubHarness, _tenant: TenantId) -> str:
    return "no-such-token"


def _closed(hub: HubHarness, tenant: TenantId) -> str:
    other = hub.add_tenant("other")
    _invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)
    close_tenant(hub.engine, other.tenant)
    return token


@pytest.mark.parametrize(
    "invitation",
    [
        pytest.param(_expired, id="expired"),
        pytest.param(_revoked, id="revoked"),
        pytest.param(_used, id="already-used"),
        pytest.param(_closed, id="tenant-closed"),
        pytest.param(_names_nothing, id="names-nothing"),
    ],
)
def test_an_invitation_no_longer_usable_writes_nothing(tmp_path: Path, invitation: Any) -> None:
    hub, _github = _hub(tmp_path, _ada())
    token = invitation(hub, default_tenant(hub.engine))
    before = _written(hub)

    _refused(_sign_in(hub, token), SignInRefusal.INVITATION_UNUSABLE)

    assert _written(hub) == before


@pytest.mark.parametrize(
    ("target", "held_by_the_linked_account", "claims"),
    [
        pytest.param("ada@home.example", False, True, id="the-identitys-primary-address"),
        pytest.param("ADA.WORK@example.com", False, True, id="another-address-the-provider-verifies"),
        pytest.param("root@example.com", True, False, id="only-the-accounts-stored-email"),
    ],
)
def test_an_acceptance_claims_the_superuser_only_through_an_identity_vouching_for_it(
    tmp_path: Path, target: str, held_by_the_linked_account: bool, claims: bool
) -> None:
    hub, _github = _hub(tmp_path, _ada())
    if held_by_the_linked_account:
        holder = seed_user(hub, username="ada", role=Role.CONTRIBUTOR, email=target)
        IdentityRepository(hub_store_connections(hub.engine), RepoErrorFactory(structlog.get_logger("test"))).link(
            Identity("github", "4242", holder.user_id, "ada", hub.clock.now())
        )
    hub.resolve_hub(AuthService).record_superuser_bootstrap(email=target, claimed_user_id=None)
    other = hub.add_tenant("other")
    _invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)

    landed = _sign_in(hub, token)

    assert parse_qs(urlsplit(landed.headers["location"]).query) == {"tenant": [other.tenant]}
    me = _me(hub, landed.cookies["bz_session"])
    assert me.status_code == 200, me.text
    assert (me.json()["username"], me.json()["hub_admin"]) == ("ada", claims)
    [bootstrap] = _rows(hub, schema.superuser_bootstrap)
    assert (bootstrap.claimed_user_id is not None) is claims


def test_a_signed_in_person_is_admitted_into_one_more_tenant_when_their_account_carries_the_address(
    tmp_path: Path,
) -> None:
    hub, _github = _hub(tmp_path, _ada())
    member = seed_user(hub, username="ada", role=Role.CONTRIBUTOR, email="ada@home.example")
    session, _ = hub.resolve_hub(AuthService).mint_session(member)
    other = hub.add_tenant("other")
    _invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)

    landed = _sign_in(hub, token, session=session)

    assert parse_qs(urlsplit(landed.headers["location"]).query) == {"tenant": [other.tenant]}
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, member.user_id) is Role.GUEST
    assert hub.resolve_hub(MembershipRepository).role_in(default_tenant(hub.engine), member.user_id) is Role.CONTRIBUTOR


def test_a_signed_in_person_whose_account_lacks_the_address_is_refused_and_keeps_their_session(
    tmp_path: Path,
) -> None:
    hub, _github = _hub(tmp_path, _ada(emails=("ada@home.example",)))
    member = seed_user(hub, username="ada", role=Role.CONTRIBUTOR, email="ada@home.example")
    session, _ = hub.resolve_hub(AuthService).mint_session(member)
    other = hub.add_tenant("other")
    _invitation_id, token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)
    before = _written(hub)

    _refused(_sign_in(hub, token, session=session), SignInRefusal.INVITATION_EMAIL_MISMATCH)

    assert _written(hub) == before
    assert hub.resolve_hub(MembershipRepository).role_in(other.tenant, member.user_id) is None
    me = _me(hub, session)
    assert me.status_code == 200, me.text


def test_an_invitation_is_accepted_at_most_once(tmp_path: Path) -> None:
    hub, _github = _hub(tmp_path, _ada())
    tenant = default_tenant(hub.engine)
    invitation_id, _token = seed_invitation(hub.engine, tenant, _WORK, Role.GUEST)
    invitation = TenantInvitation(tenant, invitation_id)
    assert (
        hub.resolve_hub(AuthService).accept_invitation(_ada(), provider_name="github", invitation=invitation)
        is not None
    )
    after_first = _written(hub)

    again = hub.resolve_hub(AuthService).accept_invitation(_ada(), provider_name="github", invitation=invitation)

    assert again is SignInRefusal.INVITATION_UNUSABLE
    assert _written(hub) == after_first


def test_a_revocation_that_loses_to_an_acceptance_answers_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, _github = _hub(tmp_path, _ada())
    tenant = default_tenant(hub.engine)
    admin = {"Cookie": f"bz_session={seed_session(hub, seed_user(hub, username='admin', role=Role.ADMIN))}"}
    invitation_id, token = seed_invitation(hub.engine, tenant, _WORK, Role.GUEST)

    def accepted() -> None:
        assert urlsplit(_sign_in(hub, token).headers["location"]).path == "/invite/accepted"

    resolved_after_first_read(monkeypatch, accepted)

    revoked = hub.client.post(f"/api/invitations/{invitation_id}/revocations", headers=admin)

    assert revoked.status_code == 409, revoked.text
    assert revoked.json()["detail"] == f"invitation {invitation_id} was already accepted"
    assert [row.kind for row in _rows(hub, schema.invitation_facts)] == ["accepted"]


def test_an_acceptance_that_loses_to_a_revocation_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, _github = _hub(tmp_path, _ada())
    token = _revoked(hub, default_tenant(hub.engine))
    before = _written(hub)
    read_live: list[bool] = []
    resolved_after_first_read(monkeypatch, lambda: read_live.append(True))

    _refused(_sign_in(hub, token), SignInRefusal.INVITATION_UNUSABLE)

    assert read_live == [True]
    assert _written(hub) == before
    assert [row.kind for row in _rows(hub, schema.invitation_facts)] == ["revoked"]


def test_a_failure_part_way_leaves_nothing_behind(tmp_path: Path) -> None:
    hub, _github = _hub(tmp_path, _ada())
    other = hub.add_tenant("other")
    invitation_id, _token = seed_invitation(hub.engine, other.tenant, _WORK, Role.GUEST)
    close_tenant(hub.engine, other.tenant)
    before = _written(hub)

    with pytest.raises(TenantClosed):
        hub.resolve_hub(AuthService).accept_invitation(
            _ada(), provider_name="github", invitation=TenantInvitation(other.tenant, invitation_id)
        )

    assert _written(hub) == before
