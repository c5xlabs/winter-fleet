"""SQLAlchemy adapter for the lease resume-intent repository seam (package-private).

The restart resume-intent mark and its clear."""

from __future__ import annotations

from datetime import datetime

from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.leases.resume_intent import IWriteLeaseResumeIntentRepository
from winter_fleet.runner.store.internal.base import OPEN_INTENT
from winter_fleet.runner.store.schema import resume_clears, resume_intents
from winter_fleet.runner.store.scoped import RunnerStoreConnections

#: The area whose tables this module writes, matched against each table's ``info["owner"]``.
AREA = "leases"

_log = get_logger("winter_fleet.runner.store")


class LeaseResumeIntentStore:
    """Read-write resume-intent adapter over the runner store engine."""

    def __init__(self, store: RunnerStoreConnections) -> None:
        self._store = store

    # --- reads --------------------------------------------------------------

    def open_resume_intents(self) -> dict[str, str | None]:
        """Open lease ids and any irreversible cutoff waiting for the survivor to exit."""
        stmt = (
            self._store.select(resume_intents, resume_intents.c.lease_id, resume_intents.c.reap_reason)
            .where(OPEN_INTENT.clause(self._store))
            .distinct()
        )
        intents: dict[str, str | None] = {}
        for row in self._store.all(stmt):
            # A subsequent graceful shutdown may mark the same lease again.
            intents[row.lease_id] = row.reap_reason or intents.get(row.lease_id)
        return intents

    def resume_intent_lease_ids(self) -> set[str]:
        return set(self.open_resume_intents())

    # --- writes -------------------------------------------------------------

    def record_resume_intent(self, *, lease_id: str, marked_at: datetime, reap_reason: str | None = None) -> None:
        with self._store.begin() as conn:
            conn.execute(
                self._store.insert(resume_intents).values(
                    lease_id=lease_id, marked_at=marked_at, reap_reason=reap_reason
                )
            )
        _log.info("resume intent marked", lease_id=lease_id)

    def record_resume_clear(self, *, lease_id: str, cleared_at: datetime) -> None:
        with self._store.begin() as conn:
            conn.execute(self._store.insert(resume_clears).values(lease_id=lease_id, cleared_at=cleared_at))
        _log.info("resume intent cleared", lease_id=lease_id)


_lease_resume_intent_store_conforms: type[IWriteLeaseResumeIntentRepository] = LeaseResumeIntentStore
