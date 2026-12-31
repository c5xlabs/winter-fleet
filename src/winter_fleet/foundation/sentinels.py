"""The sentinel vocabulary the hub's wire carries."""

from __future__ import annotations

from enum import StrEnum


class SentinelLifetime(StrEnum):
    """What one conversation of a sentinel covers."""

    TENANT = "tenant"
    PROJECT = "project"


class SentinelOutcome(StrEnum):
    """What giving a sentinel's definition did, or on a dry run would do."""

    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
