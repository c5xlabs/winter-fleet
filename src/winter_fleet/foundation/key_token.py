"""The access-key format shared by issuers and secret scanners."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from zlib import crc32

from winter_fleet.foundation.hashing import Sha256Hex
from winter_fleet.foundation.roles import domain_model

KEY_PATTERN = re.compile(r"\bwfk_[0-9A-Za-z]{49}\b")
_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _base62(value: int, width: int) -> str:
    digits: list[str] = []
    for _ in range(width):
        value, digit = divmod(value, 62)
        digits.append(_DIGITS[digit])
    return "".join(reversed(digits))


@domain_model
@dataclass(frozen=True)
class KeyToken:
    """A minted or presented access key. Only its digest is used for lookup."""

    plaintext: str = field(repr=False)

    @classmethod
    def mint(cls) -> KeyToken:
        raw = secrets.token_bytes(32)
        return cls("wfk_" + _base62(int.from_bytes(raw), 43) + _base62(crc32(raw), 6))

    @property
    def hash(self) -> str:
        return Sha256Hex(self.plaintext).hex

    def checksum_valid(self) -> bool:
        """Check the CRC over the original bytes, including any leading zeroes."""
        if not KEY_PATTERN.fullmatch(self.plaintext):
            return False
        value = 0
        for digit in self.plaintext[4:-6]:
            value = 62 * value + _DIGITS.index(digit)
        if value.bit_length() > 256:
            return False
        return self.plaintext[-6:] == _base62(crc32(value.to_bytes(32)), 6)
