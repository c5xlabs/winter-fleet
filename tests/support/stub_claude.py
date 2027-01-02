"""A stand-in ``claude`` that runs the plan beside it: what it reports, says, writes to its transcript and waits for.

``plan.json`` names them, and ``resumed.json`` those of a run that resumes a session; each run is recorded in ``runs.jsonl``, and a held run ends once ``release`` exists."""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

WAIT_SECONDS = 60


def _wait_for(path: Path) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not path.exists():
        if time.monotonic() > deadline:
            sys.exit(70)
        time.sleep(0.01)


def _say(event: object) -> None:
    print(json.dumps(event), flush=True)


def _ask_for_the_grant(root: Path, argv: list[str]) -> None:
    """Ask the tool server's socket for the wake, as its first call would, in a process of the session's own group."""
    if os.fork():
        return
    config = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())
    env = config["mcpServers"]["winter"]["env"]
    with socket.socket(socket.AF_UNIX) as asking:
        asking.connect(env["WR_SENTINEL_SOCKET"])
        asking.sendall(env["WR_SENTINEL_SECRET"].encode() + b"\n")
        reply = b"".join(iter(lambda: asking.recv(65536), b""))
    (root / "grant").write_bytes(reply)
    os._exit(0)


def main(root: Path, argv: list[str]) -> None:
    if argv == ["--version"]:
        print("2.1.400 (Claude Code)")
        return
    resumed = "--resume" in argv
    plan = json.loads((root / ("resumed.json" if resumed else "plan.json")).read_text())
    session = argv[argv.index("--resume" if resumed else "--session-id") + 1]
    run = {"argv": argv, "prompt": sys.stdin.read(), "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid()}
    with (root / "runs.jsonl").open("a") as runs:
        print(json.dumps(run), file=runs)
    if plan.get("asks"):
        _ask_for_the_grant(root, argv)
    if plan.get("descendant") and not os.fork():
        (root / "descendant").write_text(str(os.getpid()))
        time.sleep(WAIT_SECONDS)
        os._exit(0)
    opening = {"type": "system", "subtype": "init", "session_id": session, "tools": plan["tools"]}
    _say(plan.get("opening", opening))
    transcript = root / "projects" / os.getcwd().replace("/", "-") / f"{session}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("a" if resumed else "w") as said:
        said.write("".join(json.dumps(line) + "\n" for line in plan.get("transcript", [])))
    for event in plan.get("says", []):
        _say(event)
    if plan.get("held"):
        _wait_for(root / "release")
    if "result" in plan:
        _say(plan["result"])
    print(plan.get("stderr", ""), file=sys.stderr)
    sys.exit(plan.get("exit", 0))


if __name__ == "__main__":
    main(Path(__file__).parent, sys.argv[1:])
