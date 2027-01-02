"""The rows of sentinels' conversations and wakes, read into the domain's own shapes (package-private)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Row

from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.foundation.trace_ids import StepKey
from winter_fleet.foundation.unrecognized import open_member
from winter_fleet.hub.domain.accountability.model import Subject
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.conversations import Conversation
from winter_fleet.hub.domain.sentinels.wakes import Seat, Wake, WakeKind


def seat_of(row: Row[Any]) -> Seat:
    return Seat(row.sentinel_id, None if row.project_id is None else ProjectId(row.project_id))


def conversation_of(row: Row[Any]) -> Conversation:
    return Conversation(
        conversation_id=row.conversation_id,
        seat=seat_of(row),
        definition_version=row.definition_version,
        area_project_id=None if row.area_project_id is None else ProjectId(row.area_project_id),
        runner_id=row.runner_id,
        lease_version=row.lease_version,
        opened_at=row.opened_at,
        ended_at=row.ended_at,
        end_cause=None if row.end_cause is None else open_member(ConversationEnd, row.end_cause),
        context_tokens=row.context_tokens,
    )


def wake_of(row: Row[Any]) -> Wake:
    return Wake(
        wake_id=row.wake_id,
        seat=seat_of(row),
        kind=open_member(WakeKind, row.kind),
        project_id=None if row.event_project_id is None else ProjectId(row.event_project_id),
        subject=None if row.subject_id is None else Subject(row.subject_kind, row.subject_id, row.subject_id),
        step=None if row.cause_chunk_id is None else StepKey.attempt(row.cause_chunk_id, row.cause_epoch),
        queued_at=row.queued_at,
    )
