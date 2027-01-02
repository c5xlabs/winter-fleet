"""The sentinel calls' wire bodies, read into the runner's own models (package-private)."""

from __future__ import annotations

from datetime import timedelta

from winter_fleet.runner.hub.sentinel_lease import (
    HubAccess,
    NotesConflict,
    OfferedWake,
    SeatNotes,
    SentinelSession,
    TakenConversation,
    WakeSubject,
)
from winter_fleet.runner.node_steps.envelope import RotateBounds
from winter_fleet.wire.sentinel_lease import NotesConflictView, SentinelConversation, SentinelWake


def taken_conversation(wire: SentinelConversation) -> TakenConversation:
    session, access, project = wire.session, wire.hub_access, wire.sentinel.project
    return TakenConversation(
        conversation_id=wire.conversation_id,
        lease_version=wire.lease.version,
        sentinel_name=wire.sentinel.name,
        project_id=None if project is None else project.project_id,
        project_slug=None if project is None else project.slug,
        session=SentinelSession(
            session_model=tuple(session.session_model),
            session_effort=session.session_effort,
            session_harnesses=tuple(session.session_harnesses),
            session_compaction_window=session.session_compaction_window,
            session_rotate=None
            if session.session_rotate is None
            else RotateBounds(
                max_context_tokens=session.session_rotate.max_context_tokens,
                max_transcript_bytes=session.session_rotate.max_transcript_bytes,
                max_invocations=session.session_rotate.max_invocations,
            ),
        ),
        instructions=wire.instructions,
        wake=offered_wake(wire.wake),
        event_time_limit=timedelta(seconds=wire.event_time_limit_seconds),
        access=None if access is None else HubAccess(access.token, access.tenant_id, access.hub_url),
        notes=SeatNotes(wire.notes.text, wire.notes.revision),
    )


def notes_conflict(wire: NotesConflictView) -> NotesConflict:
    return NotesConflict(text=wire.text, revision=wire.revision, saved_text=wire.saved_text)


def offered_wake(wire: SentinelWake) -> OfferedWake:
    subject = wire.subject
    return OfferedWake(
        wake_id=wire.wake_id,
        kind=wire.kind,
        summary=wire.summary,
        queued_at=wire.queued_at,
        queued_behind=wire.queued_behind,
        project_slug=None if wire.project is None else wire.project.slug,
        subject=None if subject is None else WakeSubject(kind=subject.kind, id=subject.id, name=subject.name),
    )
