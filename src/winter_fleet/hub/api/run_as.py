"""Request-scoped run-as selection shared by chunks and cadences."""

from dataclasses import dataclass
from functools import cached_property
from typing import Annotated

from dishka.integrations.fastapi import FromDishka, inject_sync
from fastapi import Depends

from winter_fleet.foundation.flags import Flags
from winter_fleet.hub.api.access import RequestAccess
from winter_fleet.hub.api.grant_problems import grant_refused
from winter_fleet.hub.api.members import tenant_of
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.hub.auth.automation import AutomationIdentities
from winter_fleet.hub.auth.grants import may_act_as
from winter_fleet.hub.auth.memberships import TenantMembers
from winter_fleet.hub.auth.reach import AutomationIdentity, Principal, Project, Session
from winter_fleet.hub.auth.run_as import MayNotRunAs, RunAs, choice_refusal
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction
from winter_fleet.hub.tenancy import TenantId
from winter_fleet.wire.act import IdentityRef
from winter_fleet.wire.run_as import MAY_NOT_RUN_AS, MayNotRunAsProblem, RunAsRequest, RunAsView


def may_not_run_as(refusal: MayNotRunAs) -> ProblemHTTPException:
    area = (
        refusal.area.project_id if isinstance(refusal.area, Project) else "hub" if refusal.area == "hub" else "tenant"
    )

    def problem(*, instance: str) -> MayNotRunAsProblem:
        return MayNotRunAsProblem(
            type=MAY_NOT_RUN_AS,
            title="May not run as requested",
            status=403,
            instance=instance,
            detail=f"Missing {refusal.verb.value} in {area}.",
            verb=refusal.verb.value,
            area=area,
        )

    return ProblemHTTPException(problem)


def run_as_view(kind: str, identity_id: str | None, identity: AutomationIdentity | None) -> RunAsView:
    if identity_id is None:
        return RunAsView(kind=kind)
    return RunAsView(
        kind=kind, identity=IdentityRef(identity_id=identity_id, name=identity.name if identity else identity_id)
    )


@dataclass(frozen=True)
class RunAsAccess:
    enabled: bool
    tenant: TenantId
    by: Principal
    service: AutomationIdentities
    members: TenantMembers

    @cached_property
    def identities(self) -> dict[str, AutomationIdentity]:
        return self.service.identities(self.tenant)

    def named(self, name: str, *, identity_only: bool = False) -> RunAsRequest:
        if not self.enabled or (not identity_only and name == "builder"):
            return RunAsRequest(kind="builder")
        if not identity_only and name == "person":
            return RunAsRequest(kind="person")
        for identity in self.identities.values():
            if identity.name == name:
                return RunAsRequest(kind="identity", identity_id=identity.identity_id)
        raise grant_refused(404, "Identity not found.")

    def authorize(
        self,
        request: RunAsRequest | None,
        answers_to: str | None = None,
        *,
        transaction: LockedTransaction | None = None,
    ) -> tuple[str, str | None]:
        if not self.enabled or request is None or request.kind == "builder":
            return "builder", None
        choice: RunAs
        person = self.by
        if request.kind == "identity":
            assert request.identity_id is not None
            identity = (
                self.identities.get(request.identity_id)
                if transaction is None
                else self.service.find(self.tenant, request.identity_id, transaction=transaction)
            )
            if identity is None:
                raise grant_refused(404, "Identity not found.")
            choice = identity
        else:
            choice = "person"
            if answers_to not in (None, self.by.user_id) or self.delegated():
                person = self.members.person(self.tenant, answers_to or self.by.user_id, transaction=transaction)
        if refused := choice_refusal(self.by, choice, person):
            raise may_not_run_as(refused)
        return request.kind, request.identity_id

    def delegated(self) -> bool:
        return self.by.identity is not None or self.by.via != Session()

    def promoting(self, kind: str, identity_id: str | None) -> None:
        if self.enabled and self.delegated():
            self.authorize(RunAsRequest.model_validate({"kind": kind, "identity_id": identity_id}))

    def view(self, kind: str, identity_id: str | None) -> RunAsView:
        if not self.enabled:
            return RunAsView()
        return run_as_view(kind, identity_id, self.identities.get(identity_id) if identity_id else None)

    def options(self) -> list[RunAsView]:
        options = [RunAsView()]
        if not self.delegated() or not choice_refusal(
            self.by, "person", self.members.person(self.tenant, self.by.user_id)
        ):
            options.append(RunAsView(kind="person"))
        return options + [
            self.view("identity", item.identity_id) for item in self.identities.values() if may_act_as(self.by, item)
        ]


@inject_sync
def run_as_access(
    access: RequestAccess,
    flags: FromDishka[Flags],
    service: FromDishka[AutomationIdentities],
    members: FromDishka[TenantMembers],
) -> RunAsAccess:
    return RunAsAccess(
        flags.on("agent-access"), tenant_of(access.identity), access.identity.principal(), service, members
    )


RequestRunAs = Annotated[RunAsAccess, Depends(run_as_access)]
