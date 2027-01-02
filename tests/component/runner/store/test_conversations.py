"""The sentinel-conversation record and the usage rows conversations own."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from tests.support.conversations import open_conversation
from tests.support.runner_fakes import SqlAlchemyRunnerStore, make_store
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.harness.usage import UsageSample
from winter_fleet.runner.sentinels.conversations import SessionProcess
from winter_fleet.runner.store.schema import sentinel_conversations, sentinel_turn_buffer, usage_facts
from winter_fleet.runner.usage.repository import InvocationCost

_AT = datetime(2027, 1, 1, tzinfo=UTC)
_SAMPLE = UsageSample(
    kind="sentinel",
    model="m",
    input_tokens=1,
    output_tokens=2,
    cache_read_tokens=3,
    cache_create_tokens=4,
    cost_usd=0.5,
)


@pytest.fixture
def store(tmp_path: Path) -> SqlAlchemyRunnerStore:
    return make_store(f"sqlite:///{tmp_path / 'runner.db'}")


def _charge(store: SqlAlchemyRunnerStore, generation: int = 1) -> bool:
    return store.record_conversation_usage(
        conversation_id="cv_1",
        generation=generation,
        sample=_SAMPLE,
        cost=InvocationCost(0.5, None),
        recorded_at=_AT,
    )


def _count(store: SqlAlchemyRunnerStore, table: sa.Table) -> int:
    with store.connections.begin() as conn:
        return conn.execute(store.connections.select(table, sa.func.count())).scalar_one()


def test_a_run_is_charged_once(store: SqlAlchemyRunnerStore) -> None:
    assert _charge(store) and not _charge(store) and _charge(store, generation=2)
    assert store.usage_since(_AT).spend_usd == 1.0
    assert store.pending_outbound() == []


@pytest.mark.parametrize("owners", [{"lease_id": "l", "conversation_id": "c"}, {}], ids=["both", "neither"])
def test_a_usage_row_has_exactly_one_owner(store: SqlAlchemyRunnerStore, owners: dict[str, str]) -> None:
    assert _charge(store)
    with store.connections.begin() as conn:
        row = dict(conn.execute(store.connections.select(usage_facts)).mappings().one())
    row = {**row, "id": None, "lease_id": None, "conversation_id": None, "generation": 9, **owners}
    with pytest.raises(IntegrityError), store.connections.begin() as conn:
        conn.execute(sa.insert(usage_facts).values({key: value for key, value in row.items() if key != "id"}))


def test_a_lease_row_of_the_conversations_kind_is_refused(store: SqlAlchemyRunnerStore) -> None:
    with pytest.raises(ValueError, match="sentinel"):
        store.record_usage(
            lease_id="l",
            chunk_id="c",
            node_id="n",
            epoch=1,
            generation=1,
            sample=_SAMPLE,
            cost=InvocationCost(0.5, None),
            recorded_at=_AT,
        )


def test_a_conversation_is_held_until_it_is_ended_and_keeps_its_first_end(store: SqlAlchemyRunnerStore) -> None:
    process = SessionProcess(41, 42, "start")
    open_conversation(store, "cv_1", at=_AT, process=process)
    store.record_wake_started("cv_1", started_at=_AT)
    store.record_stopped("cv_1", ConversationEnd.RUNNER_STOPPED)
    (held,) = store.open_conversations()
    assert held.process == process and held.wake_started_at == _AT
    assert held.end_cause is ConversationEnd.RUNNER_STOPPED
    store.end_conversation("cv_1", ConversationEnd.ROTATED, ended_at=_AT)
    store.end_conversation("cv_1", ConversationEnd.PAUSED, ended_at=_AT + timedelta(days=1))
    assert store.open_conversations() == []
    with store.connections.begin() as conn:
        assert conn.execute(store.connections.select(sentinel_conversations)).one().end_cause == "rotated"


def test_retention_keeps_what_is_open_and_drops_what_ended_long_ago(store: SqlAlchemyRunnerStore) -> None:
    for name in ("cv_open", "cv_recent", "cv_old"):
        open_conversation(store, name, at=_AT - timedelta(days=90))
        with store.connections.begin() as conn:
            conn.execute(store.connections.insert(sentinel_turn_buffer).values(conversation_id=name, seq=1, turn="{}"))
    store.end_conversation("cv_recent", ConversationEnd.ROTATED, ended_at=_AT - timedelta(days=2))
    store.end_conversation("cv_old", ConversationEnd.ROTATED, ended_at=_AT - timedelta(days=31))
    assert store.prune_conversations(now=_AT) == 3, "both ended ones' turns, and the older conversation"
    assert (_count(store, sentinel_conversations), _count(store, sentinel_turn_buffer)) == (2, 1)
    assert [held.conversation_id for held in store.open_conversations()] == ["cv_open"]
