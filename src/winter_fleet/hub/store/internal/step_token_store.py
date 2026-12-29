"""Issue and renew a visit's bearer under the tenant write lock."""

from __future__ import annotations

import hmac
import secrets
import string
from datetime import datetime, timedelta

from sqlalchemy import Connection

from winter_fleet.foundation.tokens import TokenHash
from winter_fleet.hub.step_tokens import IssuedStepToken, StepTokenError
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.internal.chunk_rows import route_of_conn
from winter_fleet.hub.store.internal.step_start_rows import live_start
from winter_fleet.hub.store.scoped import ScopedConnections, statements_of

_LIFE = timedelta(minutes=15)


def _holding(conn: Connection, chunk_id: str, runner_id: str, route_token: str) -> tuple[str, str]:
    route = route_of_conn(conn, chunk_id)
    if route is None or route.runner_id != runner_id or route.route_id is None:
        raise StepTokenError("route-lost")
    q = statements_of(conn)
    m, r = s.route_token_minted.c, s.route_created.c
    seq = q.select(s.route_created, r.seq).where(r.route_id == route.route_id).scalar_subquery()
    digest = conn.scalar(
        q.select(s.route_token_minted, m.token_hash)
        .where(m.chunk_id == chunk_id, m.seq >= seq)
        .order_by(m.minted_at.desc(), m.seq.desc())
        .limit(1)
    )
    if digest is None or not hmac.compare_digest(TokenHash(route_token).hex, digest):
        raise StepTokenError("route-lost")
    start = live_start(conn, chunk_id)
    if start is None:
        raise StepTokenError("person-left")
    key = s.step_grants.c.start_id
    if conn.scalar(q.select(s.step_grants, key).where(key == start)) is None:
        raise StepTokenError("no-hub-access")
    return start, route.route_id


class StepTokenStore:
    def __init__(self, store: ScopedConnections) -> None:
        self.store = store

    def issue(self, *, chunk_id: str, runner_id: str, route_token: str, now: datetime) -> IssuedStepToken:
        with self.store.write("issue step token", expect=(StepTokenError,)) as conn:
            start, route = _holding(conn, chunk_id, runner_id, route_token)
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

    def renew(self, *, chunk_id: str, runner_id: str, route_token: str, now: datetime) -> datetime:
        with self.store.write("renew step token", expect=(StepTokenError,)) as conn:
            start, route = _holding(conn, chunk_id, runner_id, route_token)
            t = s.step_tokens.c
            changed = conn.execute(
                self.store.update(s.step_tokens)
                .where(t.start_id == start, t.route_id == route, t.runner_id == runner_id, t.ended_at.is_(None))
                .values(expires_at=now + _LIFE)
            )
            if not changed.rowcount:
                raise StepTokenError("no-hub-access")
        return now + _LIFE
