"""The verb each change of a configuration document asks for, and where: what a declarative apply is judged by, once it
is planned and before its transaction opens (``bzh:config-apply``).

:data:`AREA_OF` names an area for every :class:`~winter_fleet.hub.domain.config.changes.RecordKind`; a census test fails
a kind it leaves out. A record the document leaves unchanged plans no write, so it asks nothing."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.foundation.roles import domain_model
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.cadence.model import Cadence
from winter_fleet.hub.domain.config.acts import LANDING_ORDER_VERB, RECORD_VERBS
from winter_fleet.hub.domain.config.apply import (
    CADENCES_SECTION,
    CREDENTIALS_SECTION,
    FORGES_SECTION,
    PROJECTS_SECTION,
    REPOSITORIES_SECTION,
    ROUTINES_SECTION,
    SCOPES_SECTION,
    SECRETS_SECTION,
    SETTINGS_SECTION,
    URGENCIES_SECTION,
    URGENCY_ORDER_SECTION,
    WORK_SOURCES_SECTION,
    ApplyPlan,
    PlannedWrite,
)
from winter_fleet.hub.domain.config.changes import ChangeOp, RecordKind
from winter_fleet.hub.domain.config.repositories import ConfiguredRepository, RepositorySlug
from winter_fleet.hub.domain.config.work_sources import ConfiguredWorkSource, WorkSourceSlug
from winter_fleet.hub.domain.config_apply.entries import DocumentEntries
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.domain.kernel.unset import UNSET
from winter_fleet.hub.domain.projects.model import Project, ProjectId, ProjectSlug


class ChangeArea(Enum):
    """Where a change's verb must be held. A change adds a record by creating it, or by relinking an unlinked source or
    repository."""

    #: Across the tenant.
    TENANT = auto()
    #: In the project whose record changes.
    PROJECT = auto()
    #: In that project, but across the tenant to add the record to it.
    PROJECT_UNLESS_ADDED = auto()


#: Where the verb a write of each kind of record asks for (:data:`~winter_fleet.hub.domain.config.acts.RECORD_VERBS`)
#: must be held; :data:`PROMOTING_VERB` is asked beside a cadence's.
AREA_OF: Mapping[RecordKind, ChangeArea] = {
    RecordKind.WORK_SOURCE: ChangeArea.TENANT,
    RecordKind.SECRET: ChangeArea.TENANT,
    RecordKind.REPOSITORY: ChangeArea.TENANT,
    RecordKind.FORGE: ChangeArea.TENANT,
    RecordKind.CREDENTIAL: ChangeArea.TENANT,
    RecordKind.REPOSITORY_CHECKS: ChangeArea.TENANT,
    RecordKind.URGENCY: ChangeArea.TENANT,
    RecordKind.URGENCY_ORDER: ChangeArea.TENANT,
    RecordKind.TENANT_SETTINGS: ChangeArea.TENANT,
    RecordKind.PROJECT: ChangeArea.PROJECT_UNLESS_ADDED,
    RecordKind.PROJECT_SOURCE_LINK: ChangeArea.PROJECT_UNLESS_ADDED,
    RecordKind.PROJECT_REPOSITORY_LINK: ChangeArea.PROJECT_UNLESS_ADDED,
    RecordKind.WORKSPACE_CHECKS: ChangeArea.PROJECT,
    RecordKind.LINK_CHECKS: ChangeArea.PROJECT,
    RecordKind.SCOPE: ChangeArea.PROJECT,
    RecordKind.ROUTINE: ChangeArea.PROJECT,
    RecordKind.CADENCE: ChangeArea.PROJECT,
}

#: The verb a write leaving a cadence promoting its runs also asks for in its project.
PROMOTING_VERB = Permission.CHUNK_CONTROL


@domain_model
@dataclass(frozen=True)
class NeededVerb:
    """A verb the applier lacks for one entry of the document: the entry's section and key, the verb, and the slug of
    the project it is needed in, ``None`` for across the tenant."""

    section: str
    key: str
    verb: Permission
    project: str | None


class ApplyVerbsNeeded(PermissionError):
    """The applier lacks a verb some change of the document asks for; ``needed`` lists those found missing, only
    the withheld entries' when the rest could not be planned. Nothing is written."""

    def __init__(self, needed: Iterable[NeededVerb]) -> None:
        self.needed = tuple(dict.fromkeys(needed))
        super().__init__(", ".join(f"{n.verb} for {n.section} {n.key}" for n in self.needed))


class IReachedProjects(Protocol):
    """The projects an applier may name. One hidden from them is absent, as a missing one is."""

    def list_all(self) -> list[Project]: ...

    def get_by_former_slug(self, slug: ProjectSlug) -> Project | None: ...


class IReachedRepositories(Protocol):
    """The repositories an applier may name, as :class:`IReachedProjects` holds the projects."""

    def list_all(self, *, include_retired: bool) -> list[ConfiguredRepository]: ...

    def get_by_former_slug(self, slug: RepositorySlug) -> ConfiguredRepository | None: ...


class IReachedWorkSources(Protocol):
    """The work sources an applier may name, as :class:`IReachedProjects` holds the projects."""

    def list_all(self, *, include_retired: bool) -> list[ConfiguredWorkSource]: ...

    def get_by_former_slug(self, slug: WorkSourceSlug) -> ConfiguredWorkSource | None: ...


