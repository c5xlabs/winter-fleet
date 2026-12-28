"""``ProjectAuthoring`` — the one writer of projects and their links.

Every verb takes the records the edge resolved (``bzh:domain-takes-objects``), asks the record's model for the change,
and hands it to the write repository with the record write, recording the caller's act in the same unit. A write that
changes nothing writes nothing, its act included."""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager, suppress

from winter_fleet.foundation.clock import IClock
from winter_fleet.hub.domain.config.acts import IRecordConfigActs
from winter_fleet.hub.domain.config.changes import ChangeContext, ConfigChange
from winter_fleet.hub.domain.config.repositories import ConfiguredRepository
from winter_fleet.hub.domain.config.work_sources import ConfiguredWorkSource
from winter_fleet.hub.domain.kernel.transactions import IHubTransactions, LockedTransaction
from winter_fleet.hub.domain.kernel.unset import UnsetType
from winter_fleet.hub.domain.projects.color import ColorPick, decide_color
from winter_fleet.hub.domain.projects.links import IWriteProjectLinks, RepositoryLink, SourceLink
from winter_fleet.hub.domain.projects.model import IWriteProjectRepository, Project, ProjectEdit
from winter_fleet.hub.domain.projects.order import (
    LANDING_ORDER_ATTEMPTS,
    IWriteProjectPositions,
    LandingOrderConflict,
    PositionFact,
    RankedLink,
    move,
    whole_order,
)


