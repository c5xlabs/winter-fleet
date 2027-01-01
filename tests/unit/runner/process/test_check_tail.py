"""Byte boundaries apply before replacement decoding, per stream."""

import pytest

from tests.support.token_samples import STEP_TOKEN
from winter_fleet.runner.process.check_tail import CapturedStream, CheckTail


@pytest.mark.parametrize("size", [8191, 8192, 8193])
def test_limit(size: int) -> None:
    out, err = CheckTail(), CheckTail()
    out.append(b"a" * (size - 1))
    out.append(b"!")
    err.append(b"\xff")
    assert out.capture() == CapturedStream("a" * min(size - 1, 8191) + "!", size > 8192)
    assert err.capture() == CapturedStream("\ufffd", False)


def test_decode_only_after_suffix_and_after_last_read() -> None:
    tail = CheckTail()
    tail.append(b"\xe2\x82")
    tail.append(b"\xac")
    assert tail.capture() == CapturedStream("€", False)
    tail.append(b"x" * 8190)
    assert tail.capture() == CapturedStream("\ufffd\ufffd" + "x" * 8190, True)


@pytest.mark.parametrize("chunk", [1, 7, 65536])
@pytest.mark.parametrize("after", [0, 8192 - 53, 8192 - 52, 8191, 8192])
def test_no_part_of_a_token_survives_the_cut(after: int, chunk: int) -> None:
    data = b"\xe2\x82\xac" * 100 + STEP_TOKEN.encode() + b"." * after
    tail = CheckTail()
    for start in range(0, len(data), chunk):
        tail.append(data[start : start + chunk])
    captured = tail.capture()
    assert captured.truncated is (len(data) > 8192)
    assert captured.text.lstrip("\u20ac\ufffd") == ("[redacted]" if after <= 8192 - 53 else "") + "." * after
