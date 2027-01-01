from __future__ import annotations

import secrets
import string
from dataclasses import dataclass
from typing import Final

from winter_fleet.foundation.hashing import Sha256Hex
from winter_fleet.foundation.roles import domain_model

#: How a token the hub issues to software acting in it begins: a step's, or a sentinel's conversation's.
AGENT_TOKEN_PREFIX: Final = "wfw_"


def mint_agent_token() -> str:
    """A fresh token of that form, in plaintext: the prefix and 49 base62 characters."""
    return AGENT_TOKEN_PREFIX + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(49))


@domain_model
@dataclass(frozen=True)
class TokenHash:
    """A fleet bearer token in plaintext — enrollment, route, or lease — and the digest
    it is stored and compared as."""

    plaintext: str

    @property
    def hex(self) -> str:
        return Sha256Hex(self.plaintext).hex
