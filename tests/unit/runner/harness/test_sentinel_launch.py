"""Each binding's restricted launch: the settings it passes on, and what it reads as the model's first reply."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support.sentinel_driving import provider_error, reply
from winter_fleet.runner.harness.claude_code.sentinel import CLAUDE_SENTINEL
from winter_fleet.runner.harness.opencode_v2.client import ModelReference
from winter_fleet.runner.harness.opencode_v2.request import take_request
from winter_fleet.runner.harness.opencode_v2.sentinel import OPENCODE_SENTINEL
from winter_fleet.runner.harness.sentinel import ModelReply, ProviderRefusal, SentinelLaunch, SentinelTurn
from winter_fleet.runner.process.child_env import AllowlistedEnv


def _turn(tmp_path: Path, **settings: str) -> SentinelTurn:
    cwd = tmp_path / "private"
    cwd.mkdir(exist_ok=True)
    env = AllowlistedEnv.of(()).tool()
    return SentinelTurn("bin", "2.4.5", cwd, "ses_1", False, "prompt", env, tmp_path / "s", "secret", **settings)


def test_claude_is_given_the_model_effort_and_compaction_window(tmp_path: Path) -> None:
    with CLAUDE_SENTINEL.command(_turn(tmp_path, model="m", effort="high", compaction_window="300k")) as argv:
        given = {flag: argv[argv.index(flag) + 1] for flag in ("--model", "--effort", "--autocompact")}
    assert given == {"--model": "m", "--effort": "high", "--autocompact": "300k"}


def test_claude_is_given_no_setting_the_definition_leaves_out(tmp_path: Path) -> None:
    with CLAUDE_SENTINEL.command(_turn(tmp_path)) as argv:
        assert {"--model", "--effort", "--autocompact"}.isdisjoint(argv)


def test_opencode_is_given_the_model_and_compaction_window(tmp_path: Path) -> None:
    with OPENCODE_SENTINEL.command(_turn(tmp_path, model="p/m", compaction_window="300k")) as argv:
        request = take_request(Path(argv[-1]))
    assert request.model == ModelReference("p", "m") and request.compaction_tokens == 300_000


@pytest.mark.parametrize(
    ("event", "said"),
    [
        (reply("hello"), ModelReply()),
        (provider_error("authentication_failed", "Please run /login"), ProviderRefusal("Please run /login")),
        ({"type": "assistant", "error": "server_error"}, ProviderRefusal("server_error")),
        ({"type": "user"}, None),
        ({"type": "result", "is_error": True}, None),
    ],
)
def test_claudes_first_reply_is_told_from_the_providers_refusal(event: dict[str, Any], said: object) -> None:
    assert CLAUDE_SENTINEL.reply(event) == said


@pytest.mark.parametrize(
    ("event", "said"),
    [
        ({"record": "reply"}, ModelReply()),
        ({"record": "error", "message": "no such model"}, ProviderRefusal("no such model")),
        ({"record": "compaction"}, None),
    ],
)
def test_opencodes_first_reply_is_told_from_the_providers_refusal(event: dict[str, Any], said: object) -> None:
    assert OPENCODE_SENTINEL.reply(event) == said


@pytest.mark.parametrize("launch", [CLAUDE_SENTINEL, OPENCODE_SENTINEL], ids=["claude", "opencode"])
def test_a_file_beside_the_sessions_directory_is_named_for_it(tmp_path: Path, launch: SentinelLaunch) -> None:
    turn = _turn(tmp_path)
    with launch.command(turn):
        (beside,) = [path for path in tmp_path.iterdir() if path != turn.cwd]
        assert beside.name.startswith("private.") and beside.stat().st_mode & 0o077 == 0
    assert list(tmp_path.iterdir()) == [turn.cwd]
