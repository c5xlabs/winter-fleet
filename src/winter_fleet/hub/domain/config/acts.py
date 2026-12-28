"""What a change of a configured record asks of the act behind it (``engineering:actors-by-user-id``): the verb each
kind of record is changed under, and the port the change's unit records the act through."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol

from winter_fleet.auth_core import Permission
from winter_fleet.hub.domain.config.changes import ChangeContext, ConfigChange, RecordKind
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction

#: The verb a write of each kind of record asks for.
RECORD_VERBS: Mapping[RecordKind, Permission] = MappingProxyType(
    {
        RecordKind.WORK_SOURCE: Permission.CONFIG_EDIT,
        RecordKind.SECRET: Permission.CONFIG_EDIT,
        RecordKind.REPOSITORY: Permission.CONFIG_EDIT,
        RecordKind.FORGE: Permission.CONFIG_EDIT,
        RecordKind.CREDENTIAL: Permission.CONFIG_EDIT,
        RecordKind.REPOSITORY_CHECKS: Permission.CONFIG_EDIT,
        RecordKind.URGENCY: Permission.CONFIG_EDIT,
        RecordKind.URGENCY_ORDER: Permission.CONFIG_EDIT,
        RecordKind.TENANT_SETTINGS: Permission.CONFIG_EDIT,
        RecordKind.PROJECT: Permission.PROJECT_EDIT,
        RecordKind.PROJECT_SOURCE_LINK: Permission.LINK_EDIT,
        RecordKind.PROJECT_REPOSITORY_LINK: Permission.LINK_EDIT,
        RecordKind.WORKSPACE_CHECKS: Permission.PROJECT_EDIT,
        RecordKind.LINK_CHECKS: Permission.LINK_EDIT,
        RecordKind.SCOPE: Permission.ROUTINE_EDIT,
        RecordKind.ROUTINE: Permission.ROUTINE_EDIT,
        RecordKind.CADENCE: Permission.CADENCE_EDIT,
    }
)

#: The verb a landing order asks for. Its positions are planned beside a document's writes and are none.
LANDING_ORDER_VERB: Final = Permission.LINK_EDIT

#: ``Subject.kind`` of a project's landing order, which is no revisioned record of its own.
LANDING_ORDER: Final = "landing_order"


class IRecordConfigActs(Protocol):
    """Records who changed a configured record, in the unit that changes it. A write the hub makes for nobody — an
    import, a new tenant's seeds, a review's mint — carries no principal and records none."""

    def record(self, ctx: ChangeContext, change: ConfigChange, name: str, *, transaction: LockedTransaction) -> None:
        """Record ``change`` as ``ctx``'s act on the record it names, called ``name``, under the id ``change``
        carries."""
        ...

    def record_each(
        self, ctx: ChangeContext, changes: Iterable[tuple[ConfigChange, str]], *, transaction: LockedTransaction
    ) -> None:
        """Record one act for each record ``changes`` touch, each beside the record's name. A record changed twice — a
        retired one enabled and then edited — takes its first change's act under the name its last one leaves."""
        ...

    def record_landing_order(
        self, ctx: ChangeContext, project_id: str, project: str, *, at: datetime, transaction: LockedTransaction
    ) -> None:
        """Record that ``ctx`` moved the landing order of the project ``project_id``, whose slug is ``project``."""
        ...
