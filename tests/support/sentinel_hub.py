"""A scripted hub for a runner's sentinel seats, and the conversations it hands out."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from winter_fleet.foundation.sentinels import RunnerCloseOutcome, RunnerEndCause
from winter_fleet.runner.harness.capability_snapshot import HarnessCapability
from winter_fleet.runner.hub.client import HubClientError
from winter_fleet.runner.hub.sentinel_lease import (
    CloseReply,
    HubAccess,
    OfferedWake,
    SeatLost,
    SeatNotes,
    SentinelSession,
    TakenConversation,
    WakeSubject,
)

#: The credential a taken conversation carries, recognizable wherever it must not appear.
CREDENTIAL = "wsa_conversation-credential"


class FakeSentinelHub:
    """Hands out ``offers`` in order and journals each call it answers in ``answered`` and each it did not in
    ``unanswered``. ``silent`` answers nothing, ``failing`` and ``losing`` name the calls that fail or are refused as
    another's, and a call named in ``hanging`` waits for ``resume``."""

    def __init__(self) -> None:
        self.offers: list[TakenConversation] = []
        self.silent = False
        self.lost = False
        self.failing: set[str] = set()
        self.losing: set[str] = set()
        self.hanging: set[str] = set()
        self.resume = threading.Event()
        #: The timeout each call was last given.
        self.timeouts: dict[str, float] = {}
        self.close_replies: list[CloseReply] = []
        #: The revision each close named, answered or not.
        self.notes_revisions: list[int | None] = []
        self.answered: list[tuple[str, ...]] = []
        self.unanswered: list[str] = []

    def take_sentinel(self, harnesses: Sequence[HarnessCapability], *, counted_free: bool) -> TakenConversation | None:
        self._answer("take")
        return self.offers.pop(0) if self.offers else None

    def renew_seat(self, conversation_id: str, version: int, *, timeout: float) -> datetime:
        self.timeouts["renew"] = timeout
        self._answer("renew", conversation_id)
        return datetime.max.replace(tzinfo=UTC)

    def start_wake(
        self, conversation_id: str, wake_id: str, version: int, *, session_id: str, at: datetime, timeout: float
    ) -> datetime:
        self.timeouts["started"] = timeout
        self._answer("started", conversation_id, wake_id)
        return datetime.max.replace(tzinfo=UTC)

    def close_wake(
        self,
        conversation_id: str,
        wake_id: str,
        version: int,
        outcome: RunnerCloseOutcome,
        *,
        notes_revision: int | None,
        timeout: float,
    ) -> CloseReply:
        self.timeouts["closed"] = timeout
        self.notes_revisions.append(notes_revision)
        self._answer("closed", conversation_id, wake_id, outcome.value)
        return self.close_replies.pop(0) if self.close_replies else CloseReply()

    def end_conversation(
        self, conversation_id: str, version: int, cause: RunnerEndCause, detail: str | None, *, timeout: float
    ) -> None:
        self.timeouts["ended"] = timeout
        self._answer("ended", conversation_id, cause.value, detail or "")

    def _answer(self, call: str, *details: str) -> None:
        if call in self.hanging:
            self.resume.wait(30)
        if self.silent or call in self.failing:
            self.unanswered.append(call)
            raise HubClientError("the hub is unreachable")
        if self.lost or call in self.losing:
            self.unanswered.append(call)
            raise SeatLost("the seat is another runner's")
        self.answered.append((call, *details))


def taken(
    conversation_id: str = "cv_1",
    *,
    wake_id: str = "wk_1",
    session: SentinelSession | None = None,
    instructions: str = "Watch the board.",
    limit: timedelta = timedelta(minutes=30),
    access: HubAccess | None = HubAccess(CREDENTIAL, "tn_1", "https://hub.example"),
    notes: SeatNotes | None = None,
) -> TakenConversation:
    return TakenConversation(
        conversation_id=conversation_id,
        lease_version=1,
        sentinel_name="watcher",
        project_slug="alpha",
        session=session or SentinelSession(),
        instructions=instructions,
        wake=offered(wake_id),
        event_time_limit=limit,
        access=access,
        notes=notes or SeatNotes(),
    )


def offered(wake_id: str) -> OfferedWake:
    return OfferedWake(
        wake_id=wake_id,
        kind="chunk.escalated",
        summary="Chunk ch_9 escalated",
        queued_at="2027-01-01T00:00:00Z",
        queued_behind=2,
        project_slug="alpha",
        subject=WakeSubject("chunk", "ch_9", "Fix it"),
    )
