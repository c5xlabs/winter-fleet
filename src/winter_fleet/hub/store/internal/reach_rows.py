"""How a grant's reach is stored: one JSON text, read back as it was written (package-private)."""

from __future__ import annotations

import json

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.reach import Reach
from winter_fleet.hub.domain.projects.model import ProjectId


def encode_reach(reach: Reach) -> str:
    stored = {
        "tenant": sorted(reach.tenant),
        "projects": {project: sorted(verbs) for project, verbs in reach.projects.items()},
    }
    return json.dumps(stored, sort_keys=True)


def decode_reach(stored: str) -> Reach:
    reach = json.loads(stored)
    return Reach(
        frozenset(map(Permission, reach["tenant"])),
        {ProjectId(k): frozenset(map(Permission, verbs)) for k, verbs in reach["projects"].items()},
    )
