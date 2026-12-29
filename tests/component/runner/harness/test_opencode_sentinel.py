"""A probe must produce a fresh, exact report from this session and independently resolved permissions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.opencode_v2_session_service import REGISTRATION, SessionTransport
from winter_fleet.runner.harness.opencode_v2.client import OpenCodeServiceClient, ServiceShapeError
from winter_fleet.runner.harness.opencode_v2.request import take_request
from winter_fleet.runner.harness.opencode_v2.sentinel import OPENCODE_SENTINEL, confirm_lockdown
from winter_fleet.runner.harness.opencode_v2.transport import ServiceRequest, ServiceResponse, ServiceUnreachableError
from winter_fleet.runner.harness.sentinel import SentinelTurn
from winter_fleet.runner.process.child_env import AllowlistedEnv


@pytest.mark.parametrize("fault", ["none", "missing", "empty", "extra", "wrong", "rules", "timeout", "provider"])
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
        if fault == "none":
            assert confirm_lockdown(client, request, turn.version)["tools"] == tools
        else:
            with pytest.raises(ServiceShapeError, match=r"2\.4\.5"):
                confirm_lockdown(client, request, turn.version)
    assert not report.exists() and not (cwd / "opencode.json").exists()
