"""Operator work crosses the sign-in boundary once, on OAuth boot or the first admin grant."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import Insert, event

from tests.support.config_inputs import build_hosted_hub_app, init_hub
from tests.support.scaffolding import build_hub, default_tenant, hub_scoped, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.foundation.store.engine import create_engine_from_url
from winter_fleet.hub.auth.identity_transaction import IIdentityTransactions
from winter_fleet.hub.auth.invitations import InvitationService, TenantInvitation
from winter_fleet.hub.auth.memberships import MembershipFact, TenantMembers, record_membership
from winter_fleet.hub.auth.models import ProviderIdentity
from winter_fleet.hub.auth.permissions import HUB_PERMISSIONS
from winter_fleet.hub.auth.reach import EMPTY_REACH, Principal, Session
from winter_fleet.hub.auth.service import AuthService, InvitationAccepted, principal
from winter_fleet.hub.auth.wiring import adopt_operator_work
from winter_fleet.hub.config import AUTH_MODE_OAUTH, AuthConfig
from winter_fleet.hub.domain.tenancy.administration import TenantAdministration
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.tenancy import StoreScope, TenantId

_AT = datetime(2026, 1, 1, tzinfo=UTC)


def _waiting(conn: sa.Connection, tenant: TenantId) -> None:
    for kind in ("chunk", "cadence"):
        conn.execute(
            hub_scoped(
                sa.insert(s.accountable_facts).values(
                    tenant_id=tenant,
                    subject_kind=kind,
                    subject_id="same",
                    user_id="operator",
                    cause="created",
                    set_at=_AT,
                )
            )
        )


def _history(engine: sa.Engine, tenant: TenantId) -> list[tuple[str, str, str]]:
    c = s.accountable_facts.c
    with engine.connect() as conn:
        return [
            (r.subject_kind, r.user_id, r.cause)
            for r in conn.execute(
                hub_scoped(sa.select(c.subject_kind, c.user_id, c.cause).where(c.tenant_id == tenant).order_by(c.id))
            )
        ]


def test_only_oauth_boot_adopts_once_by_role_then_unbroken_tenure_then_id(tmp_path: Path) -> None:
    config = init_hub(tmp_path / "hub")
    engine = create_engine_from_url(config.db_url)
    tenant = default_tenant(engine)
    with engine.begin() as conn:
        _waiting(conn, tenant)
        for user, history in {
            "a": [(0, "admin"), (1, None), (5, "admin")],
            "b": [(2, "guest"), (6, "admin")],
            "c": [(2, "admin")],
            "d": [(0, "contributor")],
            "e": [(0, "admin"), (4, None)],
        }.items():
            conn.execute(sa.insert(s.users).values(id=user, username=user, display_name=user, created_at=_AT))
            for day, role in history:
                conn.execute(
                    sa.insert(s.membership_facts).values(
                        tenant_id=tenant, user_id=user, role=role, set_at=_AT + timedelta(days=day), set_by="bootstrap"
                    )
                )
    build_hosted_hub_app(replace(config, auth=AuthConfig(mode="none")))
    before = _history(engine, tenant)
    assert len(before) == 2
    oauth = replace(config, auth=AuthConfig(mode=AUTH_MODE_OAUTH))
    for _ in range(2):
        build_hosted_hub_app(oauth)
        assert sorted(_history(engine, tenant)) == sorted(
            [*before, ("chunk", "b", "carried-over"), ("cadence", "b", "carried-over")]
        )


@pytest.mark.parametrize("path", ["change", "invite", "claim", "create"])
def test_first_admin_adopts_waiting_work(tmp_path: Path, path: str) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)
    tenant = default_tenant(hub.engine)
    auth = hub.resolve_hub(AuthService)
    identity = ProviderIdentity(
        subject="gh-ivy",
        handle="ivy",
        email="ivy@example.com",
        email_verified=True,
        verified_emails=("ivy@example.com",),
        emails_authoritative=True,
    )
    if path == "create":
        # Seed work at founding, before the new tenant's first membership exists.
        @event.listens_for(hub.engine, "after_execute")
        def founding(conn: sa.Connection, statement: Any, *args: Any) -> None:
            if isinstance(statement, Insert) and statement.table is s.tenants:
                new = conn.execute(sa.select(s.tenants.c.tenant_id).where(s.tenants.c.name == "acme")).scalar_one()
                _waiting(conn, TenantId(new))
    else:
        with hub.engine.begin() as conn:
            _waiting(conn, tenant)
        adopt_operator_work(hub.resolve_hub(IIdentityTransactions), tenant, at=hub.clock.now())
        assert len(_history(hub.engine, tenant)) == 2
    if path == "change":
        actor = seed_user(hub, username="ada", role=Role.PENDING)
        person = seed_user(hub, username="ivy", role=Role.PENDING)
        members = hub.resolve_hub(TenantMembers)
        members.change(
            actor=principal(actor, tenant=tenant, role=None, hub_admin=True),
            subject=members.member(person, tenant=tenant),
            to_role=Role.ADMIN,
        )
    elif path == "invite":
        issued = hub.resolve(tenant, InvitationService).issue(
            email="ivy@example.com",
            role=Role.ADMIN,
            lifetime_days=7,
            actor=Principal("usr_creator", Session(), None, EMPTY_REACH, HUB_PERMISSIONS),
        )
        result = auth.accept_invitation(
            identity,
            provider_name="github",
            invitation=TenantInvitation(tenant, issued.record.invitation.invitation_id),
        )
        assert isinstance(result, InvitationAccepted)
        person = result.user
    elif path == "claim":
        auth.record_superuser_bootstrap(email="ivy@example.com", claimed_user_id=None)
        person = auth.link_or_mint(identity, provider_name="github")
        assert person is not None
    else:
        person = seed_user(hub, username="ivy", role=Role.PENDING)
        tenant = (
            hub.resolve_hub(TenantAdministration)
            .create("acme", admin_user_id=person.user_id, by="usr_creator")
            .tenant_id
        )
    assert sorted(_history(hub.engine, tenant)[2:]) == [
        ("cadence", person.user_id, "carried-over"),
        ("chunk", person.user_id, "carried-over"),
    ]


def test_aborting_the_first_admin_grant_rolls_back_adoption(tmp_path: Path) -> None:
    hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH)
    tenant = default_tenant(hub.engine)
    user_id = seed_user(hub, username="ivy", role=Role.PENDING).user_id
    with hub.engine.begin() as conn:
        _waiting(conn, tenant)
    before = _history(hub.engine, tenant)
    transactions = hub.resolve_hub(IIdentityTransactions)
    with pytest.raises(RuntimeError, match="abort after adoption"), transactions.begin() as writes:
        record_membership(writes, MembershipFact(tenant, user_id, Role.ADMIN, hub.clock.now(), "bootstrap"))
        assert writes.memberships.role_in(tenant, user_id) is Role.ADMIN
        assert len(writes.grants(tenant).grants_of(user_id)) == 1
        store = writes.tenant_connections(StoreScope(tenant))
        facts = s.accountable_facts
        with store.read("adopted_subjects") as conn:
            adopted = store.select(facts, facts.c.subject_kind).where(
                facts.c.user_id == user_id, facts.c.cause == "carried-over"
            )
            assert sorted(conn.scalars(adopted)) == ["cadence", "chunk"]
        raise RuntimeError("abort after adoption")

    with transactions.begin() as writes:
        assert writes.memberships.role_in(tenant, user_id) is None
        assert writes.grants(tenant).grants_of(user_id) == []
    assert _history(hub.engine, tenant) == before
