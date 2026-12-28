"""Reasons for assigning responsibility for a chunk or cadence."""

from enum import StrEnum


class AccountableCause(StrEnum):
    """Why a person was made the one a record answers to."""

    INGESTED = "ingested"
    PROMOTED = "promoted"
    GROUPED = "grouped"
    CADENCE = "cadence"
    CREATED = "created"
    HANDED_OVER = "handed-over"
    CARRIED_OVER = "carried-over"
