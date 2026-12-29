"""Hub-wide settings snapshots and their read/write seams."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from winter_fleet.foundation.config_keys import ConfigView
from winter_fleet.foundation.roles import domain_model
from winter_fleet.foundation.settings_record.vocabulary import Change, Door, Entry, FieldChange, Op
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.tenancy import TenantId


@domain_model
@dataclass(frozen=True)
class SettingsAgent:
    tenant: TenantId
    principal: Principal


SettingsActor = str | SettingsAgent


@domain_model
@dataclass(frozen=True)
class HubSettingsSnapshot:
    revision: int
    entries: Mapping[str, Entry]


@domain_model
@dataclass(frozen=True)
class HubSettingsApply:
    """A revision-conditioned settings change and its audit context."""

    change: Change
    if_match: int | None
    door: Door
    actor: SettingsActor
    apply_id: str | None = None


@domain_model
@dataclass(frozen=True)
class HubSettingsChangeEntry:
    """One recorded settings change, read back: what moved, by whom, through which door."""

    revision: int
    recorded_at: datetime
    actor: str
    door: Door
    op: Op
    apply_id: str | None
    diff: tuple[FieldChange, ...]


class IHubSettingsSnapshots(Protocol):
    def snapshot(self) -> HubSettingsSnapshot: ...


class IReadHubSettings(IHubSettingsSnapshots, Protocol):
    def revision(self) -> int: ...


class IReadHubSettingsAdmin(Protocol):
    def view(self) -> tuple[HubSettingsSnapshot, dict[str, tuple[int, datetime, str]]]: ...

    def changes(self, limit: int, before: int | None) -> tuple[list[HubSettingsChangeEntry], int | None]: ...


class IWriteHubSettings(Protocol):
    def seed(self, keys: Sequence[str], file: ConfigView) -> None: ...

    def apply(
        self, change: Change, *, if_match: int | None, door: Door, actor: SettingsActor, apply_id: str | None = None
    ) -> tuple[FieldChange, ...]: ...

    def new_apply_id(self) -> str: ...

    def apply_document(
        self, change: Change, *, actor: SettingsActor, apply_id: str | None, dry_run: bool
    ) -> tuple[FieldChange, ...]: ...
