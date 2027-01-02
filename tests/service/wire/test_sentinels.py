"""A runner's calls on a sentinel, made by the mock runner against the real hub and against the mock hub. Both answer
alike, and every answer reads as the wire's own model."""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from tests.support.fleet_launchers import await_http, terminate
from tests.support.mock_fleet import mock_hub, mock_runner, require_mock_fleet, service_gate
from tests.support.scaffolding import LISTENING_FILE, await_listening_url, listening_args, spawn_daemon, url_of
from tests.support.sentinel_world import turn
from winter_fleet import __version__
from winter_fleet.wire.sentinel_lease import (
    CONVERSATION_NOT_FOUND,
    LEASE_LOST,
    WAKE_NOT_IN_HAND,
    SentinelClosedResponse,
    SentinelConversation,
    SentinelRenewalResponse,
    SentinelStartedResponse,
    SentinelTakeResponse,
    SentinelTurnsResponse,
)

pytestmark = [pytest.mark.service, service_gate]

_SENTINEL = "gardener"


@contextlib.contextmanager
def _real_hub(tmp_path: Path) -> Generator[httpx2.Client]:
    """The real hub, its flag on, with one tenant sentinel woken twice by hand."""
    hub_dir = tmp_path / "hub"
    service_bin = str(Path(sys.executable).parent / "winter-fleet")
    subprocess.run([service_bin, "hub", "init", str(hub_dir)], check=True, capture_output=True, text=True)
    config = hub_dir / "winter-hub.toml"
    config.write_text(f"{config.read_text()}\n[flags]\nproject-access = true\nsentinels = true\n")
    log, listening = hub_dir / "daemon.log", hub_dir / LISTENING_FILE
    proc = spawn_daemon(
        [service_bin, "hub", "host", "--dir", str(hub_dir), "--host", "127.0.0.1", *listening_args(listening, 0)],
        log=log,
    )
    try:
        with httpx2.Client(base_url=await_listening_url(proc, listening, log=log), timeout=30.0) as hub:
            await_http(proc, hub, "/api/health", log=log)
            admin = next(role["role_id"] for role in hub.get("/api/roles").json() if role["builtin"] == "admin")
            keeper = {"name": "keeper", "role_id": admin, "area": {"kind": "tenant"}}
            hub.post("/api/identities", json=keeper).raise_for_status()
            definition = {
                "name": _SENTINEL,
                "lifetime_scope": "tenant",
                "acts_as": "keeper",
                "wake": ["garden.proposal.raised"],
                "session": {"model": ["advanced"]},
                "instructions": "Read it.",
            }
            defined = hub.put("/api/sentinels", json=definition)
            assert defined.status_code == 200, defined.text
            for _ in range(2):
                hub.post(f"/api/sentinels/{_SENTINEL}/wakes", json={}).raise_for_status()
            yield hub
    finally:
        terminate(proc)


@contextlib.contextmanager
def _mock_hub(tmp_path: Path) -> Generator[httpx2.Client]:
    """The mock hub holding what :func:`_real_hub` does."""
    with mock_hub(require_mock_fleet(), log_dir=tmp_path) as hub:
        hub.post("/_levers/fleet_flags", json={"payload": {"sentinels": True}}).raise_for_status()
        seat: dict[str, Any] = {"name": _SENTINEL, "instructions": "Read it.", "wakes": [{}, {}]}
        hub.post("/_seed/sentinels", json=seat).raise_for_status()
        yield hub


def _drive(runner: httpx2.Client, verb: str, **body: Any) -> dict[str, Any]:
    answered = runner.post(f"/_drive/{verb}", json=body)
    assert answered.status_code == 200, answered.text
    return answered.json()


def _register(runner: httpx2.Client, entry: dict[str, Any]) -> None:
    registered = _drive(runner, "register", sentinels=[entry])
    assert registered["status"] in (200, 201), registered


def _ok(runner: httpx2.Client, verb: str, **body: Any) -> Any:
    answer = _drive(runner, verb, **body)
    assert answer["status"] == 200, answer
    return answer["response"]


def _refusal(runner: httpx2.Client, verb: str, **body: Any) -> tuple[int, str]:
    answer = _drive(runner, verb, **body)
    return answer["status"], answer["response"]["type"]


def _take(runner: httpx2.Client, **body: Any) -> SentinelTakeResponse:
    return SentinelTakeResponse.model_validate(_ok(runner, "take-sentinel", **body))


