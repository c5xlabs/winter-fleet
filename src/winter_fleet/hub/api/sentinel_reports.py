"""The reports sentinels send their operators: one feed, and the reports about one record.

Only a sentinel sends one, by its conversation's own token. Whoever holds ``fleet:view`` across everything the
conversation may have drawn on reads it; to anyone else it is not there."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import APIRouter, Depends, Query, status

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.instants import iso_utc
from winter_fleet.foundation.sentinels import ReportAboutKind
from winter_fleet.hub.api import problems, problems_garden, problems_sentinels
from winter_fleet.hub.api.access import Access, Located, RequestAccess, anywhere, gate, sentinel_itself
from winter_fleet.hub.api.auth import reject_runner_principal
from winter_fleet.hub.api.auth_session import tenant_bound
from winter_fleet.hub.api.flag_guard import flag_guard
from winter_fleet.hub.api.locators import chunk_located, proposal_located
from winter_fleet.hub.api.narrowed import Viewed
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.api.project_params import ViewedQueryProject, project_ref
from winter_fleet.hub.auth.models import ResolvedIdentity
from winter_fleet.hub.auth.reach import Project, Sentinel
from winter_fleet.hub.domain.chunk.ports.record import IReadChunkRecordRepository
from winter_fleet.hub.domain.garden.proposals.model import IReadGardenProposalRepository
from winter_fleet.hub.domain.kernel.pagination import MalformedCursor
from winter_fleet.hub.domain.projects.model import IReadProjectRepository, ProjectId
from winter_fleet.hub.domain.sentinels.notes import NoWakeInHand, TextTooLong
from winter_fleet.hub.domain.sentinels.reports import (
    About,
    NamedReport,
    ReportFilter,
    ReportReader,
    SentinelReports,
)
from winter_fleet.hub.domain.sentinels.service import SentinelReader
from winter_fleet.hub.scopes.narrowed import NarrowedReads
from winter_fleet.wire.project import ProjectRef
from winter_fleet.wire.sentinel_report import ReportAboutView, ReportView, SentinelReportRequest

router = APIRouter(
    prefix="/api/sentinels",
    tags=["sentinels"],
    dependencies=[Depends(reject_runner_principal), Depends(tenant_bound)],
)


class ReportPages:
    """Reads reports as one caller may and shows them on the wire."""

    def __init__(
        self, access: Access, reader: ReportReader, sentinels: SentinelReader, reads: NarrowedReads, flags: Flags
    ) -> None:
        self._access = access
        self._reader = reader
        self._sentinels = sentinels
        self._reads = reads
        self._flags = flags
        self._seen = access.project_limit(Permission.FLEET_VIEW)

    def feed(
        self, *, sentinel: str | None, project_id: ProjectId | None, about: str | None, cursor: str | None
    ) -> list[ReportView]:
        sentinel_id = None if sentinel is None else self._named(sentinel)
        named = None
        if about is not None:
            kind, _, about_id = about.partition(":")
            named = (kind, about_id)
        try:
            found = self._reader.newest(
                ReportFilter(sentinel_id, project_id, named), projects=self._seen, cursor=cursor
            )
        except MalformedCursor as exc:
            raise ProblemHTTPException(partial(problems.malformed_cursor_problem, exc)) from exc
        return self._views(found)

    def about(self, kind: ReportAboutKind, record_id: str) -> list[ReportView]:
        """The newest reports about one record the caller sees; none while the flag is off."""
        if not self._flags.on("sentinels"):
            return []
        return self._views(self._reader.newest(ReportFilter(about=(kind.value, record_id)), projects=self._seen))

    def _named(self, reference: str) -> str:
        """The id of the sentinel ``reference`` names, or its ``404`` when the caller neither sees it nor reads any
        report of it."""
        found = self._sentinels.find(reference, projects=None)
        if found is not None and (
            found.seen_from(self._seen)
            or self._reader.newest(ReportFilter(sentinel_id=found.sentinel_id), projects=self._seen)
        ):
            return found.sentinel_id
        raise self._access.refusing(
            ProblemHTTPException(partial(problems_sentinels.sentinel_not_found_problem, reference))
        )

    def _views(self, found: Sequence[NamedReport]) -> list[ReportView]:
        if not found:
            return []
        projects = {each.project_id: project_ref(each) for each in self._reads.projects.list_all()}
        return [_view(each, projects) for each in found]


def _seen(access: Access, located: Located | None, missing: ProblemHTTPException) -> ProjectId:
    """The project of a record the caller sees; a hidden one answers ``missing`` as one that does not exist does."""
    if located is None:
        raise missing
    if not access.allows(Permission.FLEET_VIEW, Project(located.project_id)):
        raise access.refusing(missing, Permission.FLEET_VIEW)
    return located.project_id


def _view(named: NamedReport, projects: Mapping[ProjectId, ProjectRef]) -> ReportView:
    report = named.report
    return ReportView(
        report_id=report.report_id,
        at=iso_utc(report.at),
        sentinel_id=report.sentinel_id,
        sentinel_name=named.sentinel,
        conversation_id=report.conversation_id,
        wake_id=report.wake_id,
        project=None if report.project_id is None else projects.get(report.project_id),
        about=None if report.about is None else ReportAboutView(kind=report.about[0], id=report.about[1]),
        text=report.text,
    )


@inject_sync
def _pages(
    access: RequestAccess,
    reader: FromDishka[ReportReader],
    sentinels: FromDishka[SentinelReader],
    reads: Viewed,
    flags: FromDishka[Flags],
) -> ReportPages:
    return ReportPages(access, reader, sentinels, reads, flags)


#: The reports the request's caller may see.
ViewedReports = Annotated[ReportPages, Depends(_pages)]


@router.get(
    "/reports",
    response_model=list[ReportView],
    **flag_guard("sentinels", dependencies=[Depends(gate(Permission.FLEET_VIEW, at=anywhere))]),
)
def list_sentinel_reports(
    pages: ViewedReports,
    sentinel: str | None = None,
    project: ViewedQueryProject = None,
    about: Annotated[str | None, Query(pattern=r"^(chunk|proposal):.+$", max_length=250)] = None,
    cursor: str | None = None,
) -> list[ReportView]:
    """What sentinels told their operators, the newest 50 first. `sentinel` is an id or a name, `about` is
    `chunk:<id>` or `proposal:<id>`, and `cursor` is the id of the last report of the page before."""
    return pages.feed(sentinel=sentinel, project_id=project, about=about, cursor=cursor)


@router.post("/reports", response_model=ReportView, status_code=status.HTTP_201_CREATED, **flag_guard("sentinels"))
@inject_sync
def send_sentinel_report(
    body: SentinelReportRequest,
    caller: Annotated[ResolvedIdentity, Depends(sentinel_itself())],
    access: RequestAccess,
    service: FromDishka[SentinelReports],
    chunks: FromDishka[IReadChunkRecordRepository],
    proposals: FromDishka[IReadGardenProposalRepository],
    projects: FromDishka[IReadProjectRepository],
) -> ReportView:
    """Tell the operators something, at most 8 KiB, from a sentinel's own conversation alone. What it is `about` must be
    a record the sentinel sees."""
    via = caller.via
    assert isinstance(via, Sentinel)  # the gate admits no one else
    about = None
    if body.about is not None:
        kind, named = body.about.kind, body.about.id
        if kind is ReportAboutKind.CHUNK:
            located = chunk_located(chunks, named)
            missing = ProblemHTTPException(partial(problems.chunk_not_found_problem, named))
        else:
            located = proposal_located(proposals, named)
            missing = ProblemHTTPException(
                partial(problems_garden.garden_proposal_not_found_problem, f"unknown garden proposal {named}")
            )
        about = About(kind, named, _seen(access, located, missing))
    try:
        sent = service.send(via, body.text, about, by=caller.principal())
    except TextTooLong as exc:
        raise ProblemHTTPException(partial(problems_sentinels.text_too_long_problem, exc)) from exc
    except NoWakeInHand as exc:
        raise ProblemHTTPException(problems.step_ended_problem) from exc
    return _view(sent, {each.project_id: project_ref(each) for each in projects.list_all()})