@dataclass(frozen=True)
class Applier:
    """Who applies a document: whether they hold a verb in a project (``None`` for across the tenant),
    and the projects, repositories and work sources they may name."""

    principal: Principal
    holds: Callable[[Permission, ProjectId | None], bool]
    check_work: Callable[[PlannedWrite, LockedTransaction], None]
    projects: IReachedProjects
    repositories: IReachedRepositories
    work_sources: IReachedWorkSources

    def opens_tenant_sections(self) -> bool:
        """Whether they may read or change the tenant's forges, credentials, secrets and settings."""
        return self.holds(Permission.FLEET_VIEW, None) or self.holds(Permission.CONFIG_EDIT, None)


@domain_model
@dataclass(frozen=True)
class Withheld:
    """A document split for an applier who may neither read nor change the tenant's own records: ``entries`` is what
    is left to plan, and ``needed`` what each entry taken out lacks."""

    entries: DocumentEntries
    needed: tuple[NeededVerb, ...] = ()


def withhold(entries: DocumentEntries, applier: Applier) -> Withheld:
    """``entries`` without those ``applier`` is refused before any name in them is looked up.

    An applier who may neither read nor change the tenant's own records is refused every forge, credential, secret and
    setting, and every repository and work source, whose entry names its forge, whether or not what they name exists."""
    urgencies = entries.urgencies
    settings_hidden = replace(urgencies, default_urgency=UNSET, default_graph=UNSET, max_key_lifetime_days=UNSET)
    if applier.opens_tenant_sections():
        # Even an unchanged declaration would disclose the limit to a viewer who guessed it.
        if urgencies.max_key_lifetime_days is not UNSET and not applier.holds(Permission.CONFIG_EDIT, None):
            needed = NeededVerb(SETTINGS_SECTION, SETTINGS_SECTION, Permission.CONFIG_EDIT, None)
            return Withheld(replace(entries, urgencies=settings_hidden), (needed,))
        return Withheld(entries)
    states_settings = urgencies.states_settings()
    kept = replace(
        entries,
        secrets=(),
        forges=(),
        credentials=(),
        work_sources=(),
        repositories=(),
        urgencies=settings_hidden,
    )
    named = [
        *((SECRETS_SECTION, name) for name in entries.secrets),
        *((FORGES_SECTION, e.slug) for e in entries.forges),
        *((CREDENTIALS_SECTION, e.slug) for e in entries.credentials),
        *((WORK_SOURCES_SECTION, e.slug) for e in entries.work_sources),
        *((REPOSITORIES_SECTION, e.slug) for e in entries.repositories),
        *([(SETTINGS_SECTION, SETTINGS_SECTION)] if states_settings else []),
    ]
    return Withheld(kept, tuple(NeededVerb(section, key, Permission.CONFIG_EDIT, None) for section, key in named))


def verbs_lacking(
    plan: ApplyPlan, entries: DocumentEntries, applier: Applier, projects: Iterable[Project]
) -> tuple[NeededVerb, ...]:
    """Every verb ``applier`` lacks for a change ``plan`` holds, the landing order included. ``entries`` is the document
    the plan was made from, and ``projects`` the projects as it leaves them."""
    slugs = {project.project_id: project.slug for project in projects}
    asked: list[tuple[str, int, Permission, ProjectId | None]] = []
    for write in plan.writes:
        verb, area = _asked_by(write)
        asked.append((write.section, write.index, verb, area))
    # A cadence's enable and edit are two writes: only how the last one leaves it says whether it promotes.
    left = {(w.section, w.index): w.record for w in plan.writes if isinstance(w.record, Cadence)}
    asked.extend(
        (section, index, PROMOTING_VERB, ProjectId(cadence.project_id))
        for (section, index), cadence in left.items()
        if cadence.admits()
    )
    asked.extend((p.section, p.index, LANDING_ORDER_VERB, ProjectId(p.project_id)) for p in plan.positions)
    return tuple(
        NeededVerb(section, _entry_key(entries, section, index), verb, None if area is None else slugs[area])
        for section, index, verb, area in asked
        if not applier.holds(verb, area)
    )


def _asked_by(write: PlannedWrite) -> tuple[Permission, ProjectId | None]:
    """The verb ``write`` asks for, and the id of the project it must be held in — ``None`` across the tenant."""
    change = write.change
    verb, area = RECORD_VERBS[change.record_kind], AREA_OF[change.record_kind]
    added = change.op in (ChangeOp.CREATE, ChangeOp.ENABLE)
    if area is ChangeArea.TENANT or (area is ChangeArea.PROJECT_UNLESS_ADDED and added):
        return verb, None
    assert change.project_id is not None
    return verb, ProjectId(change.project_id)


def _entry_key(entries: DocumentEntries, section: str, index: int) -> str:
    """What the document calls the entry at ``index`` of ``section``: its slug, else its name; a section that is one
    entry is called by its own name."""
    if section in (URGENCY_ORDER_SECTION, SETTINGS_SECTION):
        return section
    if section == ROUTINES_SECTION:
        routine = entries.routines[index]
        return routine.slug or routine.name or ""
    keys: Mapping[str, Callable[[], str | None]] = {
        FORGES_SECTION: lambda: entries.forges[index].slug,
        CREDENTIALS_SECTION: lambda: entries.credentials[index].slug,
        WORK_SOURCES_SECTION: lambda: entries.work_sources[index].slug,
        REPOSITORIES_SECTION: lambda: entries.repositories[index].slug,
        PROJECTS_SECTION: lambda: entries.projects[index].slug,
        URGENCIES_SECTION: lambda: entries.urgencies.urgencies[index].slug,
        SCOPES_SECTION: lambda: entries.scopes[index].name,
        CADENCES_SECTION: lambda: entries.cadences[index].shape.slug,
    }
    return keys[section]() or ""
