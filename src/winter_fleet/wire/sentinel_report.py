"""The bodies of the reports sentinels send their operators."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from winter_fleet.foundation.sentinels import ReportAboutKind
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel_notes import StorableText


class ReportAboutRequest(BaseModel):
    """The record a report is about."""

    model_config = ConfigDict(extra="forbid")

    kind: ReportAboutKind
    id: str = Field(min_length=1, max_length=200)


class SentinelReportRequest(BaseModel):
    """What the sentinel tells its operators, and what it is about, if any one record."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[StorableText, Field(min_length=1)]
    about: ReportAboutRequest | None = None


class ReportAboutView(WireModel):
    """The record a report is about: a ``chunk`` or a ``proposal``, by id."""

    kind: str
    id: str


class ReportView(WireModel):
    """One report, sent from ``conversation_id`` in the event ``wake_id``. ``sentinel_name`` is the sentinel's now.
    ``project`` is that of what it is about, else of the event, ``null`` when neither is in one."""

    report_id: str
    at: str
    sentinel_id: str
    sentinel_name: str
    conversation_id: str
    wake_id: str
    project: ProjectRef | None = None
    about: ReportAboutView | None = None
    text: str
