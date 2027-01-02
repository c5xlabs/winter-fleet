"""SQLAlchemy adapter for what sentinels spend (package-private). Instants arrive already stamped
(``bzh:injected-clock``)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func

from winter_fleet.foundation.store.batching import id_batches
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.sentinels.model import PauseCause
from winter_fleet.hub.domain.sentinels.spending import Invocation, IWriteSpendingRepository
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for, connection_in

_invocations = s.sentinel_invocations
_conversations = s.sentinel_conversations
_standing = s.sentinel_standing_facts

#: Sums of floats are read to this many places, so that ten dimes are a dollar.
_PLACES = 6


class SentinelSpendingStore:
    """Read-write adapter over ``sentinel_invocations``, never changing a row."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def spent(self, sentinel_ids: Sequence[str], *, since: datetime, transaction: ReadTransaction) -> dict[str, float]:
        i, of = _invocations.c, _conversations.c.sentinel_id
        cost = func.coalesce(i.cost_usd, 0.0) + func.coalesce(i.estimated_cost_usd, 0.0)
        rows = self._store.scope_join(
            _invocations, _conversations, _conversations.c.conversation_id == i.conversation_id
        )
        found: dict[str, float] = {}
        with connection_in(self._store, transaction, "sentinel_spending") as conn:
            for batch in id_batches(sentinel_ids):
                query = (
                    self._store.select(rows, of, func.sum(cost).label("spent"))
                    .where(of.in_(batch), i.ended_at > since)
                    .group_by(of)
                )
                found.update({row.sentinel_id: round(float(row.spent), _PLACES) for row in conn.execute(query)})
        return found

    def limit_lifted_at(self, sentinel_id: str, *, transaction: ReadTransaction) -> datetime | None:
        f = _standing.c
        with connection_in(self._store, transaction, "sentinel_limit_lifted") as conn:
            paused = conn.execute(
                self._store.select(_standing, func.max(f.id)).where(
                    f.sentinel_id == sentinel_id, f.paused.is_(True), f.cause == PauseCause.SPEND_LIMIT.value
                )
            ).scalar_one()
            if paused is None:
                return None
            return conn.execute(
                self._store.select(_standing, f.set_at)
                .where(f.sentinel_id == sentinel_id, f.paused.is_(False), f.id > paused)
                .order_by(f.id)
                .limit(1)
            ).scalar_one_or_none()

    def append(
        self,
        conversation_id: str,
        invocation: Invocation,
        *,
        runner_id: str,
        at: datetime,
        transaction: LockedTransaction,
    ) -> bool:
        conn = connection_for(self._store, transaction)
        i = _invocations.c
        held = self._store.select(_invocations, i.invocation_id).where(
            i.conversation_id == conversation_id, i.invocation_id == invocation.invocation_id
        )
        if conn.execute(held).first() is not None:
            return False
        conn.execute(
            self._store.insert(_invocations).values(
                conversation_id=conversation_id,
                invocation_id=invocation.invocation_id,
                wake_id=invocation.wake_id,
                runner_id=runner_id,
                model=invocation.model,
                input_tokens=invocation.input_tokens,
                output_tokens=invocation.output_tokens,
                cache_read_tokens=invocation.cache_read_tokens,
                cache_create_tokens=invocation.cache_create_tokens,
                cost_usd=invocation.cost_usd,
                estimated_cost_usd=invocation.estimated_cost_usd,
                ended_at=at,
            )
        )
        return True


_spending_conforms: type[IWriteSpendingRepository] = SentinelSpendingStore
