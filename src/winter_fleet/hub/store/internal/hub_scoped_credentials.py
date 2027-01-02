"""Resolve a presented credential to its tenant and access key, runner id or host id before admission."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Row, func, tuple_

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.credential_reads import ResolvedSentinel, ResolvedStep
from winter_fleet.hub.auth.keys import AccessKey
from winter_fleet.hub.auth.reach import Sentinel
from winter_fleet.hub.domain.accountability.start_check import StepGrant
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import TOKEN_GRACE, seat_lease
from winter_fleet.hub.domain.sentinels.wakes import Seat
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.access_key_rows import access_key_from_row
from winter_fleet.hub.store.internal.open_tenants import ALL_TENANTS, OPEN_TENANTS
from winter_fleet.hub.store.internal.reach_rows import decode_reach
from winter_fleet.hub.store.schema import (
    access_keys,
    host_token_revocations,
    hosts,
    runner_registrations,
    runner_token_revocations,
)
from winter_fleet.hub.tenancy import TenantId

#: Opens a read, named by its operation, whose every statement is marked hub-scoped
#: (``src/winter_fleet/hub/store/internal/hub_scoped_reads.py``).
MarkedRead = Callable[[str], AbstractContextManager[Connection]]


@domain_model
@dataclass(frozen=True)
class TenantRunner:
    """A runner a credential resolved to, and the tenant its row belongs to."""

    tenant: TenantId
    runner_id: str


@domain_model
@dataclass(frozen=True)
class TenantHost:
    """A host a credential resolved to, and the tenant its row belongs to."""

    tenant: TenantId
    host_id: str


@domain_model
@dataclass(frozen=True)
class TenantAccessKey:
    tenant: TenantId
    key: AccessKey
    last_used_at: datetime | None = None


class CredentialReads:
    """Resolve a bearer token's hash or a machine's id at sign-in."""

    def __init__(self, read: MarkedRead) -> None:
        self._read = read

    def step_for_token_hash(self, token_hash: str, now: datetime) -> ResolvedStep | None:
        """Resolve the grant and both lifetime fences in the same snapshot."""
        q = OPEN_TENANTS
        t, g, v = s.step_tokens.c, s.step_grants.c, s.step_starts.c
        r, n, end = s.route_created.c, s.graph_nodes.c, s.route_released.c
        rows = q.join(s.step_tokens, s.step_grants, (t.start_id == g.start_id) & (t.tenant_id == g.tenant_id))
        rows = q.join(rows, s.step_starts, (t.start_id == v.start_id) & (t.tenant_id == v.tenant_id))
        rows = q.join(rows, s.graph_nodes, (v.node_id == n.node_id) & (t.tenant_id == n.tenant_id))
        rows = q.join(
            rows,
            s.route_created,
            (t.route_id == r.route_id)
            & (t.tenant_id == r.tenant_id)
            & (v.chunk_id == r.chunk_id)
            & (t.runner_id == r.runner_id),
        )
        rival = s.route_created.alias("rival")
        key = tuple_(r.created_at, r.seq)
        replaced = q.exists(
            rival,
            rival.c.tenant_id == r.tenant_id,
            rival.c.chunk_id == r.chunk_id,
            tuple_(rival.c.created_at, rival.c.seq) > key,
        )
        released = q.exists(
            s.route_released,
            end.tenant_id == r.tenant_id,
            end.chunk_id == r.chunk_id,
            tuple_(end.released_at, end.seq) > key,
        )
        # Reissuing a token ends the one before, so a live token is its chunk's newest attempt's.
        newest = [
            q.select(each, func.max(each.c.epoch))
            .where(each.c.chunk_id == v.chunk_id, each.c.tenant_id == v.tenant_id)
            .correlate(s.step_starts)
            .scalar_subquery()
            .label(name)
            for name, each in (
                ("leased", s.lease_facts),
                ("restarted", s.chunk_restarts),
                ("owned", s.epoch_owners),
            )
        ]
        with self._read("resolve a step credential") as conn:
            row = conn.execute(
                q.select(
                    rows,
                    t.tenant_id,
                    v.chunk_id,
                    n.name,
                    g.user_id,
                    g.run_as_identity_id,
                    g.reach,
                    g.hub_permissions,
                    *newest,
                ).where(
                    t.token_hash == token_hash,
                    t.ended_at.is_(None),
                    t.expires_at > now,
                    v.ended_at.is_(None),
                    ~replaced,
                    ~released,
                )
            ).one_or_none()
        if row is None:
            return None
        grant = StepGrant(
            row.user_id,
            row.run_as_identity_id,
            decode_reach(row.reach),
            frozenset(map(Permission, json.loads(row.hub_permissions))),
        )
        epoch = max(row.leased or 0, row.restarted or 0, row.owned or 0)
        return ResolvedStep(TenantId(row.tenant_id), row.chunk_id, row.name, epoch, grant)

    def sentinel_for_token_hash(self, token_hash: str, now: datetime) -> ResolvedSentinel | None:
        """The started wake the conversation of that token holds, its grant, and its seat's lease, all at once."""
        q = OPEN_TENANTS
        c, w, n, held = s.sentinel_conversations.c, s.sentinel_wakes.c, s.sentinels.c, s.named_leases.c
        rows = q.join(
            s.sentinel_conversations,
            s.sentinel_wakes,
            (w.conversation_id == c.conversation_id) & (w.tenant_id == c.tenant_id),
        )
        rows = q.join(rows, s.sentinels, (n.sentinel_id == c.sentinel_id) & (n.tenant_id == c.tenant_id))
        with self._read("resolve a sentinel credential") as conn:
            row = conn.execute(
                q.select(
                    rows,
                    c.tenant_id,
                    c.sentinel_id,
                    n.name,
                    c.project_id,
                    c.conversation_id,
                    c.lease_version,
                    w.wake_id,
                    w.grant_user_id,
                    w.grant_identity_id,
                    w.reach,
                ).where(
                    c.token_hash == token_hash,
                    c.ended_at.is_(None),
                    w.started_at.is_not(None),
                    w.closed_at.is_(None),
                    w.limit_at > now - TOKEN_GRACE,
                    # A wake handed over before grants were kept reaches nothing.
                    w.reach.is_not(None),
                    w.grant_user_id.is_not(None),
                )
            ).one_or_none()
            if row is None:
                return None
            project_id = None if row.project_id is None else ProjectId(row.project_id)
            lease = conn.execute(
                q.select(s.named_leases, held.name).where(
                    held.tenant_id == row.tenant_id,
                    held.name == seat_lease(Seat(row.sentinel_id, project_id)),
                    held.version == row.lease_version,
                    held.holder.is_not(None),
                    held.expires_at > now,
                )
            ).one_or_none()
        if lease is None:
            return None
        return ResolvedSentinel(
            TenantId(row.tenant_id),
            Sentinel(row.sentinel_id, row.name, project_id, row.conversation_id, row.wake_id),
            StepGrant(row.grant_user_id, row.grant_identity_id, decode_reach(row.reach), frozenset()),
        )

    def access_key_for_token_hash(self, token_hash: str) -> TenantAccessKey | None:
        """Include expired and ended keys so admission can distinguish them from unknown tokens."""
        with self._read("resolve an access key") as conn:
            row = conn.execute(
                ALL_TENANTS.select(access_keys).where(access_keys.c.token_hash == token_hash)
            ).one_or_none()
        if row is None:
            return None
        return TenantAccessKey(TenantId(row.tenant_id), access_key_from_row(row), row.last_used_at)

    def runner_for_token_hash(self, token_hash: str) -> TenantRunner | None:
        """The runner whose current token hashes to ``token_hash``, or ``None`` when none does."""
        with self._read("resolve a runner token") as conn:
            row = conn.execute(
                ALL_TENANTS.select(
                    runner_registrations, runner_registrations.c.tenant_id, runner_registrations.c.runner_id
                ).where(runner_registrations.c.token_hash == token_hash)
            ).one_or_none()
        return _tenant_runner(row)

    def revoked_token_runner(self, token_hash: str) -> TenantRunner | None:
        """The runner a revoked ``token_hash`` was issued to — the one its newest revocation names —
        or ``None`` when the hash was never revoked, whether revoked outright or rotated away from."""
        with self._read("resolve a revoked runner token") as conn:
            row = conn.execute(
                ALL_TENANTS.select(
                    runner_token_revocations, runner_token_revocations.c.tenant_id, runner_token_revocations.c.runner_id
                )
                .where(runner_token_revocations.c.token_hash == token_hash)
                .order_by(runner_token_revocations.c.id.desc())
                .limit(1)
            ).one_or_none()
        return _tenant_runner(row)

    def runner_by_id(self, runner_id: str) -> TenantRunner | None:
        """The runner ``runner_id`` names — a hub-minted id, so at most one tenant holds it — or
        ``None`` when no tenant does."""
        with self._read("resolve a runner id") as conn:
            row = conn.execute(
                ALL_TENANTS.select(
                    runner_registrations, runner_registrations.c.tenant_id, runner_registrations.c.runner_id
                ).where(runner_registrations.c.runner_id == runner_id)
            ).one_or_none()
        return _tenant_runner(row)

    def host_by_id(self, host_id: str) -> TenantHost | None:
        """The host ``host_id`` names — a hub-minted id, so at most one tenant holds it — or ``None`` when no
        tenant does."""
        with self._read("resolve a host id") as conn:
            row = conn.execute(
                ALL_TENANTS.select(hosts, hosts.c.tenant_id, hosts.c.host_id).where(hosts.c.host_id == host_id)
            ).one_or_none()
        return _tenant_host(row)

    def host_for_token_hash(self, token_hash: str) -> TenantHost | None:
        """The host whose current token hashes to ``token_hash``, or ``None`` when none does."""
        with self._read("resolve a host token") as conn:
            row = conn.execute(
                ALL_TENANTS.select(hosts, hosts.c.tenant_id, hosts.c.host_id).where(hosts.c.token_hash == token_hash)
            ).one_or_none()
        return _tenant_host(row)

    def revoked_token_host(self, token_hash: str) -> TenantHost | None:
        """The host a revoked ``token_hash`` was issued to — the one its newest revocation names — or
        ``None`` when the hash was never revoked, whether revoked outright or rotated away from."""
        with self._read("resolve a revoked host token") as conn:
            row = conn.execute(
                ALL_TENANTS.select(
                    host_token_revocations, host_token_revocations.c.tenant_id, host_token_revocations.c.host_id
                )
                .where(host_token_revocations.c.token_hash == token_hash)
                .order_by(host_token_revocations.c.id.desc())
                .limit(1)
            ).one_or_none()
        return _tenant_host(row)


def _tenant_host(row: Row[Any] | None) -> TenantHost | None:
    # A row no scoped write stamped belongs to no tenant, so it resolves to nothing.
    if row is None or row.tenant_id is None:
        return None
    return TenantHost(tenant=TenantId(row.tenant_id), host_id=row.host_id)


def _tenant_runner(row: Row[Any] | None) -> TenantRunner | None:
    # A row no scoped write stamped belongs to no tenant, so it resolves to nothing.
    if row is None or row.tenant_id is None:
        return None
    return TenantRunner(tenant=TenantId(row.tenant_id), runner_id=row.runner_id)
