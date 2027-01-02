"""Problem factories for the sentinel routes."""

from __future__ import annotations

from collections.abc import Sequence

from winter_fleet.hub.domain.sentinels.definition import DefinitionFault
from winter_fleet.hub.domain.sentinels.notes import TextTooLong
from winter_fleet.wire import sentinel as wire
from winter_fleet.wire import sentinel_conversation as conversation
from winter_fleet.wire import sentinel_lease as lease
from winter_fleet.wire import sentinel_notes as notes


def definition_faults_problem(faults: Sequence[DefinitionFault], *, instance: str) -> wire.DefinitionFaultsProblem:
    return wire.DefinitionFaultsProblem(
        type=wire.DEFINITION_FAULTS,
        title="Definition refused",
        detail="; ".join(f"{fault.path}: {fault.message}" if fault.path else fault.message for fault in faults),
        instance=instance,
        status=422,
        faults=[wire.DefinitionFaultView(path=fault.path, message=fault.message) for fault in faults],
    )


def sentinel_not_found_problem(reference: str, *, instance: str) -> wire.SentinelNotFoundProblem:
    return wire.SentinelNotFoundProblem(
        type=wire.SENTINEL_NOT_FOUND,
        title="Sentinel not found",
        detail=f"no sentinel {reference!r}",
        instance=instance,
        status=404,
    )


def wake_not_found_problem(wake_id: str, *, instance: str) -> wire.WakeNotFoundProblem:
    return wire.WakeNotFoundProblem(
        type=wire.WAKE_NOT_FOUND,
        title="Wake not found",
        detail=f"the sentinel has no wake {wake_id!r}",
        instance=instance,
        status=404,
    )


def wake_refused_problem(detail: str, *, instance: str) -> wire.WakeRefusedProblem:
    return wire.WakeRefusedProblem(
        type=wire.WAKE_REFUSED, title="Wake refused", detail=detail, instance=instance, status=422
    )


def sentinel_conversation_not_found_problem(
    conversation_id: str, *, instance: str
) -> conversation.SentinelConversationNotFoundProblem:
    return conversation.SentinelConversationNotFoundProblem(
        type=conversation.SENTINEL_CONVERSATION_NOT_FOUND,
        title="Conversation not found",
        detail=f"no conversation {conversation_id!r}",
        instance=instance,
        status=404,
    )


def turns_too_late_problem(conversation_id: str, *, instance: str) -> lease.TurnsTooLateProblem:
    return lease.TurnsTooLateProblem(
        type=lease.TURNS_TOO_LATE,
        title="Turns too late",
        detail=f"{conversation_id} ended more than a day ago and takes no more turns",
        instance=instance,
        status=409,
    )


def invocation_too_late_problem(conversation_id: str, *, instance: str) -> lease.InvocationTooLateProblem:
    return lease.InvocationTooLateProblem(
        type=lease.INVOCATION_TOO_LATE,
        title="Invocation too late",
        detail=f"{conversation_id} ended more than a day ago and takes no more of what it spent",
        instance=instance,
        status=409,
    )


def lease_lost_problem(conversation_id: str, *, instance: str) -> lease.LeaseLostProblem:
    return lease.LeaseLostProblem(
        type=lease.LEASE_LOST,
        title="Lease lost",
        detail=f"this runner no longer holds {conversation_id}; stop its session",
        instance=instance,
        status=409,
    )


def conversation_not_found_problem(conversation_id: str, *, instance: str) -> lease.ConversationNotFoundProblem:
    return lease.ConversationNotFoundProblem(
        type=lease.CONVERSATION_NOT_FOUND,
        title="Conversation not found",
        detail=f"this runner holds no conversation {conversation_id!r}",
        instance=instance,
        status=404,
    )


def wake_not_in_hand_problem(wake_id: str, *, instance: str) -> lease.WakeNotInHandProblem:
    return lease.WakeNotInHandProblem(
        type=lease.WAKE_NOT_IN_HAND,
        title="Wake not in hand",
        detail=f"the conversation does not hold {wake_id!r}, or has not started it",
        instance=instance,
        status=409,
    )


def notes_revision_conflict_problem(
    detail: str, standing: notes.SentinelNotesView | None, *, instance: str
) -> notes.NotesRevisionConflictProblem:
    return notes.NotesRevisionConflictProblem(
        type=notes.NOTES_REVISION_CONFLICT,
        title="Notes changed",
        detail=detail,
        notes=standing,
        instance=instance,
        status=409,
    )


def notes_not_found_problem(reference: str, *, instance: str) -> notes.NotesNotFoundProblem:
    return notes.NotesNotFoundProblem(
        type=notes.NOTES_NOT_FOUND,
        title="Notes not found",
        detail=f"no notes of {reference!r} that you may read",
        instance=instance,
        status=404,
    )


def notes_seat_refused_problem(detail: str, *, instance: str) -> notes.NotesSeatRefusedProblem:
    return notes.NotesSeatRefusedProblem(
        type=notes.NOTES_SEAT_REFUSED, title="No such notes", detail=detail, instance=instance, status=422
    )


def text_too_long_problem(refusal: TextTooLong, *, instance: str) -> notes.SentinelTextTooLongProblem:
    return notes.SentinelTextTooLongProblem(
        type=notes.SENTINEL_TEXT_TOO_LONG,
        title="Text too long",
        detail=str(refusal),
        size=refusal.size,
        limit=refusal.limit,
        instance=instance,
        status=422,
    )
