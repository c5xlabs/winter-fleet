"""A key cannot gain permissions granted to its owner after revocation."""

from datetime import timedelta
from pathlib import Path

from sqlalchemy import event

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import (
    build_hub,
    default_tenant,
    hub_store_connections,
    seed_grant,
    seed_user,
)
from winter_fleet.auth_core import Permission, Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.keys import AccessKey, AsPerson, Ended, KeyToken
from winter_fleet.hub.auth.reach import TENANT
from winter_fleet.hub.auth.service import AuthService
from winter_fleet.hub.store.internal.access_key_store import AccessKeyStore


def test_admission_never_combines_live_key_with_later_promotion(tmp_path: Path) -> None:
    flags = resolve_flags(FLAG_REGISTRY, "hub", {"access-keys": True, "project-access": True}).flags
    hub = build_hub(tmp_path, auth_mode="oauth", flags=flags)
    owner = seed_user(hub, username="owner", role=Role.ADMIN)
    tenant = default_tenant(hub.engine)
    now = hub.clock.now()
    token = KeyToken.mint()
    admin = builtin_role(hub, Role.ADMIN)
    key = AccessKey(
        "key_test",
        owner.user_id,
        "build",
        token.plaintext[-4:],
        AsPerson(admin, TENANT),
        now,
        now + timedelta(days=1),
        None,
    )
    store = AccessKeyStore(hub_store_connections(hub.engine))
    store.add(key, token.hash)
    seed_grant(hub.engine, tenant, owner.user_id, None, builtin_role(hub, Role.GUEST), at=now)
    admission = hub.resolve_hub(AuthService).keys
    assert admission is not None
    changed = False

    def change_standing(
        conn: object, cursor: object, statement: str, parameters: object, context: object, executemany: bool
    ) -> None:
        nonlocal changed
        if not changed and "access_keys" in statement and "token_hash" in statement:
            # SQLite WAL lets a second connection commit between the credential and grant reads.
            changed = True
            store.end(key.key_id, Ended("revoked", owner.user_id, now))
            seed_grant(hub.engine, tenant, owner.user_id, None, admin, at=now)

    event.listen(hub.engine, "after_cursor_execute", change_standing)
    try:
        target = admission.lookup(token)
    finally:
        event.remove(hub.engine, "after_cursor_execute", change_standing)
    assert changed
    assert target is not None and admission.live(target)
    identity = admission.resolve(target)
    assert identity is not None and identity.role == Role.PENDING
    assert Permission.FLEET_VIEW in identity.permissions
    assert Permission.USER_MANAGE not in identity.permissions
    current = admission.lookup(token)
    assert current is not None and not admission.live(current)
    assert current.last_used_at is None
