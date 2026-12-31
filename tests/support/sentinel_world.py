"""A signed-in hub serving sentinels, with the people and identities a test defines them for."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from httpx2 import Response

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import HubHarness, build_hub, seed_session, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.documents import JSON_CODEC, YAML_CODEC

SENTINELS = "/api/sentinels"
WAKES_ON_PROPOSAL = "garden.proposal.raised"


def definition(name: str = "gardener", **changes: Any) -> dict[str, Any]:
    """A definition the hub serves, with ``changes`` over its keys; a key changed to ``None`` is left out."""
    doc = {
        "name": name,
        "lifetime_scope": "tenant",
        "acts_as": "keeper",
        "wake": [WAKES_ON_PROPOSAL],
        "session": {"model": ["advanced"], "effort": "high"},
        "instructions": "Read the proposal.\nDecide.\n",
        **changes,
    }
    return {key: value for key, value in doc.items() if value is not None}


class SentinelWorld:
    """A hub with ``project-access`` on and ``sentinels`` as given, and its admin ``ada``. ``before`` is the hub that
    ran over the same store, whose people and sessions stand."""

    def __init__(self, root: Path, *, on: bool = True, before: SentinelWorld | None = None) -> None:
        flags = resolve_flags(FLAG_REGISTRY, "hub", {"project-access": True, "sentinels": on}).flags
        self.hub: HubHarness = build_hub(root, auth_mode="oauth", flags=flags)
        self.ada: User = seed_user(self.hub, username="ada", role=Role.ADMIN) if before is None else before.ada
        self.admin = self.signed_in(self.ada) if before is None else before.admin

    def signed_in(self, user: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {seed_session(self.hub, user)}"}

    def identity(self, name: str = "keeper", *, role_id: str | None = None, project: str | None = None) -> str:
        """A new automation identity, an admin across the tenant unless told otherwise; its id."""
        area = {"kind": "tenant"} if project is None else {"kind": "project", "project_id": project}
        role = role_id or builtin_role(self.hub, Role.ADMIN)
        created = self.hub.client.post(
            "/api/identities", headers=self.admin, json={"name": name, "role_id": role, "area": area}
        )
        assert created.status_code == 201, created.text
        return created.json()["identity_id"]

    def put(self, doc: dict[str, Any] | str, *, as_: dict[str, str] | None = None, dry_run: bool = False) -> Response:
        """``PUT /api/sentinels``: a mapping goes as JSON, text as YAML."""
        media_type = "application/yaml" if isinstance(doc, str) else "application/json"
        return self.hub.client.put(
            SENTINELS,
            params={"dry_run": True} if dry_run else {},
            headers={**(as_ or self.admin), "Content-Type": media_type},
            content=doc if isinstance(doc, str) else JSON_CODEC.encode(doc),
        )

    def save(self, sentinel: str, doc: dict[str, Any], version: str) -> Response:
        return self.hub.client.put(
            f"{SENTINELS}/{sentinel}/definition",
            headers={**self.admin, "Content-Type": "application/yaml", "If-Match": version},
            content=YAML_CODEC.encode(doc),
        )

    def define(self, name: str = "gardener", **changes: Any) -> dict[str, Any]:
        """Define a sentinel, its view."""
        answer = self.put(definition(name, **changes))
        assert answer.status_code == 200, answer.text
        assert answer.json()["outcome"] == "created"
        return answer.json()["sentinel"]

    def get(self, path: str = "", *, as_: dict[str, str] | None = None) -> Response:
        return self.hub.client.get(f"{SENTINELS}{path}", headers=as_ or self.admin)

    def post(self, path: str, *, as_: dict[str, str] | None = None, **body: Any) -> Response:
        return self.hub.client.post(f"{SENTINELS}{path}", headers=as_ or self.admin, json=body)

    def delete(self, sentinel: str, *, as_: dict[str, str] | None = None) -> Response:
        return self.hub.client.delete(f"{SENTINELS}/{sentinel}", headers=as_ or self.admin)

    def queue(self, sentinel: str) -> list[dict[str, Any]]:
        """Every wake shown waiting for ``sentinel``, over its seats."""
        return [wake for seat in self.get(f"/{sentinel}").json()["seats"] for wake in seat["queue"]]
