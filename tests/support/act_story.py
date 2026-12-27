"""A signed-in admin's requests, each answered with the acts it recorded."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import sqlalchemy as sa

from tests.support.scaffolding import (
    build_hub,
    default_project,
    hub_scoped,
    seed_session,
    seed_user,
)
from winter_fleet.auth_core import Role
from winter_fleet.hub.config import AUTH_MODE_OAUTH
from winter_fleet.hub.store import schema as s


@dataclass(frozen=True)
class Recorded:
    """What one act names: its kind, the verb it was done under, and its record's name as it was then."""

    kind: str
    verb: str
    name: str


class ActStory:
    """A hub ``ada``, an admin of its one tenant, is signed in to. The clock moves a second before each request, so
    acts order as they were done."""

    def __init__(self, tmp_path: Path, **hub: Any) -> None:
        self.hub = build_hub(tmp_path, auth_mode=AUTH_MODE_OAUTH, **hub)
        self.user = seed_user(self.hub, username="ada", role=Role.ADMIN)
        self.hub.client.cookies.set("bz_session", seed_session(self.hub, self.user))
        self.project = default_project(self.hub.engine)
        self.answer: Any = None
        #: The graph a routine runs over, once a story mints one.
        self.graph = ""

    def send(self, method: str, path: str, body: Any = None, *, if_match: int | None = None) -> httpx2.Response:
        self.hub.clock.advance(timedelta(seconds=1))
        headers = {} if if_match is None else {"If-Match": str(if_match)}
        return self.hub.client.request(method, path, json=body, headers=headers)

    def did(self, method: str, path: str, body: Any = None, *, if_match: int | None = None) -> list[Recorded]:
        """The acts one accepted request recorded, each the admin's own; its answer is kept in ``answer``."""
        before = {row.act_id for row in self.acts()}
        response = self.send(method, path, body, if_match=if_match)
        assert response.is_success, response.text
        self.answer = response.json() if response.content else None
        added = [row for row in self.acts() if row.act_id not in before]
        assert {(row.user_id, row.via) for row in added} <= {(self.user.user_id, "session")}
        return [Recorded(row.kind, row.verb, row.subject_name) for row in added]

    def acts(self) -> list[sa.Row[Any]]:
        """Every act, oldest first."""
        with self.hub.engine.connect() as conn:
            return list(conn.execute(hub_scoped(sa.select(s.acts).order_by(s.acts.c.at, s.acts.c.act_id))))

    def rows(self) -> dict[str, list[str]]:
        """Every row of every table, whole, so a row rewritten in place shows as well as one added."""
        with self.hub.engine.connect() as conn:
            return {
                table.name: sorted(repr(tuple(row)) for row in conn.execute(hub_scoped(sa.select(table))))
                for table in s.metadata.sorted_tables
            }
