"""The act behind each change of a graph."""

from __future__ import annotations

from datetime import datetime

from winter_fleet.auth_core import Permission
from winter_fleet.hub.auth.reach import Principal
from winter_fleet.hub.domain.accountability.model import Act, Subject, act_by
from winter_fleet.hub.domain.graph.model import Graph


def graph_act(by: Principal, act: str, graph: Graph, *, at: datetime) -> Act:
    """``by``'s ``graph.<act>`` on ``graph``."""
    subject = Subject("graph", graph.graph_id, graph.name)
    return act_by(by, f"graph.{act}", Permission.GRAPH_EDIT, subject, project_id=None, chunk_id=None, at=at)
