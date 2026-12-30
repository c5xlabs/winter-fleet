"""The real step-access wire models against the mock hub subprocess."""

import hashlib
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx2
import pytest

from tests.support.fleet_launchers import REPO, runner_config
from tests.support.fleet_world import mint_world
from tests.support.loop_roots import stepper_of
from tests.support.mock_fleet import mock_hub, mock_hub_chunk_spec, poll_until, require_mock_fleet, service_gate
from tests.support.runner_fakes import loop_graph
from tests.support.runner_join import add_runner
from tests.support.scaffolding import url_of
from winter_fleet.foundation.clock import FixedClock
from winter_fleet.runner.loop.steps import Advance
from winter_fleet.wire.chunk import PersonLeftProblem
from winter_fleet.wire.flags import HubFlagOffProblem
from winter_fleet.wire.hub_access import (
    HubAccessRenewal,
    HubAccessRequest,
    HubAccessResponse,
    NoHubAccessProblem,
    RouteLostProblem,
)

pytestmark = [pytest.mark.service, service_gate]


def test_running_worker_keeps_step_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = require_mock_fleet()
    workspace, _, _ = mint_world(binaries, tmp_path / "scratch")
    monkeypatch.setenv("BLIZZARD_MOCK_HARNESS_FENCE", "1")
    monkeypatch.setenv("BLIZZARD_CLOCK", "controlled")
    monkeypatch.setenv("BLIZZARD_CLOCK_FENCE", "1")
    ready, finish = tmp_path / "ready", tmp_path / "finish"
    result = tmp_path / "identity"
    with mock_hub(binaries) as hub:
        hub.post("/_levers/fleet_flags", json={"payload": {"agent-access": True}}).raise_for_status()
        spec = mock_hub_chunk_spec(f"{REPO}/issues/1")
        node = spec["nodes"]["build"]
        node["acts_on_hub"] = True
        node["prompt"] = (
            "import hashlib, os, pathlib, time\n"
            "assert 'BZ_HUB_URL' not in os.environ\n"
            "digest = hashlib.sha256(os.environ['WH_TOKEN'].encode()).hexdigest()\n"
            f"pathlib.Path({str(ready)!r}).write_text('\\n'.join([os.environ['WH_URL'], os.environ['WH_TENANT'], digest]))\n"
            "for i in range(600):\n"
            f"    if pathlib.Path({str(finish)!r}).exists(): break\n"
            "    time.sleep(0.1)\n"
            "import json, urllib.error, urllib.request\n"
            "def identify(token):\n"
            "    headers = {'Authorization': 'Bearer ' + token} if token else {}\n"
            "    req = urllib.request.Request(os.environ['WH_URL'] + '/api/me', headers=headers)\n"
            "    try:\n"
            "        with urllib.request.urlopen(req, timeout=5) as response:\n"
            "            return json.load(response)['user_id']\n"
            "    except urllib.error.HTTPError as error:\n"
            "        return str(error.code)\n"
            "answers = [identify(os.environ['WH_TOKEN']), identify('wfw_' + 'x'*49), identify(None)]\n"
            f"pathlib.Path({str(result)!r}).write_text('\\n'.join(answers))\n"
        )
        chunk = hub.post("/_seed/chunk", json=spec).json()["chunk_id"]
        hub.post("/_levers/hub_access", json={"chunk_id": chunk, "payload": {"answer": "granted"}}).raise_for_status()
        config = runner_config(tmp_path / "runner", workspace, binaries, url_of(hub))
        config = replace(config, worker_env_values=(("WH_URL", "overlay"), ("BZ_HUB_URL", "legacy")))
        path = f"/api/fleet/chunks/{chunk}/hub-access"
        issued: list[str] = []
        expiries: list[str] = []

        def observe(response: httpx2.Response) -> None:
            if response.url.path in (path, path + "/renewals"):
                response.read()
                body = response.json()
                expiries.append(body["expires_at"])
                if response.url.path == path:
                    issued.extend(
                        [body["hub_url"], body["tenant_id"], hashlib.sha256(body["token"].encode()).hexdigest()]
                    )

        with loop_graph(config) as graph:
            stepper = stepper_of(graph, config)
            try:
                ctx = stepper._context()  # pyright: ignore[reportPrivateUsage]
                client = stepper._client  # pyright: ignore[reportPrivateUsage]
                assert client is not None
                client.event_hooks["response"].append(observe)
                stepper.tick_once()
                assert poll_until(lambda: ready.exists() and ready.stat().st_size > 0, timeout=10)
                assert ready.read_text().splitlines() == issued
                clock = FixedClock(ctx.clock.now())
                for _ in range(4):
                    hub.post("/_clock", json={"advance_seconds": 300}).raise_for_status()
                    clock.advance(timedelta(minutes=5))
                    Advance(replace(ctx, clock=clock)).run()
                assert len(expiries) == 5 and expiries == sorted(set(expiries))
                finish.touch()
                assert poll_until(lambda: result.exists() and result.stat().st_size > 0, timeout=10)
                assert result.read_text().splitlines() == [f"agent:{chunk}", "401", "operator"]
            finally:
                finish.touch()
                stepper.close()


def test_mock_step_access_answers_match_hub_models() -> None:
    with mock_hub(require_mock_fleet()) as hub:
        _, token = add_runner(hub, "holder")
        hub.headers["Authorization"] = f"Bearer {token}"
        registration = hub.post(
            "/api/fleet/runners",
            json={"workspace_id": "w", "capabilities": [{"harness_id": "claude_code", "default": True}]},
        )
        registration.raise_for_status()
        graph = {"entry": "work", "nodes": {"work": {"executor": "runner"}}}
        chunk = hub.post("/_seed/chunk", json=graph).json()["chunk_id"]
        claim = hub.post("/api/fleet/routes", json={"chunk_id": chunk, "workspace_id": "w", "environment_ids": ["e"]})
        claim.raise_for_status()
        body = HubAccessRequest(route_token=claim.json()["route_token"]).model_dump(mode="json")
        path = f"/api/fleet/chunks/{chunk}/hub-access"
        for endpoint in (path, f"{path}/renewals"):
            disabled = hub.post(endpoint, json=body)
            assert disabled.status_code == 404
            assert HubFlagOffProblem.model_validate(disabled.json()).flag == "agent-access"
        hub.post("/_levers/fleet_flags", json={"payload": {"agent-access": True}}).raise_for_status()
        for endpoint in (path, f"{path}/renewals"):
            for answer, status, model in (
                ("no-hub-access", 404, NoHubAccessProblem),
                ("person-left", 409, PersonLeftProblem),
                ("route-lost", 409, RouteLostProblem),
            ):
                script = {"chunk_id": chunk, "remaining": 1, "payload": {"answer": answer}}
                hub.post("/_levers/hub_access", json=script).raise_for_status()
                refused = hub.post(endpoint, json=body)
                assert refused.status_code == status
                assert model.model_validate(refused.json()).status == status

        hub.post("/_levers/hub_access", json={"chunk_id": chunk, "payload": {"answer": "granted"}}).raise_for_status()
        premature = hub.post(f"{path}/renewals", json=body)
        assert premature.status_code == 404
        assert NoHubAccessProblem.model_validate(premature.json()).status == 404
        issued = HubAccessResponse.model_validate(hub.post(path, json=body).json())
        assert issued.hub_url == url_of(hub)
        assert issued.tenant_id == registration.json()["tenant_id"]
        renewed = hub.post(f"{path}/renewals", json=body).json()
        assert set(renewed) == {"expires_at"}
        assert HubAccessRenewal.model_validate(renewed).expires_at >= issued.expires_at
