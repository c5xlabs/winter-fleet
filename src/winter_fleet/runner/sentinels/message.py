"""What a conversation's model is told: first the definition's instructions, the notes it kept and the wake, and nothing
else; and, when a person corrected the notes meanwhile, both texts, once."""

from __future__ import annotations

from winter_fleet.runner.hub.sentinel_lease import NotesConflict, OfferedWake, SeatNotes


def first_message(instructions: str, notes: SeatNotes, wake: OfferedWake) -> str:
    return f"{instructions}\n\n{notes_message(notes)}\n\n{wake_message(wake)}"


def notes_message(notes: SeatNotes) -> str:
    """The notes as the model reads them, or that it has none."""
    return f"Your notes from earlier events:\n{notes.text}" if notes.text else "Your notes from earlier events: none"


def conflict_message(conflict: NotesConflict) -> str:
    """Asks the model to save its notes again over a person's correction."""
    return (
        "A person corrected your notes while you worked, so what you saved has not replaced them.\n\n"
        f"The notes as the person left them:\n{conflict.text}\n\n"
        f"The notes you saved:\n{conflict.saved_text}\n\n"
        "Save your notes once more, keeping the person's correction and adding what you still need. "
        "Do nothing else. If you save nothing, the person's text stays."
    )


def wake_message(wake: OfferedWake) -> str:
    """The wake as the model reads it: what happened, where, to what, and how many events wait behind it."""
    lines = [f"Wake: {wake.summary}", f"Kind: {wake.kind}"]
    if wake.project_slug is not None:
        lines.append(f"Project: {wake.project_slug}")
    if wake.subject is not None:
        named = f" ({wake.subject.name})" if wake.subject.name else ""
        lines.append(f"Subject: {wake.subject.kind} {wake.subject.id}{named}")
    lines += [f"Queued at: {wake.queued_at}", f"Waiting behind it: {wake.queued_behind}"]
    return "\n".join(lines)
