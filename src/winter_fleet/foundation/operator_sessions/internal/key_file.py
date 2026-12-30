from __future__ import annotations

import json
import stat
from dataclasses import dataclass
from pathlib import Path

from winter_fleet.foundation.operator_sessions import InstalledKey
from winter_fleet.foundation.operator_sessions.internal.session_file import SessionFile
from winter_fleet.foundation.roles import collaborator
from winter_fleet.foundation.untyped import as_table


@collaborator
@dataclass(frozen=True)
class KeyFile:
    """The native client's installed keys. Fleet sessions never open the file."""

    path: Path
    fleet_session: bool = False

    @classmethod
    def of(cls) -> KeyFile:
        sessions = SessionFile.of()
        return cls(sessions.path.with_name("keys.json"), sessions.fleet_session)

    def load(self, hub: str) -> list[InstalledKey]:
        if self.fleet_session:
            return []
        try:
            if not stat.S_ISDIR(self.path.parent.lstat().st_mode) or not stat.S_ISREG(self.path.lstat().st_mode):
                raise ValueError("expected a regular key file in the state directory")
            hubs = as_table(json.loads(self.path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read {self.path}") from exc
        entries = as_table(hubs.get(hub.rstrip("/"), {})) if hubs is not None else None
        if entries is None:
            raise ValueError(f"invalid key store: {self.path}")
        keys: list[InstalledKey] = []
        for tenant, raw in entries.items():
            entry = as_table(raw) or {}
            name, value = entry.get("name"), entry.get("value")
            if not isinstance(name, str) or not name or not isinstance(value, str) or not value:
                raise ValueError(f"invalid installed key in {self.path}")
            keys.append(InstalledKey(tenant, name, value))
        return keys
