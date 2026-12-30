"""The operator's local session-token store — CLI-client state, not daemon state, so
both CLIs read it. Keying and file mode: ``src/winter_fleet/foundation/operator_sessions/internal/session_file.py``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from winter_fleet.foundation.roles import domain_model


class SessionStoreClosed(RuntimeError):
    """A sign-in was to be stored or removed where none may be: in a session the fleet launched."""


class IReadSessionStore(Protocol):
    """The read-only seam over the local session store (``bzh:controller-read-only``):
    loads a stored token for a hub URL, with no ability to write or delete one."""

    def load(self, hub_url: str) -> str | None: ...


class IWriteSessionStore(IReadSessionStore, Protocol):
    """The full seam over the local session store: read access, plus saving or
    deleting a token, reserved for the verbs that legitimately mutate it."""

    def ensure_open(self) -> None:
        """Raise :class:`SessionStoreClosed` where no sign-in may be stored or removed."""
        ...

    def save(self, hub_url: str, token: str) -> None: ...

    def delete(self, hub_url: str) -> None: ...


@domain_model
@dataclass(frozen=True)
class InstalledKey:
    tenant: str
    name: str
    value: str = field(repr=False)


class IReadKeyStore(Protocol):
    """Read installed operator keys without exposing the backing file."""

    @property
    def fleet_session(self) -> bool: ...

    def load(self, hub: str) -> list[InstalledKey]: ...
