"""A runner built as the host builds one ends the sentinel conversations its store holds open as it starts."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tests.support.conversations import open_conversation
from tests.support.served_host_root import served_host_root
from winter_fleet.foundation.sentinels import ConversationEnd
from winter_fleet.runner.host_config import BuiltRunner
from winter_fleet.runner.loop_wiring import ResumeMarking
from winter_fleet.runner.stores import RunnerStores


def test_a_built_runner_ends_what_an_earlier_process_left_open(tmp_path: Path) -> None:
    with served_host_root(tmp_path) as (_, root, config):
        _, child = root.runners.open_composed(BuiltRunner("rn_000a", config))
        conversations = child.resolver.get(RunnerStores).conversations
        open_conversation(conversations, "cv_1", at=datetime(2027, 1, 1, tzinfo=UTC), harness_id="claude_code")
        left = config.root / "sentinels" / "cv_1"
        left.mkdir(parents=True)
        marking = child.resolver.get(ResumeMarking)
        assert marking.sentinels is not None
        assert marking.end_sentinels() == 1 and marking.end_sentinels() == 0
        (held,) = conversations.open_conversations()
        assert held.end_cause is ConversationEnd.RUNNER_STOPPED and not left.exists()
