"""Issue and renew a visit's bearer under the tenant write lock."""

from __future__ import annotations

import secrets
import string
from datetime import datetime, timedelta

from sqlalchemy import Connection

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.tokens import TokenHash
from winter_fleet.hub.domain.chunk.model import RouteCreatedFact, RouteHistory, RouteReleasedFact, RouteTokenMintedFact
from winter_fleet.hub.step_tokens import IssuedStepToken, StepTokenEligibility, StepTokenError
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.step_start_rows import live_start
from winter_fleet.hub.store.scoped import ScopedConnections, statements_of

_LIFE = timedelta(minutes=15)


def _eligibility(conn: Connection, chunk_id: str) -> StepTokenEligibility:
    q = statements_of(conn)
    r = s.route_created.c
    route = conn.execute(
        q.select(s.route_created, r.route_id, r.runner_id, r.created_at, r.seq)
        .where(r.chunk_id == chunk_id)
        .order_by(r.created_at.desc(), r.seq.desc())
        .limit(1)
    ).one_or_none()
    if route is None:
        return StepTokenEligibility(RouteHistory(), None, None, None, False)

    rel = s.route_released.c
    release = conn.execute(
        q.select(s.route_released, rel.released_at, rel.seq)
        .where(rel.chunk_id == chunk_id)
        .order_by(rel.released_at.desc(), rel.seq.desc())
        .limit(1)
    ).one_or_none()
    # Restrict to this acquisition before ranking: clocks can move backwards.
    t = s.route_token_minted.c
    token = conn.execute(
        q.select(s.route_token_minted, t.token_hash, t.minted_at, t.seq)
        .where(t.chunk_id == chunk_id, t.seq >= route.seq)
        .order_by(t.minted_at.desc(), t.seq.desc())
        .limit(1)
    ).one_or_none()
    routes = RouteHistory(
        created=[RouteCreatedFact(created_at=route.created_at, seq=route.seq)],
        released=[RouteReleasedFact(released_at=release.released_at, seq=release.seq)] if release else [],
        tokens_minted=[RouteTokenMintedFact(token_hash=token.token_hash, minted_at=token.minted_at, seq=token.seq)]
        if token
        else [],
    )
    start = live_start(conn, chunk_id)
    key = s.step_grants.c.start_id
    granted = start is not None and conn.scalar(q.select(s.step_grants, key).where(key == start)) is not None
    return StepTokenEligibility(routes, route.route_id, route.runner_id, start, granted)


class StepTokenStore:
    def __init__(self, store: ScopedConnections) -> None:
        self.store = store

    def issue(self, *, chunk_id: str, runner_id: str, route_token: str, clock: IClock) -> IssuedStepToken:
        with self.store.write("issue step token", expect=(StepTokenError,)) as conn:
            start, route = _eligibility(conn, chunk_id).authorize(runner_id, route_token)
            now = clock.now()
            token = "wfw_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(49))
            t = s.step_tokens.c
            conn.execute(
                self.store.update(s.step_tokens).where(t.start_id == start, t.ended_at.is_(None)).values(ended_at=now)
            )
            conn.execute(
                self.store.insert(s.step_tokens).values(
                    token_hash=TokenHash(token).hex,
                    start_id=start,
                    route_id=route,
                    runner_id=runner_id,
                    issued_at=now,
                    expires_at=now + _LIFE,
                )
            )
        return IssuedStepToken(token, now + _LIFE)

    def renew(self, *, chunk_id: str, runner_id: str, route_token: str, clock: IClock) -> datetime:
        with self.store.write("renew step token", expect=(StepTokenError,)) as conn:
            start, route = _eligibility(conn, chunk_id).authorize(runner_id, route_token)
            now = clock.now()
            t = s.step_tokens.c
            changed = conn.execute(
                self.store.update(s.step_tokens)
                .where(t.start_id == start, t.route_id == route, t.runner_id == runner_id, t.ended_at.is_(None))
                .values(expires_at=now + _LIFE)
            )
            StepTokenEligibility.require_issued(changed.rowcount)
        return now + _LIFE
