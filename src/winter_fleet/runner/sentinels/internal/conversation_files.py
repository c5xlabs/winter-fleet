"""What a conversation keeps on this host beside its own directory, and the clearing of what a crash left of any."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Collection
from pathlib import Path
from typing import IO

from winter_fleet.foundation.logging import get_logger
from winter_fleet.runner.sentinels.internal.wake_socket import socket_directory_prefix

_log = get_logger("winter_fleet.runner.sentinels")


def sentinels_root(runner_data: Path) -> Path:
    return runner_data / "sentinels"


def conversation_cwd(runner_data: Path, conversation_id: str) -> Path:
    return sentinels_root(runner_data) / conversation_id


def stdout_path(runner_data: Path, conversation_id: str) -> Path:
    """The run's captured output: a sibling of its directory, which stays empty."""
    return sentinels_root(runner_data) / f"{conversation_id}.out"


def stderr_path(runner_data: Path, conversation_id: str) -> Path:
    return sentinels_root(runner_data) / f"{conversation_id}.err"


def merging_paths(runner_data: Path, conversation_id: str, lines_before: int) -> tuple[Path, Path]:
    """What the turn that merges a conversation's notes prints, its output and its errors. Their name says how many
    lines the transcript had before it, so a restart charges that turn for its own alone."""
    stem = sentinels_root(runner_data) / f"{conversation_id}.{lines_before}"
    return stem.with_name(f"{stem.name}.out"), stem.with_name(f"{stem.name}.err")


def merging_output(runner_data: Path, conversation_id: str) -> tuple[Path, int] | None:
    """The output of the turn that merged the conversation's notes, with the transcript's lines before it; ``None``
    when none was launched."""
    for path in sentinels_root(runner_data).glob(f"{conversation_id}.*.out"):
        lines_before = path.name.removeprefix(f"{conversation_id}.").removesuffix(".out")
        if lines_before.isdecimal():
            return path, int(lines_before)
    return None


def create_private(path: Path) -> IO[bytes]:
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def read_captured(path: Path) -> str:
    """What a run printed to ``path``, or nothing when there is no such file."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def clear_leftovers(runner_data: Path, conversation_ids: Collection[str]) -> None:
    """Remove what ``conversation_ids`` left behind, their sockets included. Runners of one host share the sentinels
    root, so nothing of another conversation is touched. What cannot be removed is left for the next start."""
    ids = frozenset(conversation_ids)
    sockets = tuple(socket_directory_prefix(conversation_id) for conversation_id in ids)
    root = sentinels_root(runner_data)
    left = [entry for entry in root.iterdir() if entry.name.partition(".")[0] in ids] if root.is_dir() else []
    left += [entry for entry in Path(tempfile.gettempdir()).glob("*-wake-*") if entry.name.startswith(sockets)]
    for entry in left:
        try:
            _remove(entry)
        except OSError as exc:
            _log.error("sentinel leftover not removed", path=str(entry), detail=str(exc))


def _remove(entry: Path) -> None:
    if entry.is_dir() and not entry.is_symlink():
        shutil.rmtree(entry)
    else:
        entry.unlink(missing_ok=True)
