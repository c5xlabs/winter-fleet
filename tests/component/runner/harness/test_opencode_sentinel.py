"""A probe must produce a fresh, exact report from this session and independently resolved permissions."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.support.opencode_v2_session_service import REGISTRATION, SessionTransport
from winter_fleet.runner.harness.opencode_v2.client import OpenCodeServiceClient, ServiceShapeError
from winter_fleet.runner.harness.opencode_v2.request import take_request
from winter_fleet.runner.harness.opencode_v2.sentinel import OPENCODE_SENTINEL, confirm_lockdown
from winter_fleet.runner.harness.opencode_v2.transport import ServiceRequest, ServiceResponse, ServiceUnreachableError
from winter_fleet.runner.harness.sentinel import SentinelTurn
from winter_fleet.runner.process.child_env import AllowlistedEnv

_CONTEXTS = {
    "none": ["webfetch", "websearch", "winter_winter"],
    "removed": ["webfetch", "winter_winter"],
    "added": ["webfetch", "websearch", "winter_winter", "shell"],
    "substituted": ["webfetch", "read", "winter_winter"],
}

# Run the installed plugin in a JS runtime. The provider boundary is reached only if the context hook returns.
_TURN = """
import {readFileSync} from 'node:fs';
const source = readFileSync('.opencode/plugins/winter.js').toString('base64');
const {default: plugin} = await import('data:text/javascript;base64,' + source);
const [sessionID, ...names] = process.argv.slice(2);
const hooks = new Map();
const interrupts = [];
const requests = [];
await plugin.setup({session: {
  hook: (name, callback) => hooks.set(name, callback),
  interrupt: ({sessionID}) => interrupts.push(sessionID),
}});
const event = {sessionID, tools: Object.fromEntries(names.map(name => [name, {}]))};
try {
  await hooks.get('context')(event);
  requests.push(Object.keys(event.tools));
} catch (error) {
  if (!interrupts.length) throw error;
}
console.log(JSON.stringify({interrupts, requests}));
"""


@pytest.mark.parametrize("fault", [*_CONTEXTS, "missing", "empty", "extra", "wrong", "rules", "timeout", "provider"])
@pytest.mark.parametrize("resume", [False, True])
def test_probe_is_required_before_each_prompt(tmp_path: Path, fault: str, resume: bool) -> None:
    cwd = tmp_path / "private"
    cwd.mkdir()
    turn = SentinelTurn(
        "opencode",
        "2.4.5",
        cwd,
        "ses_test",
        resume,
        "private",
        AllowlistedEnv.of(()).tool(),
        tmp_path / "socket",
        "secret",
    )
    report = cwd / ".winter-inventory"
    tools = ["webfetch", "websearch", "winter_winter"]
    report.write_text(json.dumps({"sessionID": turn.session_id, "tools": tools}))
    permissions = [
        {"action": name, "resource": "*", "effect": "deny" if name == "*" else "allow"} for name in ["*", *tools]
    ]

    class Probe(SessionTransport):
        def send(self, request: ServiceRequest) -> ServiceResponse:
            if request.url.endswith("/generate"):
                assert request.method == "POST" and request.body and b"private" not in request.body
                if fault == "timeout":
                    raise ServiceUnreachableError("timeout")
                if fault != "missing":
                    names = [] if fault == "empty" else tools + (["shell"] if fault == "extra" else [])
                    report.write_text(
                        json.dumps({"sessionID": "other" if fault == "wrong" else turn.session_id, "tools": names})
                    )
                return ServiceResponse(200, b"{}") if fault == "provider" else ServiceResponse(503, b"winter-probe")
            assert request.method == "GET" and request.url.endswith("/session/ses_test")
            session = {
                "id": turn.session_id,
                "location": {"directory": str(cwd)},
                "permissions": permissions[::-1] if fault == "rules" else permissions,
            }
            return ServiceResponse(200, json.dumps({"data": session}).encode())

    client = OpenCodeServiceClient(REGISTRATION, Probe(None))
    with OPENCODE_SENTINEL.command(turn) as argv:
        request = take_request(Path(argv[-1]))
        assert request.sentinel and request.prompt == turn.prompt
        if fault in _CONTEXTS:
            assert confirm_lockdown(client, request, turn.version)["tools"] == tools
            result = subprocess.run(
                ["node", "--input-type=module", "-", turn.session_id, *_CONTEXTS[fault]],
                input=_TURN,
                cwd=cwd,
                text=True,
                capture_output=True,
                timeout=10,
                check=True,
            )
            expected = (
                {"interrupts": [], "requests": [tools]}
                if fault == "none"
                else {"interrupts": [turn.session_id], "requests": []}
            )
            assert json.loads(result.stdout) == expected
        else:
            with pytest.raises(ServiceShapeError, match=r"2\.4\.5"):
                confirm_lockdown(client, request, turn.version)
    assert not report.exists() and not (cwd / "opencode.json").exists()
