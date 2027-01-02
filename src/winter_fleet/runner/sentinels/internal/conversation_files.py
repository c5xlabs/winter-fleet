"""What a conversation keeps on this host beside its own directory, and the clearing of what a crash left of any."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.roles import domain_model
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


def resumed_paths(runner_data: Path, conversation_id: str, generation: int, lines_before: int) -> tuple[Path, Path]:
    """What a turn that resumed the session prints, its output and its errors. Their name says which of the
    conversation's turns it is and how many lines the transcript had before it, so a restart charges that turn for its
    own alone."""
    stem = sentinels_root(runner_data) / f"{conversation_id}.{generation}.{lines_before}"
    return stem.with_name(f"{stem.name}.out"), stem.with_name(f"{stem.name}.err")


@domain_model
@dataclass(frozen=True)
class ResumedOutput:
    """The output a turn that resumed the session left, and what its name says of it."""

    path: Path
    generation: int
    lines_before: int


def resumed_output(runner_data: Path, conversation_id: str) -> ResumedOutput | None:
    """The newest resumed turn's output still there; ``None`` when there is none."""
    found: list[ResumedOutput] = []
    for path in sentinels_root(runner_data).glob(f"{conversation_id}.*.*.out"):
        generation, _, lines = path.name.removeprefix(f"{conversation_id}.").removesuffix(".out").partition(".")
        if generation.isdecimal() and lines.isdecimal():
            found.append(ResumedOutput(path, int(generation), int(lines)))
    return max(found, key=lambda each: each.generation, default=None)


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
