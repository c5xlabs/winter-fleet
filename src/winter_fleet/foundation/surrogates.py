"""Text that UTF-8 can carry: JSON may escape half of a surrogate pair, which no store or response takes."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

_LONE = re.compile("[\ud800-\udfff]")


def without_lone_surrogates(value: object) -> object:
    """``value`` with each lone surrogate in its strings replaced by U+FFFD, through mappings (keys too) and lists."""
    if isinstance(value, str):
        return _LONE.sub("\ufffd", value)
    if isinstance(value, Mapping):
        items = cast(Mapping[object, object], value).items()
        return {without_lone_surrogates(k): without_lone_surrogates(v) for k, v in items}
    if isinstance(value, list):
        return [without_lone_surrogates(each) for each in cast(list[object], value)]
    return value
