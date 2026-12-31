"""Replace Winter Fleet's bearer tokens in text that is stored, logged or exported."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

REDACTED = "[redacted]"
#: How many characters an access key or a step token takes, prefix included.
TOKEN_LENGTH = 53
# No leading boundary: an escape (`\n` in JSON text, `%3D`, a color code) can put a letter right before a token.
# Another token may follow at once; any other letter or digit makes it a longer word.
TOKEN_PATTERN = re.compile(r"wf[kw]_[0-9A-Za-z]{49}(?=wf[kw]_|[^0-9A-Za-z]|\Z)")


def redact_tokens(text: str) -> str:
    """``text`` with every access key (``wfk_``) and step token (``wfw_``) replaced. Apply it before any length cap:
    a token the cap cut through no longer matches."""
    return TOKEN_PATTERN.sub(REDACTED, text)


def redact_value(value: object) -> object:
    """``value`` with every string in it redacted, through mappings (keys too), lists and tuples."""
    if isinstance(value, str):
        return redact_tokens(value)
    if isinstance(value, Mapping):
        return {redact_value(k): redact_value(v) for k, v in cast(Mapping[object, object], value).items()}
    if isinstance(value, list):
        return [redact_value(item) for item in cast(list[object], value)]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in cast(tuple[object, ...], value))
    return value


def redacted_tail(text: str, limit: int) -> str:
    """At most the last ``limit`` characters of ``text``, redacted. A token the cut falls inside is dropped whole."""
    start = max(0, len(text) - limit)
    for match in TOKEN_PATTERN.finditer(text, max(0, start - TOKEN_LENGTH)):
        if match.start() < start < match.end():
            start = match.end()
        break
    return redact_tokens(text[start:])


def redacted_byte_tail(data: bytes, limit: int) -> bytes:
    """:func:`redacted_tail` over bytes. A caller that kept only a suffix of its stream passes ``limit`` plus
    :data:`TOKEN_LENGTH` bytes, so a token across the cut is still whole."""
    # Latin-1 maps each byte to one character and back, and a token is ASCII.
    return redacted_tail(data.decode("latin-1"), limit).encode("latin-1")
