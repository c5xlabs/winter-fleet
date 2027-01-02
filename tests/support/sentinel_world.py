"""A signed-in hub serving sentinels, with the people and identities a test defines them for."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from httpx2 import Response

from tests.support.config_inputs import FLAG_REGISTRY
from tests.support.reach_seeds import builtin_role
from tests.support.scaffolding import HubHarness, build_hub, hub_scoped, seed_runner, seed_session, seed_user
from winter_fleet.auth_core import Role
from winter_fleet.foundation.flags import resolve_flags
from winter_fleet.hub.auth.models import User
from winter_fleet.hub.documents import JSON_CODEC, YAML_CODEC
from winter_fleet.hub.domain.sentinels.sweep import SentinelSweep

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
    ran over the same store, whose people and sessions stand. With ``sign_in`` off everyone is the operator."""

    def __init__(
        self,
        root: Path,
        *,
        on: bool = True,
        before: SentinelWorld | None = None,
        sign_in: bool = True,
        keys: bool = False,
    ) -> None:
        flags = resolve_flags(
            FLAG_REGISTRY, "hub", {"access-keys": keys, "project-access": True, "sentinels": on}
        ).flags
        self.hub: HubHarness = build_hub(root, auth_mode="oauth" if sign_in else "none", flags=flags)
        self.ada: User = seed_user(self.hub, username="ada", role=Role.ADMIN) if before is None else before.ada
        self.admin = before.admin if before is not None else self.signed_in(self.ada) if sign_in else {}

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

    def put_notes(
        self, text: str, *, as_: dict[str, str] | None = None, at: str = "gardener/notes", revision: int | None = None
    ) -> Response:
        """``PUT`` of the notes at ``at``, over ``revision`` when given."""
        body = {"text": text} if revision is None else {"text": text, "revision": revision}
        return self.hub.client.put(f"{SENTINELS}/{at}", headers=as_ or self.admin, json=body)

    def queue(self, sentinel: str) -> list[dict[str, Any]]:
        """Every wake shown waiting for ``sentinel``, over its seats."""
        return [wake for seat in self.get(f"/{sentinel}").json()["seats"] for wake in seat["queue"]]

    def runner(self, runner_id: str = "rn-1", *serves: dict[str, Any], **changes: Any) -> SentinelRunner:
        """A runner that serves ``serves``, or the tenant's sentinels when it names none."""
        runner = SentinelRunner(self.hub, runner_id)
        answer = runner.register(*(serves or ({"serves": "tenant"},)), **changes)
        assert answer.status_code == 201, answer.text
        return runner

    def wake_by_hand(self, sentinel: str = "gardener", **body: Any) -> str:
        """A wake queued a second after the last, so that wakes keep the order they were asked in; its id."""
        self.hub.clock.advance(timedelta(seconds=1))
        answer = self.post(f"/{sentinel}/wakes", **body)
        assert answer.status_code == 200, answer.text
        return answer.json()["wake_id"]

    def rows(self, table: sa.Table) -> list[dict[str, Any]]:
        with self.hub.engine.connect() as conn:
            return [dict(row) for row in conn.execute(hub_scoped(sa.select(table))).mappings()]

    def sweep(self) -> None:
        """One pass of the sentinels sweep over every tenant."""
        self.hub.process.resolver.get(SentinelSweep).sweep()


#: What a runner says it can run unless a test names its own.
HARNESSES: list[dict[str, Any]] = [{"harness_id": "claude", "default": True}]


