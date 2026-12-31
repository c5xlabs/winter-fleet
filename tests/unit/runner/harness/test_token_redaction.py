"""Every harness binding's normalizer replaces a token before the length cap, in a prompt, a tool's input and output."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import pytest

from tests.support import transcript_fixtures as fx
from tests.support.opencode_export_fakes import assistant_message, opencode_export, tool_part, user_message
from tests.support.token_samples import ACCESS_KEY, LOOKALIKES, STEP_TOKEN
from winter_fleet.runner.harness import harness_shared
from winter_fleet.runner.harness.claude_code.normalizer import NORMALIZER_VERSION as CLAUDE_CODE_VERSION
from winter_fleet.runner.harness.claude_code.normalizer import NormalizedFile
from winter_fleet.runner.harness.json_value import JsonObject
from winter_fleet.runner.harness.opencode.shapes import parse_session_export
from winter_fleet.runner.harness.opencode.transcript.normalizer import NORMALIZER_VERSION as OPENCODE_VERSION
from winter_fleet.runner.harness.opencode.transcript.normalizer import build_turns, child_candidate_of
from winter_fleet.runner.harness.opencode_v2.shapes import parse_message
from winter_fleet.runner.harness.opencode_v2.transcript.normalizer import NORMALIZER_VERSION as OPENCODE_V2_VERSION
from winter_fleet.runner.harness.opencode_v2.transcript.normalizer import late_outputs, message_turns
from winter_fleet.runner.harness.transcript import NormalizedTurn
from winter_fleet.runner.harness.wiring import declared_normalizer_versions

type _Normalize = Callable[[str, JsonObject, str], list[NormalizedTurn]]


def _claude_code(prompt: str, tool_input: JsonObject, output: str) -> list[NormalizedTurn]:
    lines = [fx.user_env(prompt), fx.assistant_tool_use("t1", "Bash", tool_input), fx.tool_result("t1", output)]
    return NormalizedFile.of_lines(lines).turns


def _opencode(prompt: str, tool_input: JsonObject, output: str) -> list[NormalizedTurn]:
    text = {"id": "p1", "sessionID": "s", "messageID": "m1", "type": "text", "text": prompt}
    call = tool_part("s", "m2", "p2", call_id="c1", input=dict[str, Any](tool_input), output=output)
    export = opencode_export("s", [user_message("s", "m1", [text]), assistant_message("s", "m2", [call])])
    return build_turns(parse_session_export(json.loads(export)).messages, admitted=None)[0]


def _v2_step(tool_input: JsonObject, output: str) -> JsonObject:
    state: JsonObject = {"status": "completed", "input": tool_input, "content": [{"type": "text", "text": output}]}
    return {
        "type": "assistant",
        "id": "msg_2",
        "time": {"created": 1, "completed": 2},
        "content": [{"type": "tool", "id": "call_1", "name": "shell", "time": {"created": 1}, "state": state}],
    }


def _opencode_v2(prompt: str, tool_input: JsonObject, output: str) -> list[NormalizedTurn]:
    user = parse_message({"type": "user", "id": "msg_1", "time": {"created": 1}, "text": prompt})
    return message_turns(user).turns + message_turns(parse_message(_v2_step(tool_input, output))).turns


_BINDINGS: dict[str, _Normalize] = {
    CLAUDE_CODE_VERSION: _claude_code,
    OPENCODE_VERSION: _opencode,
    OPENCODE_V2_VERSION: _opencode_v2,
}
_EVERY_BINDING = pytest.mark.parametrize("version", declared_normalizer_versions())
_TOKENS = pytest.mark.parametrize("token", [ACCESS_KEY, STEP_TOKEN])


@_EVERY_BINDING
@_TOKENS
def test_no_turn_holds_a_token(version: str, token: str) -> None:
    tool_input: JsonObject = {"command": f"echo {token}", "env": [{"WH_TOKEN": token}], token: 1}
    env, call = _BINDINGS[version](f"use {token} now", tool_input, f"got\n{token}\n")
    assert env.text == "use [redacted] now"
    assert call.tool is not None and call.tool.output is not None
    assert call.tool.input == {"command": "echo [redacted]", "env": [{"WH_TOKEN": "[redacted]"}], "[redacted]": 1}
    assert call.tool.output.strip() == "got\n[redacted]"
    assert token not in repr([asdict(env), asdict(call)])


@_EVERY_BINDING
@_TOKENS
def test_a_token_the_cap_would_cut_leaves_no_part_behind(
    version: str, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harness_shared, "MAX_BLOCK_CHARS", 20)
    text = "0123456789" + token + " after"
    env, call = _BINDINGS[version](text, {}, text)
    assert env.text == "0123456789[redacted]" and env.truncated
    assert call.tool is not None and call.tool.output == env.text and call.tool.output_truncated


@_EVERY_BINDING
def test_words_that_resemble_a_token_are_kept(version: str) -> None:
    text = " ".join(LOOKALIKES)
    env, call = _BINDINGS[version](text, {"command": text}, text)
    assert env.text == text
    assert call.tool is not None and call.tool.input == {"command": text} and call.tool.output == text


@_EVERY_BINDING
@_TOKENS
def test_a_token_between_color_codes_is_replaced(version: str, token: str) -> None:
    text = f"\x1b[32m{token}\x1b[0mdone"
    env, call = _BINDINGS[version](text, {"command": text}, text)
    assert "[redacted]" in env.text and call.tool is not None and "[redacted]" in (call.tool.output or "")
    assert token not in repr([asdict(env), asdict(call)])


@pytest.mark.parametrize("raw", [STEP_TOKEN, [STEP_TOKEN]])
def test_a_claude_code_input_that_is_no_object_is_cleaned(raw: object) -> None:
    block = {"type": "tool_use", "id": "t1", "name": "Bash", "input": raw}
    line = json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [block]}, "uuid": "a1"})
    (turn,) = NormalizedFile.of_lines([line]).turns
    assert turn.tool is not None and turn.tool.input_unparsed is not None
    assert "[redacted]" in turn.tool.input_unparsed and STEP_TOKEN not in turn.tool.input_unparsed


def test_a_claude_code_subagent_still_links_by_a_prompt_that_held_a_token() -> None:
    prompt = f"explore with {STEP_TOKEN}"
    lines = [
        fx.assistant_tool_use("t1", "Task", {"prompt": prompt}, uuid="spawn", ts="2026-07-16T10:00:00Z"),
        fx.sidechain_run_record(prompt, uuid="sc1", parent_uuid="gone", role="user", ts="2026-07-16T10:00:05Z"),
    ]
    result = NormalizedFile.of_lines(lines)
    assert result.unlinked_sidechains == []
    sidechain = result.turns[0].sidechain
    assert sidechain is not None and sidechain.link == "prompt-timestamp"
    assert sidechain.turns[0].text == "explore with [redacted]"


def test_a_late_output_is_cleaned() -> None:
    late = NormalizedFile.of_lines([fx.tool_result("gone", STEP_TOKEN)]).late_tool_outputs
    assert [patch.output for patch in late] == ["[redacted]"]
    patches, _ = late_outputs(parse_message(_v2_step({}, STEP_TOKEN)), ["call_1"])
    assert [patch.output for patch in patches] == ["[redacted]"]


def test_an_opencode_child_label_is_cleaned() -> None:
    call = tool_part(
        "s",
        "m",
        "p",
        call_id="c",
        tool="task",
        input={"subagent_type": STEP_TOKEN},
        output="",
        metadata={"sessionId": "child"},
    )
    export = parse_session_export(json.loads(opencode_export("s", [assistant_message("s", "m", [call])])))
    child = child_candidate_of(export.messages[0].parts[0])
    assert child is not None and child.agent_type == "[redacted]"
