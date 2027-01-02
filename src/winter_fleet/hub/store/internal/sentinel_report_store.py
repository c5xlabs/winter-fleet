"""SQLAlchemy adapter for the reports sentinels send (package-private). Instants arrive already stamped
(``bzh:injected-clock``)."""

from __future__ import annotations

from sqlalchemy import and_, or_

from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.domain.sentinels.reports import IWriteReportRepository, NamedReport, ReportFilter, SentinelReport
from winter_fleet.hub.store import schema as s
from winter_fleet.hub.store.scoped import ScopedConnections
from winter_fleet.hub.store.transactions import connection_for

_reports = s.sentinel_reports
_conversations = s.sentinel_conversations
_sentinels = s.sentinels


class SentinelReportStore:
    """Read-write adapter over ``sentinel_reports``, never changing a row."""

    def __init__(self, store: ScopedConnections) -> None:
        self._store = store

    def newest(
        self, selection: ReportFilter, *, projects: frozenset[ProjectId] | None, cursor: str | None, limit: int
    ) -> list[NamedReport]:
        r = _reports.c
        rows = self._store.scope_join(_reports, _sentinels, _sentinels.c.sentinel_id == r.sentinel_id)
        rows = self._store.scope_join(rows, _conversations, _conversations.c.conversation_id == r.conversation_id)
        query = self._store.select(rows, *r, _sentinels.c.name)
        if projects is not None:
            query = query.where(_conversations.c.area_project_id.in_(sorted(projects)))
        if selection.sentinel_id is not None:
            query = query.where(r.sentinel_id == selection.sentinel_id)
        if selection.project_id is not None:
            query = query.where(r.project_id == selection.project_id)
        if selection.about is not None:
            kind, about_id = selection.about
            query = query.where(r.about_kind == kind, r.about_id == about_id)
        with self._store.read("newest_reports") as conn:
            if cursor is not None:
                at = conn.execute(query.with_only_columns(r.at).where(r.report_id == cursor)).scalar_one_or_none()
                if at is None:
                    raise MalformedCursor(cursor)
                query = query.where(or_(r.at < at, and_(r.at == at, r.report_id < cursor)))
            found = conn.execute(query.order_by(r.at.desc(), r.report_id.desc()).limit(limit)).all()
        return [
            NamedReport(
                SentinelReport(
                    report_id=row.report_id,
                    sentinel_id=row.sentinel_id,
                    conversation_id=row.conversation_id,
                    wake_id=row.wake_id,
                    project_id=None if row.project_id is None else ProjectId(row.project_id),
                    about=None if row.about_id is None else (row.about_kind, row.about_id),
                    text=row.text,
                    at=row.at,
                ),
                row.name,
            )
            for row in found
        ]

    def append(self, report: SentinelReport, *, transaction: LockedTransaction) -> None:
        kind, about_id = report.about if report.about is not None else (None, None)
        connection_for(self._store, transaction).execute(
            self._store.insert(_reports).values(
                report_id=report.report_id,
                sentinel_id=report.sentinel_id,
                conversation_id=report.conversation_id,
                wake_id=report.wake_id,
                project_id=report.project_id,
                about_kind=kind,
                about_id=about_id,
                text=report.text,
                at=report.at,
            )
        )


_reports_conform: type[IWriteReportRepository] = SentinelReportStore
