"""A private OpenCode location per conversation. Probe the provider-bound inventory before every prompt."""

from __future__ import annotations

import json
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from packaging.specifiers import SpecifierSet

from winter_fleet.foundation.ids import Id
from winter_fleet.runner.harness import harness_shared
from winter_fleet.runner.harness.adapter import HarnessSpawnError
from winter_fleet.runner.harness.admission import version_admitted
from winter_fleet.runner.harness.autonomy import Autonomy
from winter_fleet.runner.harness.json_value import JsonObject, decode_json
from winter_fleet.runner.harness.opencode_v2.client import (
    ModelReference,
    OpenCodeServiceClient,
    PermissionEffect,
    PermissionRule,
    ServiceRequestError,
    ServiceShapeError,
)
from winter_fleet.runner.harness.opencode_v2.request import SESSION_ID_PREFIX, DriveKind, DriveRequest, write_request
from winter_fleet.runner.harness.opencode_v2.transport import ServiceUnreachableError
from winter_fleet.runner.harness.opencode_v2.version import normalize_opencode_v2_version
from winter_fleet.runner.harness.sentinel import ModelReply, ProviderRefusal, SentinelLaunch, SentinelTurn

TOOLS = ("webfetch", "websearch", "winter_winter")
RULES = (
    PermissionRule("*", "*", PermissionEffect.DENY),
    *(PermissionRule(tool, "*", PermissionEffect.ALLOW) for tool in TOOLS),
)
_REPORT = ".winter-inventory"
_PLUGIN = """import { writeFileSync } from 'node:fs';
export default {id: 'winter-sentinel', async setup(ctx) {
  const {session, report, tools} = SETTINGS;
  await ctx.session.hook('http.request', async event => {
    if (event.kind !== 'generate') return;
    event.response = new Response('winter-probe', {status: 400});
    const body = await event.request.clone().json();
    const names = body.tools.map(t => t.name ?? t.function?.name);
    writeFileSync(report, JSON.stringify({sessionID:event.sessionID, tools:names}), {flag:'wx', mode:0o600});
  });
  await ctx.session.hook('context', async event => {
    const names = Object.keys(event.tools ?? {});
    if (event.sessionID === session && names.length === tools.length && names.every(n => tools.includes(n))) return;
    event.tools = {};
    void ctx.session.interrupt({sessionID:event.sessionID});
    throw new Error('Unexpected sentinel context');
  });
}};
"""


def supported(raw: str) -> bool:
    version = normalize_opencode_v2_version(raw)
    return version is not None and version_admitted(version, SpecifierSet(">=2.4.4,<3"))


def _failure(version: str) -> str:
    return f"{version}: this harness cannot be held to a sentinel's tools"


@contextmanager
def _command(turn: SentinelTurn) -> Generator[list[str]]:
    if not supported(turn.version):
        raise HarnessSpawnError(_failure(turn.version))
    binary = str(Path(sys.executable).with_name("winter-fleet"))
    server = {
        "type": "local",
        "command": [binary, "runner", "sentinel-tool"],
        "codemode": False,
        "environment": {"WR_SENTINEL_SOCKET": str(turn.socket), "WR_SENTINEL_SECRET": turn.secret},
    }
    config = turn.cwd / "opencode.json"
    plugin = turn.cwd / ".opencode/plugins/winter.js"
    plugin.parent.mkdir(parents=True, exist_ok=True)
    report = turn.cwd / _REPORT
    settings = {"session": turn.session_id, "report": str(report), "tools": TOOLS}
    window = harness_shared.parse_compaction_window(turn.compaction_window)
    request = DriveRequest(
        DriveKind.RESUME if turn.resume else DriveKind.SPAWN,
        turn.session_id,
        str(turn.cwd),
        turn.prompt,
        "sentinel",
        turn.session_id,
        Autonomy.Normal,
        model=ModelReference.parse(turn.model or "", turn.effort),
        compaction_tokens=window.tokens if isinstance(window, harness_shared.CompactionWindow) else None,
        rules=RULES,
        sentinel=True,
    )
    config.touch(mode=0o600, exist_ok=False)
    path = None
    try:
        path = write_request(turn.cwd.parent, request, prefix=f"{turn.cwd.name}.")
        config.write_text(json.dumps({"mcp": {"winter": server}, "websearch": {"provider": "random"}}))
        plugin.write_text(_PLUGIN.replace("SETTINGS", json.dumps(settings)))
        yield [binary, "runner", "opencode", "drive", "--request", str(path)]
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
        for item in (config, plugin, report):
            item.unlink(missing_ok=True)


def _reported(opening: JsonObject) -> tuple[str, ...]:
    tools = opening.get("tools")
    if opening.get("permissions") != [rule.payload() for rule in RULES] or not isinstance(tools, list):
        return ()
    return tuple(name if isinstance(name, str) else "" for name in tools)


def _reply(event: JsonObject) -> ModelReply | ProviderRefusal | None:
    if event.get("record") == "reply":
        return ModelReply()
    if event.get("record") == "error":
        return ProviderRefusal(str(event.get("message") or "provider error"))
    return None


OPENCODE_SENTINEL = SentinelLaunch(
    _command,
    _reported,
    TOOLS,
    reply=_reply,
    mint_session=lambda at: Id.mint_at(SESSION_ID_PREFIX, at).value,
    session_key="sessionID",
    supports=supported,
)


def confirm_lockdown(client: OpenCodeServiceClient, request: DriveRequest, version: str) -> JsonObject:
    """Only the local hook can write the report. Never accept a provider's response as evidence."""
    sid = request.session_id
    report = Path(request.directory) / _REPORT
    failure = ServiceShapeError(_failure(version))
    if not supported(version) or request.rules != RULES or request.autonomy != Autonomy.Normal:
        raise failure
    try:
        report.unlink(missing_ok=True)
        try:
            client.generate_probe(sid)
        except ServiceRequestError as exc:
            if exc.status != 503 or "winter-probe" not in exc.detail:
                raise failure from exc
        else:
            raise failure
        opening = decode_json(report.read_bytes())
        session = client.session(sid)
        if (
            not isinstance(opening, dict)
            or session.get("id") != sid
            or session.get("location") != {"directory": request.directory}
        ):
            raise failure
        opening["permissions"] = session.get("permissions")
        if not OPENCODE_SENTINEL.matches(opening, sid):
            raise failure
        return opening
    except (OSError, ValueError, ServiceUnreachableError, ServiceRequestError) as exc:
        raise ServiceShapeError(_failure(version)) from exc
