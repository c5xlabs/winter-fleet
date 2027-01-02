"""The first message of a conversation: the definition's instructions, then the wake, and nothing else."""

from __future__ import annotations

from winter_fleet.runner.hub.sentinel_lease import OfferedWake


def first_message(instructions: str, wake: OfferedWake) -> str:
    return f"{instructions}\n\n{wake_message(wake)}"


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
