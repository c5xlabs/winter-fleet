"""The act behind each change of a configured record (``engineering:actors-by-user-id``).

:class:`ConfigActs` derives an act from the change row its record's model decided, so the act names the same record at
the same instant. A field's value never reaches an act: it holds the record's id and name alone."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from winter_fleet.hub.domain.accountability.model import Subject, act_by
from winter_fleet.hub.domain.accountability.ports import IWriteActRepository
from winter_fleet.hub.domain.config.acts import LANDING_ORDER, LANDING_ORDER_VERB, RECORD_VERBS, IRecordConfigActs
from winter_fleet.hub.domain.config.changes import ChangeContext, ConfigChange, RecordKind
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.projects.model import ProjectId


class ConfigActs(IRecordConfigActs):
    """The one recorder of configuration acts."""

    def __init__(self, acts: IWriteActRepository) -> None:
        self._acts = acts

    def record(
        self,
        ctx: ChangeContext,
        change: ConfigChange,
        name: str,
        *,
        transaction: LockedTransaction,
    ) -> None:
        if ctx.principal is None:
            return
        act = act_by(
            ctx.principal,
            f"{change.record_kind.value}.{change.op.value}",
            RECORD_VERBS[change.record_kind],
            Subject(change.record_kind.value, change.record_key, name),
            project_id=None if change.project_id is None else ProjectId(change.project_id),
            chunk_id=None,
            at=change.recorded_at,
            act_id=change.act_id,
        )
        self._acts.record(act, transaction=transaction)

    def record_each(
        self, ctx: ChangeContext, changes: Iterable[tuple[ConfigChange, str]], *, transaction: LockedTransaction
    ) -> None:
        first: dict[tuple[RecordKind, str, str | None], ConfigChange] = {}
        names: dict[tuple[RecordKind, str, str | None], str] = {}
        for change, name in changes:
            key = (change.record_kind, change.record_key, change.project_id)
            first.setdefault(key, change)
            names[key] = name
        for key, change in first.items():
            self.record(ctx, change, names[key], transaction=transaction)

    def record_landing_order(
        self, ctx: ChangeContext, project_id: str, project: str, *, at: datetime, transaction: LockedTransaction
    ) -> None:
        if ctx.principal is None:
            return
        act = act_by(
            ctx.principal,
            f"{LANDING_ORDER}.edit",
            LANDING_ORDER_VERB,
            Subject(LANDING_ORDER, project_id, project),
            project_id=ProjectId(project_id),
            chunk_id=None,
            at=at,
        )
        self._acts.record(act, transaction=transaction)
