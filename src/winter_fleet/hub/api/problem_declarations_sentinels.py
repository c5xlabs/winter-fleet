"""The problem variants the sentinel operations declare beside those every tenant operation does."""

from __future__ import annotations

from winter_fleet.hub.api.problem_declaration import ProblemDeclaration
from winter_fleet.wire.cadence import RevisionConflictProblem
from winter_fleet.wire.chunk import ChunkNotFoundProblem
from winter_fleet.wire.config import ConfigMediaTypeUnsupportedProblem
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.garden_proposal import GardenProposalNotFoundProblem
from winter_fleet.wire.project import UnknownProjectProblem
from winter_fleet.wire.route import MalformedCursorProblem
from winter_fleet.wire.sentinel import (
    DefinitionFaultsProblem,
    SentinelNotFoundProblem,
    WakeNotFoundProblem,
    WakeRefusedProblem,
)
from winter_fleet.wire.sentinel_conversation import SentinelConversationNotFoundProblem
from winter_fleet.wire.sentinel_lease import (
    ConversationNotFoundProblem,
    InvocationTooLateProblem,
    LeaseLostProblem,
    TurnsTooLateProblem,
    WakeNotInHandProblem,
)
from winter_fleet.wire.sentinel_notes import (
    NotesNotFoundProblem,
    NotesRevisionConflictProblem,
    NotesSeatRefusedProblem,
    SentinelTextTooLongProblem,
)

_ALL = "/api/sentinels"
_ONE = "/api/sentinels/{sentinel}"
_DEFINITION = f"{_ONE}/definition"
_WAKES = f"{_ONE}/wakes"
_CONVERSATIONS = f"{_ONE}/conversations"
_NOTES = f"{_ONE}/notes"
_REPORTS = f"{_ALL}/reports"
_READ = f"{_ALL}/conversations/{{conversation_id}}"

#: The operations on one named sentinel, each of which answers ``404`` when the caller sees none of that name.
_NAMED_OPERATIONS = (
    ("GET", _CONVERSATIONS),
    ("GET", _NOTES),
    ("PUT", _NOTES),
    ("GET", _ONE),
    ("GET", _DEFINITION),
    ("PUT", _DEFINITION),
    ("DELETE", _ONE),
    ("POST", f"{_ONE}/pause"),
    ("POST", f"{_ONE}/resume"),
    ("POST", _WAKES),
)

#: Every sentinel operation; each is held behind the ``sentinels`` flag.
SENTINEL_OPERATIONS = (
    ("GET", _ALL),
    ("PUT", _ALL),
    ("GET", _READ),
    ("GET", _REPORTS),
    ("POST", _REPORTS),
    *_NAMED_OPERATIONS,
)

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
    ProblemDeclaration("GET", _READ, 404, SentinelConversationNotFoundProblem),
    ProblemDeclaration("GET", _CONVERSATIONS, 422, MalformedCursorProblem),
    ProblemDeclaration("GET", _CONVERSATIONS, 422, UnknownProjectProblem),
    ProblemDeclaration("GET", _NOTES, 404, NotesNotFoundProblem),
    *(
        ProblemDeclaration(method, _NOTES, 422, model)
        for method in ("GET", "PUT")
        for model in (NotesSeatRefusedProblem, UnknownProjectProblem)
    ),
    ProblemDeclaration("PUT", _NOTES, 409, NotesRevisionConflictProblem),
    ProblemDeclaration("PUT", _NOTES, 422, SentinelTextTooLongProblem),
    ProblemDeclaration("GET", _REPORTS, 404, SentinelNotFoundProblem),
    ProblemDeclaration("GET", _REPORTS, 422, MalformedCursorProblem),
    ProblemDeclaration("GET", _REPORTS, 422, UnknownProjectProblem),
    ProblemDeclaration("POST", _REPORTS, 404, ChunkNotFoundProblem),
    ProblemDeclaration("POST", _REPORTS, 404, GardenProposalNotFoundProblem),
    ProblemDeclaration("POST", _REPORTS, 422, SentinelTextTooLongProblem),
)

_CONVERSATION = "/api/fleet/sentinels/conversations/{conversation_id}"
_TURNS = f"{_CONVERSATION}/turns"
_INVOCATIONS = f"{_CONVERSATION}/invocations"
_HANDED = f"{_CONVERSATION}/wakes/{{wake_id}}"
_HOLDER_OPERATIONS = tuple(
    ("POST", path)
    for path in (f"{_CONVERSATION}/renewals", f"{_CONVERSATION}/end", f"{_HANDED}/started", f"{_HANDED}/closed")
)

#: Every operation a runner calls on sentinels; each is held behind the ``sentinels`` flag.
RUNNER_SENTINEL_OPERATIONS = (
    ("POST", "/api/fleet/sentinels/take"),
    *_HOLDER_OPERATIONS,
    ("POST", _TURNS),
    ("POST", _INVOCATIONS),
)

RUNNER_SENTINEL_DECLARATIONS = (
    *(ProblemDeclaration(method, path, 404, HubFlagOffProblem) for method, path in RUNNER_SENTINEL_OPERATIONS),
    *(
        ProblemDeclaration(method, path, status, model)
        for method, path in _HOLDER_OPERATIONS
        for status, model in ((404, ConversationNotFoundProblem), (409, LeaseLostProblem))
    ),
    *(ProblemDeclaration("POST", f"{_HANDED}/{verb}", 409, WakeNotInHandProblem) for verb in ("started", "closed")),
    ProblemDeclaration("POST", _TURNS, 404, ConversationNotFoundProblem),
    ProblemDeclaration("POST", _TURNS, 409, TurnsTooLateProblem),
    ProblemDeclaration("POST", _TURNS, 409, WakeNotInHandProblem),
    ProblemDeclaration("POST", _INVOCATIONS, 404, ConversationNotFoundProblem),
    ProblemDeclaration("POST", _INVOCATIONS, 409, InvocationTooLateProblem),
)
