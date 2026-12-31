"""The problem variants the sentinel operations declare beside those every tenant operation does."""

from __future__ import annotations

from winter_fleet.hub.api.problem_declaration import ProblemDeclaration
from winter_fleet.wire.cadence import RevisionConflictProblem
from winter_fleet.wire.config import ConfigMediaTypeUnsupportedProblem
from winter_fleet.wire.project import UnknownProjectProblem
from winter_fleet.wire.sentinel import (
    DefinitionFaultsProblem,
    SentinelNotFoundProblem,
    WakeNotFoundProblem,
    WakeRefusedProblem,
)

_ALL = "/api/sentinels"
_ONE = "/api/sentinels/{sentinel}"
_DEFINITION = f"{_ONE}/definition"
_WAKES = f"{_ONE}/wakes"

#: The operations on one named sentinel, each of which answers ``404`` when the caller sees none of that name.
_NAMED_OPERATIONS = (
    ("GET", _ONE),
    ("GET", _DEFINITION),
    ("PUT", _DEFINITION),
    ("DELETE", _ONE),
    ("POST", f"{_ONE}/pause"),
    ("POST", f"{_ONE}/resume"),
    ("POST", _WAKES),
)

#: Every sentinel operation; each is held behind the ``sentinels`` flag.
SENTINEL_OPERATIONS = (("GET", _ALL), ("PUT", _ALL), *_NAMED_OPERATIONS)

SENTINEL_DECLARATIONS = (
    *(ProblemDeclaration(method, path, 404, SentinelNotFoundProblem) for method, path in _NAMED_OPERATIONS),
    *(
        ProblemDeclaration("PUT", path, status, model)
        for path in (_ALL, _DEFINITION)
        for status, model in ((415, ConfigMediaTypeUnsupportedProblem), (422, DefinitionFaultsProblem))
    ),
    ProblemDeclaration("PUT", _DEFINITION, 409, RevisionConflictProblem),
    ProblemDeclaration("POST", _WAKES, 404, WakeNotFoundProblem),
    ProblemDeclaration("POST", _WAKES, 422, WakeRefusedProblem),
    ProblemDeclaration("POST", _WAKES, 422, UnknownProjectProblem),
)
