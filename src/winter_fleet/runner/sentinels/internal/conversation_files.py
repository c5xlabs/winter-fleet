"""What a conversation keeps on this host beside its own directory, and the clearing of what a crash left of any."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import IO

from winter_fleet.runner.sentinels.internal.wake_socket import socket_directory_prefix


def sentinels_root(runner_data: Path) -> Path:
    return runner_data / "sentinels"


def conversation_cwd(runner_data: Path, conversation_id: str) -> Path:
    return sentinels_root(runner_data) / conversation_id


def stdout_path(runner_data: Path, conversation_id: str) -> Path:
    """The run's captured output: a sibling of its directory, which stays empty."""
    return sentinels_root(runner_data) / f"{conversation_id}.out"


def stderr_path(runner_data: Path, conversation_id: str) -> Path:
    return sentinels_root(runner_data) / f"{conversation_id}.err"


def create_private(path: Path) -> IO[bytes]:
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def read_captured(path: Path) -> str:
    """What a run printed to ``path``, or nothing when there is no such file."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def clear_leftovers(runner_data: Path, conversation_ids: Sequence[str]) -> None:
    """Remove what ``conversation_ids`` left behind, their sockets included. Runners of one host share the sentinels
    root, so nothing of another conversation is touched."""
    root = sentinels_root(runner_data)
    for conversation_id in conversation_ids:
        for entry in (
            conversation_cwd(runner_data, conversation_id),
            *root.glob(f"{conversation_id}.*"),
            *Path(tempfile.gettempdir()).glob(f"{socket_directory_prefix(conversation_id)}*"),
        ):
            _remove(entry)


def _remove(entry: Path) -> None:
    if entry.is_dir() and not entry.is_symlink():
        shutil.rmtree(entry)
    else:
        entry.unlink(missing_ok=True)
