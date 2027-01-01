"""Keeps each sentinel test's wake sockets apart from every other test's."""

from __future__ import annotations

import secrets

import pytest

from winter_fleet.runner.sentinels.internal import conversation_files, wake_socket


@pytest.fixture(autouse=True)
def own_socket_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Conversations share ids across tests run side by side, and a recovery clears every socket directory of its
    ids."""
    test = secrets.token_hex(4)

    def prefix(name: str) -> str:
        return f"{test}-{name}-wake-"

    monkeypatch.setattr(wake_socket, "socket_directory_prefix", prefix)
    monkeypatch.setattr(conversation_files, "socket_directory_prefix", prefix)
