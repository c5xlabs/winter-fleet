"""Claude Code's restricted turn, fresh or resumed."""

from __future__ import annotations

import json
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from tempfile import NamedTemporaryFile

from winter_fleet.runner.harness.json_value import JsonObject
from winter_fleet.runner.harness.sentinel import ModelReply, ProviderRefusal, SentinelLaunch, SentinelTurn

_TOOLS = ("WebSearch", "WebFetch", "mcp__winter__winter")


@contextmanager
def _command(turn: SentinelTurn) -> Generator[list[str]]:
    server = {
        "type": "stdio",
        "command": "winter-fleet",
        "args": ["runner", "sentinel-tool"],
        "env": {"WR_SENTINEL_SOCKET": str(turn.socket), "WR_SENTINEL_SECRET": turn.secret},
    }
    # A private sibling named for the session's directory, never a file inside it or inline JSON in argv.
    prefix = f"{turn.cwd.name}."
    with NamedTemporaryFile("w", dir=turn.cwd.parent, prefix=prefix, suffix=".json", encoding="utf-8") as config:
        json.dump({"mcpServers": {"winter": server}}, config)
        config.flush()
        yield [
            turn.binary,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--resume" if turn.resume else "--session-id",
            turn.session_id,
            *(["--model", turn.model] if turn.model else []),
            *(["--effort", turn.effort] if turn.effort else []),
            *(["--autocompact", turn.compaction_window] if turn.compaction_window else []),
            "--tools",
            ",".join(_TOOLS[:2]),
            "--strict-mcp-config",
            "--mcp-config",
            config.name,
            "--setting-sources",
            "",
            "--disable-slash-commands",
            "--permission-mode",
            "dontAsk",
            "--allowedTools",
            *_TOOLS,
        ]


def _reported_tools(opening: JsonObject) -> tuple[str, ...]:
    if opening.get("type") != "system" or opening.get("subtype") != "init":
        return ()
    tools = opening.get("tools")
    if not isinstance(tools, list):
        return ()
    return tuple(tool if isinstance(tool, str) else "" for tool in tools)


def _reply(event: JsonObject) -> ModelReply | ProviderRefusal | None:
    """The CLI prints a provider error as an assistant message of its own making, marked with the error's kind."""
    if event.get("type") != "assistant":
        return None
    error = event.get("error")
    if event.get("is_api_error_message") is True or event.get("isApiErrorMessage") is True or error is not None:
        return ProviderRefusal(_text(event) or str(error or "provider error"))
    return ModelReply()


def _text(event: JsonObject) -> str:
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    blocks = content if isinstance(content, list) else []
    texts = [block.get("text") for block in blocks if isinstance(block, dict) and block.get("type") == "text"]
    return "\n".join(text for text in texts if isinstance(text, str))


CLAUDE_SENTINEL = SentinelLaunch(
    _command, _reported_tools, _TOOLS, reply=_reply, mint_session=lambda _: str(uuid.uuid4())
)
