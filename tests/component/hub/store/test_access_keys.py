"""An access key resolves before admission but belongs to just one tenant."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from tests.support.migrations.store_backends import MigratedHub
from tests.support.scaffolding import default_tenant, hub_level_connections, scoped_connections
from winter_fleet.hub.auth.keys import AccessKey, ActsAs, AsIdentity, AsPerson, Ended, KeyToken
from winter_fleet.hub.auth.reach import TENANT, Project
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.store import schema
from winter_fleet.hub.store.errors import HubStoreError
from winter_fleet.hub.store.internal.access_key_store import AccessKeyStore
from winter_fleet.hub.store.internal.hub_scoped_credentials import TenantAccessKey
from winter_fleet.hub.store.internal.hub_scoped_reads import build_hub_scoped_reads
from winter_fleet.hub.tenancy import TenantId

_AT = datetime(2026, 12, 28, tzinfo=UTC)


@pytest.mark.parametrize(
    ("acts_as", "ended"),
    [
        (AsPerson("role", TENANT), None),
        (AsPerson("role", Project(ProjectId("project"))), Ended("revoked", "owner", _AT)),
        (AsIdentity("identity"), Ended("member-removed", "admin", _AT)),
    ],
)
def test_resolve_access_key(migrated_hub: MigratedHub, acts_as: ActsAs, ended: Ended | None) -> None:
    _, engine = migrated_hub("head")
    first = default_tenant(engine)
    second = TenantId("ten_SECOND")
    with engine.begin() as conn:
        conn.execute(schema.tenants.insert().values(tenant_id=second, name="second", created_at=_AT, created_by="t"))
    other = AccessKeyStore(scoped_connections(engine, first))
    store = scoped_connections(engine, second)
    keys = AccessKeyStore(store)
    credentials = build_hub_scoped_reads(hub_level_connections(engine)).credentials
    token = KeyToken.mint()
    key = AccessKey("key_a", "owner", "build", token.plaintext[-4:], acts_as, _AT, _AT + timedelta(days=1), ended)
    keys.add(key, token.hash)

    assert keys.get(key.key_id) == key
    assert other.get(key.key_id) is None
    assert credentials.access_key_for_token_hash(token.hash) == TenantAccessKey(second, key)
    assert credentials.access_key_for_token_hash(KeyToken.mint().hash) is None
    with store.read("inspect_access_key") as conn:
        row = conn.execute(store.select(schema.access_keys)).one()
    assert row.token_hash == token.hash
    assert all(token.plaintext not in str(column) for column in row)

    with pytest.raises(HubStoreError) as refused:
        other.add(replace(key, key_id="key_b"), token.hash)
    assert isinstance(refused.value.__cause__, IntegrityError)
