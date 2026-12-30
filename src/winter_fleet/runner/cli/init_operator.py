from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import AbstractContextManager

import click

from winter_fleet.foundation.key_token import KEY_PATTERN
from winter_fleet.foundation.operator_sessions import InstalledKey, IReadKeyStore, IReadSessionStore
from winter_fleet.foundation.setting_names import HUB_KEY
from winter_fleet.runner.hub.client import (
    HostAddRefusalReason,
    HostAddRefused,
    IHubRunnerAdmin,
    IssuedHost,
    ITokenIdentityReader,
    OperatorTenant,
)


class InitOperator:
    """Select before adoption on a fresh join, but only on re-add when a host token is held."""

    def __init__(
        self,
        hub: str,
        tenant: str | None,
        sessions: IReadSessionStore,
        keys: IReadKeyStore,
        adoption_for: Callable[[str], tuple[str, ...]],
        clients: Callable[[str, str, str | None], AbstractContextManager[tuple[ITokenIdentityReader, IHubRunnerAdmin]]],
    ) -> None:
        self._hub = hub
        self._tenant = tenant
        self._sessions = sessions
        self._keys = keys
        self._adoption_for = adoption_for
        self._clients = clients
        self._session: str | None = None
        self._key: InstalledKey | None = None
        self._prepared = False

    def prepare(self) -> str | None:
        if not self._prepared:
            name = None if self._keys.fleet_session else os.environ.get(HUB_KEY)
            if name is None:
                self._session = self._sessions.load(self._hub)
            if not self._session:
                self._key = self._installed(name)
            self._prepared = True
        return self._key.tenant if self._key else self._tenant

    def _installed(self, name: str | None) -> InstalledKey | None:
        if name is not None and (not name.strip() or KEY_PATTERN.fullmatch(name.strip())):
            raise click.UsageError("WH_KEY must name an installed key, never its value")
        try:
            keys = self._keys.load(self._hub)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        matches = [
            k for k in keys if (self._tenant is None or self._tenant == k.tenant) and (name is None or name == k.name)
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches and name is None:
            return None
        listing = "".join(f"\n  {k.tenant}  {k.name}" for k in matches or keys)
        if not matches:
            raise click.UsageError(f"no installed key matches WH_KEY at {self._hub}{listing}")
        raise click.UsageError(f"several installed keys match; choose a tenant with --tenant:{listing}")

    def tenants(self) -> list[OperatorTenant]:
        with self._clients(self._hub, "", self._key.value if self._key else self._session) as (_, admin):
            return admin.tenants()

    def add_host(self, name: str, *, tenant_id: str | None = None, adopt: tuple[str, ...] = ()) -> IssuedHost:
        self.prepare()
        if not self._key:
            try:
                with self._clients(self._hub, "", self._session) as (_, admin):
                    return admin.add_host(name, tenant_id=tenant_id, adopt=adopt)
            except HostAddRefused as exc:
                if not self._session or exc.reason != HostAddRefusalReason.SIGN_IN_REQUIRED:
                    raise
                self._key = self._installed(None)
                if not self._key:
                    raise
                if adopt and tenant_id is None:
                    adopt = self._adoption_for(self._key.tenant)
                click.echo(f"sign-in lapsed; using key {self._key.name}", err=True)
        key = self._key
        with self._clients(self._hub, "", key.value) as (_, admin):
            try:
                return admin.add_host(name, tenant_id=key.tenant, adopt=adopt)
            except HostAddRefused as exc:
                if exc.reason == HostAddRefusalReason.UNKNOWN_CREDENTIAL:
                    raise click.ClickException(f"the hub does not know key {key.name}") from exc
                if exc.reason == HostAddRefusalReason.FORBIDDEN:
                    raise click.ClickException(
                        f"key {key.name} needs runner:add across tenant {key.tenant}: {exc.detail}"
                    ) from exc
                raise