@dataclass
class SentinelRunner:
    """A runner's calls on sentinels, with its own credential."""

    hub: HubHarness
    runner_id: str
    _headers: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        self._headers = {"Authorization": f"Bearer {seed_runner(self.hub, self.runner_id)}"}

    def _post(self, path: str, body: dict[str, Any]) -> Response:
        headers = {**self._headers, "Content-Type": "application/json"}
        # Escaped to ASCII, so a body can carry half a surrogate pair, which the client's own encoder refuses.
        return self.hub.client.post(f"/api/fleet{path}", headers=headers, content=json.dumps(body))

    def register(self, *serves: dict[str, Any], **changes: Any) -> Response:
        body = {"workspace_id": "w1", "capabilities": HARNESSES, "sentinels": list(serves), **changes}
        return self._post("/runners", body)

    def take(self, *, harnesses: list[dict[str, Any]] | None = None, counted_free: bool = True) -> dict[str, Any]:
        body = {"harnesses": HARNESSES if harnesses is None else harnesses, "counted_free": counted_free}
        answer = self._post("/sentinels/take", body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def taken(self) -> dict[str, Any]:
        """The conversation a take opens."""
        conversation = self.take()["conversation"]
        assert conversation is not None
        return conversation

    def reasons(self, **ask: Any) -> list[tuple[str, str]]:
        """Each seat a take that opens nothing passes over, with why."""
        answer = self.take(**ask)
        assert answer["conversation"] is None
        return [(each["sentinel"], each["reason"]) for each in answer["waiting"]]

    def on(self, conversation: dict[str, Any], call: str, *, version: int | None = None, **body: Any) -> Response:
        """``call`` on ``conversation``, with the version it was taken at unless told another."""
        held = conversation["lease"]["version"] if version is None else version
        return self._post(
            f"/sentinels/conversations/{conversation['conversation_id']}/{call}", {"version": held, **body}
        )

    def renew(self, conversation: dict[str, Any]) -> Response:
        return self.on(conversation, "renewals")

    def start(self, conversation: dict[str, Any], wake_id: str | None = None) -> Response:
        return self.on(conversation, f"wakes/{wake_id or conversation['wake']['wake_id']}/started")

    def close(
        self, conversation: dict[str, Any], wake_id: str | None = None, outcome: str = "finished", **body: Any
    ) -> Response:
        """Close a wake, the first handed over unless told another, over the notes the conversation opened with."""
        named = {"notes_revision": conversation["notes"]["revision"], **body}
        return self.on(
            conversation, f"wakes/{wake_id or conversation['wake']['wake_id']}/closed", outcome=outcome, **named
        )

    def end(self, conversation: dict[str, Any], cause: str = "queue-empty", **body: Any) -> Response:
        return self.on(conversation, "end", cause=cause, **body)

    def ship(
        self, conversation: dict[str, Any], from_seq: int, *said: str, calls: tuple[str, ...] = (), **body: Any
    ) -> Response:
        """Ship one turn per text in ``said``, each of the first wake handed over and making ``calls``."""
        turns = [turn(text, conversation["wake"]["wake_id"], call_ids=list(calls)) for text in said]
        return self.on(conversation, "turns", from_seq=from_seq, turns=turns, **body)

    def spend(
        self, conversation: dict[str, Any], cost: float | None, invocation_id: str = "i-1", **body: Any
    ) -> Response:
        """Send one run of the model that was billed ``cost``, in the first wake handed over unless told another."""
        run: dict[str, Any] = {
            "invocation_id": invocation_id,
            "wake_id": conversation["wake"]["wake_id"],
            "cost_usd": cost,
            "model": "m",
            "input_tokens": 10,
            "output_tokens": 20,
        }
        run.update(body)
        return self.on(conversation, "invocations", **run)


def turn(text: str, wake_id: str, **changes: Any) -> dict[str, Any]:
    """A turn in which the model says ``text``."""
    return {
        "index": 0,
        "kind": "asst",
        "timestamp": None,
        "text": text,
        "tool": None,
        "thinking_redacted": False,
        "sidechain": None,
        "truncated": False,
        "wake_id": wake_id,
        **changes,
    }


def bearer(conversation: dict[str, Any], call: str | None = None) -> dict[str, str]:
    """The headers of a call the sentinel makes from ``conversation``, in the call ``call`` of its tool."""
    named = {} if call is None else {"X-Winter-Call": call}
    return {"Authorization": f"Bearer {conversation['hub_access']['token']}", **named}
