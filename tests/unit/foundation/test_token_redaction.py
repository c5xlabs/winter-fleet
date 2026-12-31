"""The token pattern: every place a token can stand, the words it must keep, and the cuts that must not split one."""

from __future__ import annotations

import json

import pytest

from tests.support.token_samples import ACCESS_KEY, LOOKALIKES, STEP_TOKEN
from winter_fleet.foundation.key_token import KeyToken
from winter_fleet.foundation.token_redaction import (
    TOKEN_LENGTH,
    redact_tokens,
    redact_value,
    redacted_byte_tail,
    redacted_tail,
)

_TOKENS = pytest.mark.parametrize("token", [ACCESS_KEY, STEP_TOKEN])


def test_a_minted_key_is_replaced_and_has_the_stated_length() -> None:
    key = KeyToken.mint().plaintext
    assert redact_tokens(key) == "[redacted]"
    assert len(key) == len(STEP_TOKEN) == TOKEN_LENGTH


@_TOKENS
@pytest.mark.parametrize(
    ("before", "after"),
    [("", ""), ("Bearer ", "."), ("WH_TOKEN=", "\n"), ("a%3D", "&b"), ("\x1b[31m", "\x1b[0m"), ("é", "é"), ("_", "_")],
)
def test_a_token_is_replaced_wherever_it_stands(token: str, before: str, after: str) -> None:
    assert redact_tokens(f"{before}{token}{after}") == f"{before}[redacted]{after}"


@_TOKENS
def test_a_token_behind_a_json_escape_is_replaced(token: str) -> None:
    escaped = json.dumps({"out": f"line\n{token}\nend"})
    assert json.loads(redact_tokens(escaped)) == {"out": "line\n[redacted]\nend"}


def test_tokens_back_to_back_are_each_replaced() -> None:
    assert redact_tokens(ACCESS_KEY + STEP_TOKEN + ACCESS_KEY) == "[redacted]" * 3
    assert redact_tokens(ACCESS_KEY + STEP_TOKEN + "1") == "[redacted]" + STEP_TOKEN + "1"
    for limit in range(1, 2 * TOKEN_LENGTH):
        assert redacted_tail(ACCESS_KEY + STEP_TOKEN, limit) == ("[redacted]" if limit >= TOKEN_LENGTH else "")


@pytest.mark.parametrize("word", LOOKALIKES)
def test_a_word_that_only_resembles_a_token_is_kept(word: str) -> None:
    assert redact_tokens(f"see {word} here") == f"see {word} here"


def test_a_value_is_cleaned_through_its_containers_and_keys() -> None:
    value = {STEP_TOKEN: [ACCESS_KEY, 3, None, (STEP_TOKEN, True)]}
    assert redact_value(value) == {"[redacted]": ["[redacted]", 3, None, ("[redacted]", True)]}


@_TOKENS
@pytest.mark.parametrize("kept", range(TOKEN_LENGTH + 3))
def test_a_tail_never_holds_part_of_a_token_the_cut_falls_in(token: str, kept: int) -> None:
    after = "." * 10
    text = f"head {token}{after}"
    tail = redacted_tail(text, len(after) + kept)
    if kept < TOKEN_LENGTH:
        assert tail == after
    else:
        assert tail == "head "[len("head ") - (kept - TOKEN_LENGTH) :] + "[redacted]" + after
    assert redacted_byte_tail(text.encode(), len(after) + kept) == tail.encode()


def test_a_tail_replaces_every_later_token_and_keeps_other_bytes() -> None:
    assert redacted_tail(f"{ACCESS_KEY} {STEP_TOKEN} end", 1000) == "[redacted] [redacted] end"
    assert redacted_byte_tail(b"abc\xff\xe2", 2) == b"\xff\xe2"
    assert redacted_tail("abc", 0) == ""
