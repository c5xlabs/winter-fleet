"""Keeps each sentinel test's wake sockets apart from every other test's."""

from __future__ import annotations

import tempfile
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def own_temporary_directory(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Conversations share ids across tests, and a recovery clears every socket directory of its ids. Short, unlike
    ``tmp_path``, since a socket's path may hold 107 bytes."""
    with tempfile.TemporaryDirectory(prefix="sd-") as directory:
        monkeypatch.setattr(tempfile, "tempdir", directory)
        yield