def _taken(runner: httpx2.Client) -> SentinelConversation:
    taken = _take(runner).conversation
    assert taken is not None
    return taken


@pytest.mark.parametrize("serve", [_real_hub, _mock_hub], ids=["real-hub", "mock-hub"])
def test_the_mock_runner_works_a_sentinel_at_either_hub(
    serve: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Take, renew, start and close through both wakes, each refusal by its name, then the seat given up."""
    bin_dir = require_mock_fleet()
    monkeypatch.setenv("WR_MOCK_RUNNER_VERSION", __version__)
    with (
        serve(tmp_path) as hub,
        mock_runner(bin_dir, url_of(hub), name="one") as one,
        mock_runner(bin_dir, url_of(hub), name="two") as two,
    ):
        _register(one, {"serves": "tenant"})
        _register(two, {"serves": "tenant", "counts": True})

        busy = _take(two, counted_free=False)
        assert busy.conversation is None
        assert [(w.sentinel, w.serves, w.reason) for w in busy.waiting] == [(_SENTINEL, True, "agents-busy")]

        held = _taken(one)
        assert (held.sentinel.name, held.sentinel.project, held.instructions) == (_SENTINEL, None, "Read it.")
        assert (held.wake.kind, held.wake.queued_behind) == ("by-hand", 1)
        assert held.hub_access is not None
        assert re.fullmatch("wfw_[A-Za-z0-9]{49}", held.hub_access.token)
        assert held.hub_access.hub_url == url_of(hub).rstrip("/")
        assert [w.reason for w in _take(two).waiting] == ["held"]

        conversation = {"conversation_id": held.conversation_id, "version": held.lease.version}
        first = {**conversation, "wake_id": held.wake.wake_id}
        SentinelRenewalResponse.model_validate(_ok(one, "renew-conversation", **conversation))
        assert _refusal(one, "close-wake", **first) == (409, WAKE_NOT_IN_HAND)
        assert _refusal(two, "renew-conversation", **conversation) == (404, CONVERSATION_NOT_FOUND)
        stale = {**conversation, "version": held.lease.version + 1}
        assert _refusal(one, "renew-conversation", **stale) == (409, LEASE_LOST)

        started = SentinelStartedResponse.model_validate(_ok(one, "start-wake", **first))
        assert _ok(one, "start-wake", **first) == started.model_dump(mode="json")
        closed = SentinelClosedResponse.model_validate(_ok(one, "close-wake", **first))
        assert closed.next is not None and closed.stop is None
        assert closed.next.queued_behind == 0
        assert SentinelClosedResponse.model_validate(_ok(one, "close-wake", **first)) == closed

        late = _ok(one, "ship-turns", **conversation, from_seq=1, turns=[turn("two", held.wake.wake_id)])
        assert SentinelTurnsResponse.model_validate(late).next_seq == 0
        both = [turn("one", held.wake.wake_id), turn("changed", held.wake.wake_id)]
        filled = _ok(one, "ship-turns", **conversation, from_seq=0, turns=both, context_tokens=62000)
        assert SentinelTurnsResponse.model_validate(filled).next_seq == 2
        assert _refusal(two, "ship-turns", **conversation, from_seq=2, turns=[]) == (404, CONVERSATION_NOT_FOUND)

        # The same run twice, and one under a lease since lost: each is taken, and another runner's is not.
        run = {**conversation, "invocation_id": f"{held.conversation_id}.0", "cost_usd": 0.25}
        assert [_drive(one, "record-invocation", **run)["status"] for _ in range(2)] == [204, 204]
        assert _drive(one, "record-invocation", **{**run, "version": held.lease.version + 1})["status"] == 204
        assert _refusal(two, "record-invocation", **run) == (404, CONVERSATION_NOT_FOUND)

        second = {**conversation, "wake_id": closed.next.wake_id}
        _ok(one, "start-wake", **second)
        emptied = SentinelClosedResponse.model_validate(_ok(one, "close-wake", **second))
        assert (emptied.next, emptied.stop) == (None, "queue-empty")

        assert _drive(one, "end-conversation", **conversation)["status"] == 204
        assert _refusal(one, "renew-conversation", **conversation) == (409, LEASE_LOST)
        last = _ok(one, "ship-turns", **conversation, from_seq=2, turns=[turn("three", closed.next.wake_id)])
        assert SentinelTurnsResponse.model_validate(last).next_seq == 3
        assert _take(two) == SentinelTakeResponse()
