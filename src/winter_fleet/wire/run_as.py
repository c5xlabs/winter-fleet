"""How queued work acts on the hub."""

from typing import Final, Literal, Self

from pydantic import BaseModel, model_validator

from winter_fleet.foundation.run_as import RunAsKind
from winter_fleet.wire.act import IdentityRef
from winter_fleet.wire.base import WireModel
from winter_fleet.wire.problem import ProblemDetails


class RunAsRequest(BaseModel):
    kind: RunAsKind
    identity_id: str | None = None

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if (self.kind == "identity") != (self.identity_id is not None) or self.identity_id == "":
            raise ValueError("identity_id is required exactly for identity")
        return self


class RunAsGraphView(WireModel):
    """The default graph's acting nodes and outgoing graph names, even before its first mint."""

    name: str
    steps: list[str]
    targets: list[str]


class RunAsView(WireModel):
    kind: str = "builder"
    identity: IdentityRef | None = None


class MayNotRunAsProblem(ProblemDetails[Literal["urn:blizzard:problem:may-not-run-as"]]):
    verb: str
    area: str


class OutrankedByWorkProblem(ProblemDetails[Literal["urn:blizzard:problem:outranked-by-work"]]):
    run_as: str
    verb: str
    area: str


OUTRANKED_BY_WORK: Final = "urn:blizzard:problem:outranked-by-work"
MAY_NOT_RUN_AS: Final = "urn:blizzard:problem:may-not-run-as"
RUN_AS_PROBLEM_TYPES: frozenset[str] = frozenset({MAY_NOT_RUN_AS, OUTRANKED_BY_WORK})
