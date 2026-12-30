"""Poll precedence and timing over loaded requests."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from winter_fleet.hub.auth.device_request import DeviceRequest, PollError, SessionGrant, poll_request

_NOW = datetime(2026, 12, 29, tzinfo=UTC)
_PENDING = DeviceRequest(
    "dev_a", "hash", "short", "box", "192.0.2.1", _NOW, _NOW + timedelta(minutes=10), None, 5, "pending", None, None
)


def test_approval_respects_the_extended_poll_interval() -> None:
    first = poll_request(_PENDING, _NOW)
    assert isinstance(first, PollError) and first.update is not None
    approved = first.update.decide("usr_a", SessionGrant(), _NOW)
    early = poll_request(approved, _NOW + timedelta(seconds=4))
    assert isinstance(early, PollError) and early.error == "slow_down" and early.update is not None
    assert early.update.interval_seconds == 10
    assert poll_request(early.update, _NOW + timedelta(seconds=14)) == early.update


def test_terminal_states_precede_poll_frequency() -> None:
    row = replace(_PENDING, polled_at=_PENDING.expires_at - timedelta(seconds=1))
    assert poll_request(row, row.expires_at) == PollError("expired_token")
    assert poll_request(replace(row, state="used"), row.expires_at) == PollError("invalid_grant")
    denied = row.decide("usr_a", None, _NOW)
    assert poll_request(denied, row.expires_at - timedelta(milliseconds=1)) == PollError("access_denied")
