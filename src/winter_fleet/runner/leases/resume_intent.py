"""The lease resume-intent repository seam — the restart resume-intent mark and its
clear."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class IReadLeaseResumeIntentRepository(Protocol):
    """Read-only restart resume-intent queries."""

    def open_resume_intents(self) -> dict[str, str | None]:
        """Open lease ids and any irreversible cutoff waiting for the survivor to exit."""
        ...

    def resume_intent_lease_ids(self) -> set[str]:
        """Leases carrying an **open** restart resume-intent.

        A ``resume_intents`` mark with no ``resume_clears`` for the same lease at or
        after it (#12, #13). A surviving worker can keep a mark open across ticks."""
        ...


class IWriteLeaseResumeIntentRepository(IReadLeaseResumeIntentRepository, Protocol):
    """Read-write resume-intent store — held only by the domain (the loop steps)."""

    def record_resume_intent(self, *, lease_id: str, marked_at: datetime, reap_reason: str | None = None) -> None:
        """Mark a restart or record the cutoff that changes its outcome from resume to failure."""
        ...

    def record_resume_clear(self, *, lease_id: str, cleared_at: datetime) -> None:
        """Clear a lease's resume-intent — the marked restart-resume was resolved, whether
        by reattaching the lease or abandoning it."""
        ...