class ProjectAuthoring:
    def __init__(
        self,
        *,
        projects: IWriteProjectRepository,
        links: IWriteProjectLinks,
        positions: IWriteProjectPositions,
        pick: ColorPick,
        clock: IClock,
        transactions: IHubTransactions,
        acts: IRecordConfigActs,
    ) -> None:
        self._transactions = transactions
        self._acts = acts
        self._projects = projects
        self._pick = pick
        self._links = links
        self._positions = positions
        self._clock = clock

    @contextmanager
    def _unit(
        self, ctx: ChangeContext, change: ConfigChange, record: Project | SourceLink | RepositoryLink
    ) -> Generator[LockedTransaction]:
        """Record the act after the write. A link's target can be renamed independently of the link revision,
        so resolve its slug in this unit rather than using the route's snapshot."""
        lock = None if isinstance(record, Project) else record.lock()
        with self._transactions.begin() as unit:
            transaction = unit.lock_set(keys=[] if lock is None else [lock])
            yield transaction
            name = (
                record.slug if isinstance(record, Project) else self._links.target_slug(record, transaction=transaction)
            )
            self._acts.record(ctx, change, name, transaction=transaction)

    # --- Projects ----------------------------------------------------------------

    def create(
        self, slug: str, name: str | None, ctx: ChangeContext, *, description: str = "", color: str | None = None
    ) -> Project:
        """With no ``name`` stated, the project is named by its slug; with no ``color``, it takes the tenant's
        least-used one."""
        decided = decide_color(color, lambda: (project.color for project in self._projects.list_all()), self._pick)
        record, change = Project.new(slug, name, decided, ctx, at=self._clock.now(), description=description)
        with self._unit(ctx, change, record) as transaction:
            return self._projects.create(record, change=change, transaction=transaction)

    def edit(self, record: Project, edit: ProjectEdit, ctx: ChangeContext, *, if_match: int | None = None) -> Project:
        """A slug change moves the slug the project leaves into its former slugs, in the same write."""
        decided = record.edit(edit, ctx, if_match=if_match, at=self._clock.now())
        if decided is None:
            return record
        edited, change = decided
        with self._unit(ctx, change, edited) as transaction:
            return self._projects.update(
                edited,
                from_revision=record.revision,
                left_slug=record.slug_left_for(edited),
                change=change,
                transaction=transaction,
            )

    # --- Source links ------------------------------------------------------------

    def link_source(
        self, project: Project, source: ConfiguredWorkSource, ctx: ChangeContext, *, if_match: int | None = None
    ) -> SourceLink:
        """Link ``project`` to ``source`` — a first link, or a relink of one it unlinked; a standing link is left as
        it is. A retired source may be linked, and a linked source may be retired."""
        now = self._clock.now()
        stored = self._links.source_link(project.project_id, source.work_source_id)
        if stored is None:
            link, change = SourceLink.new(project, source.work_source_id, ctx, at=now)
            with self._unit(ctx, change, link) as transaction:
                return self._links.create_source_link(link, change=change, transaction=transaction)
        decided = stored.relink(ctx, if_match=if_match, at=now)
        if decided is None:
            return stored
        moved, change = decided
        with self._unit(ctx, change, moved) as transaction:
            return self._links.record_source_link(
                moved, from_revision=stored.revision, change=change, transaction=transaction
            )

    def unlink_source(
        self, link: SourceLink, source: ConfiguredWorkSource, ctx: ChangeContext, *, if_match: int | None = None
    ) -> SourceLink:
        """Unlink ``link``, whose source is ``source``."""
        decided = link.unlink(ctx, if_match=if_match, at=self._clock.now())
        if decided is None:
            return link
        moved, change = decided
        with self._unit(ctx, change, moved) as transaction:
            return self._links.record_source_link(
                moved, from_revision=link.revision, change=change, transaction=transaction
            )

    # --- Repository links --------------------------------------------------------

    def link_repository(
        self, project: Project, repository: ConfiguredRepository, ctx: ChangeContext, *, if_match: int | None = None
    ) -> RepositoryLink:
        """Link ``project`` to ``repository`` — a first link, or a relink of one it unlinked; a standing link is left
        as it is. A retired repository may be linked, and a linked repository may be retired."""
        now = self._clock.now()
        stored = self._links.repository_link(project.project_id, repository.repository_id)
        if stored is None:
            link, change = RepositoryLink.new(project, repository.repository_id, ctx, at=now)
            with self._unit(ctx, change, link) as transaction:
                return self._links.create_repository_link(link, change=change, transaction=transaction)
        decided = stored.relink(ctx, if_match=if_match, at=now)
        if decided is None:
            return stored
        moved, change = decided
        with self._unit(ctx, change, moved) as transaction:
            return self._links.record_repository_link(
                moved, from_revision=stored.revision, change=change, transaction=transaction
            )

    def unlink_repository(
        self,
        link: RepositoryLink,
        repository: ConfiguredRepository,
        ctx: ChangeContext,
        *,
        if_match: int | None = None,
    ) -> RepositoryLink:
        """Unlink ``link``, whose repository is ``repository``."""
        decided = link.unlink(ctx, if_match=if_match, at=self._clock.now())
        if decided is None:
            return link
        moved, change = decided
        with self._unit(ctx, change, moved) as transaction:
            return self._links.record_repository_link(
                moved, from_revision=link.revision, change=change, transaction=transaction
            )

    def set_base_branch(
        self,
        link: RepositoryLink,
        repository: ConfiguredRepository,
        base_branch: str | None | UnsetType,
        ctx: ChangeContext,
        *,
        if_match: int | None = None,
    ) -> RepositoryLink:
        """Name ``link``'s own integration branch, or clear it with ``None`` so the link inherits its repository's
        again; :data:`UNSET` leaves it. An edit that changes nothing writes nothing, its revision still checked.
        :class:`ConfigFieldError` on ``base_branch`` for a name that is no git branch name."""
        decided = link.set_base_branch(base_branch, ctx, if_match=if_match, at=self._clock.now())
        if decided is None:
            return link
        moved, change = decided
        with self._unit(ctx, change, moved) as transaction:
            return self._links.record_repository_link(
                moved, from_revision=link.revision, change=change, transaction=transaction
            )

    # --- Landing order -----------------------------------------------------------

    def order_repositories(
        self, project: Project, repositories: Sequence[ConfiguredRepository], ctx: ChangeContext
    ) -> list[RankedLink]:
        """Rank ``repositories`` ``1.0``, ``2.0``, … in the order given and every other repository ``project`` links
        unranked; answers the project's links in their new order. ``repository_not_linked`` for a repository the
        project does not link."""
        ordered = [repository.repository_id for repository in repositories]
        return self._record(project, lambda links: whole_order(links, ordered, project=project.slug), ctx)

    def position_repository(
        self,
        project: Project,
        repository: ConfiguredRepository,
        ctx: ChangeContext,
        *,
        after: ConfiguredRepository | None = None,
        unranked: bool = False,
    ) -> list[RankedLink]:
        """Move ``repository`` to unranked, or to just after the ranked ``after`` — to the front when ``after`` is
        ``None`` — renumbering the ranked repositories first when no midpoint is left; answers the project's links in
        their new order. ``repository_not_linked`` for a repository the project does not link."""
        return self._record(
            project,
            lambda links: move(
                links,
                repository.repository_id,
                after=None if after is None else after.repository_id,
                unranked=unranked,
                project=project.slug,
            ),
            ctx,
        )

    def _record(
        self,
        project: Project,
        plan: Callable[[Sequence[RankedLink]], Sequence[PositionFact]],
        ctx: ChangeContext,
    ) -> list[RankedLink]:
        """Land the facts ``plan`` decides on the project's landing order, re-reading and re-planning when a
        competitor's write lands between the read and the write; :class:`LandingOrderConflict` once
        :data:`LANDING_ORDER_ATTEMPTS` run out."""
        for _ in range(LANDING_ORDER_ATTEMPTS - 1):
            with suppress(LandingOrderConflict):
                return self._land(project, plan, ctx)
        return self._land(project, plan, ctx)

    def _land(
        self,
        project: Project,
        plan: Callable[[Sequence[RankedLink]], Sequence[PositionFact]],
        ctx: ChangeContext,
    ) -> list[RankedLink]:
        """Plan on the landing order as read and write conditioned on its sequence; answers the links in the order
        this write left them."""
        order = self._positions.landing_links(project.project_id)
        facts = plan(order.links)
        if facts:
            at = self._clock.now()
            with self._transactions.begin() as unit:
                transaction = unit.lock_set()
                self._positions.record_positions(
                    project.project_id, facts, from_seq=order.seq, at=at, by=ctx.actor, transaction=transaction
                )
                current = self._projects.get(project.project_id, transaction=transaction)
                assert current is not None
                self._acts.record_landing_order(ctx, project.project_id, current.slug, at=at, transaction=transaction)
        return order.after(facts)
