"""The sentinel vocabulary the hub's wire carries."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal


class SentinelLifetime(StrEnum):
    """What one conversation of a sentinel covers."""

    TENANT = "tenant"
    PROJECT = "project"


class SentinelOutcome(StrEnum):
    """What giving a sentinel's definition did, or on a dry run would do."""

    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


class SentinelServes(StrEnum):
    """Which sentinels one entry of a runner's ``sentinels`` serves."""

    TENANT = "tenant"
    PROJECT = "project"
    ALL_PROJECTS = "all-projects"


class WakeOutcome(StrEnum):
    """How a started wake closed: finished, or what cut it short."""

    FINISHED = "finished"
    TIME_LIMIT = "time-limit"
    USAGE_LIMIT = "usage-limit"
    RUNNER_LOST = "runner-lost"
    REMOVED = "removed"


class ConversationEnd(StrEnum):
    """Why a sentinel's conversation ended."""

    QUEUE_EMPTY = "queue-empty"
    ROTATED = "rotated"
    HELD_BACK = "held-back"
    PAUSED = "paused"
    PERSON_LEFT = "person-left"
    TIME_LIMIT = "time-limit"
    USAGE_LIMIT = "usage-limit"
    START_FAILED = "start-failed"
    RUNNER_STOPPED = "runner-stopped"
    RUNNER_LOST = "runner-lost"
    SCOPE_CHANGED = "scope-changed"
    REMOVED = "removed"


class ConversationStop(StrEnum):
    """Why a closed wake is followed by no other in its conversation."""

    QUEUE_EMPTY = "queue-empty"
    PAUSED = "paused"
    PERSON_LEFT = "person-left"
    SCOPE_CHANGED = "scope-changed"
    REMOVED = "removed"


class WaitingReason(StrEnum):
    """Why a runner asking for a sentinel was not given one that has a wake queued."""

    PAUSED = "paused"
    PERSON_LEFT = "person-left"
    NOT_SERVED = "not-served"
    CANNOT_RUN = "cannot-run"
    START_FAILED = "start-failed"
    AGENTS_BUSY = "agents-busy"
    HELD = "held"
    RUNNER_BARRED = "runner-barred"
    NEXT = "next"


#: How a runner may say a wake it started has closed.
RunnerCloseOutcome = Literal[WakeOutcome.FINISHED, WakeOutcome.TIME_LIMIT, WakeOutcome.USAGE_LIMIT]

#: Why a runner may say its conversation ended; ``runner-lost`` is the hub's alone to say.
RunnerEndCause = Literal[
    ConversationEnd.QUEUE_EMPTY,
    ConversationEnd.ROTATED,
    ConversationEnd.HELD_BACK,
    ConversationEnd.PAUSED,
    ConversationEnd.PERSON_LEFT,
    ConversationEnd.TIME_LIMIT,
    ConversationEnd.USAGE_LIMIT,
    ConversationEnd.START_FAILED,
    ConversationEnd.RUNNER_STOPPED,
    ConversationEnd.SCOPE_CHANGED,
    ConversationEnd.REMOVED,
]


class ReportAboutKind(StrEnum):
    """What a report may be about."""

    CHUNK = "chunk"
    PROPOSAL = "proposal"
