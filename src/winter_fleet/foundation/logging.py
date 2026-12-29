"""structlog wiring (``bzh:structlog-logging``), routed to **stderr**.

Diagnostics go to stderr so a daemon's stdout stays a clean surface."""

from __future__ import annotations

import re
import sys
from typing import TextIO, cast

import structlog

from winter_fleet.foundation.key_token import KEY_PATTERN
from winter_fleet.foundation.setting_names import SettingName

_configured: type[LogFormat] | None = None
#: The variable that overrides the renderer regardless of TTY — ``json`` / ``console`` (case-insensitive), anything
#: else falling through to TTY detection. Each role reads its own; ``None`` until the process selects its role.
_format_setting: SettingName | None = None

# Console colors end in a word character ("m"), hiding a following key's leading word boundary.
_COLOR = re.compile(r"(\x1b\[[0-9;]*m)")


def _redact_fields(_logger: object, _method: str, event: structlog.types.EventDict) -> structlog.types.EventDict:
    # Redact before JSON escapes a newline or tab into a word character next to a key.
    return {KEY_PATTERN.sub("[redacted]", name): _redact_value(value) for name, value in event.items()}


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return KEY_PATTERN.sub("[redacted]", value)
    if isinstance(value, dict):
        return {_redact_value(k): _redact_value(v) for k, v in cast(dict[object, object], value).items()}
    if isinstance(value, list):
        return [_redact_value(item) for item in cast(list[object], value)]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in cast(tuple[object, ...], value))
    return value


class LiveStderr:
    """A file-like proxy resolving ``sys.stderr`` fresh on every write (pinned by
    ``tests/unit/foundation/test_logging.py::test_a_cached_logger_survives_a_replaced_stderr``)."""

    def write(self, message: str) -> None:
        # Console tracebacks only exist after rendering. Scrub the complete line for both formats.
        sys.stderr.write("".join(KEY_PATTERN.sub("[redacted]", part) for part in _COLOR.split(message)))

    def flush(self) -> None:
        sys.stderr.flush()


class LogFormat:
    """A renderer and the exception processors its chain needs in front of it."""

    @classmethod
    def of(cls, json_logs: bool | None, setting: SettingName | None = None) -> LogFormat:
        """Pick the renderer: explicit arg > the role's format variable (``setting``, else the selected one) > TTY
        detection."""
        if json_logs is not None:
            return Json() if json_logs else Console()
        setting = setting or _format_setting
        fmt = ((setting.read() if setting is not None else None) or "").strip().lower()
        if fmt == "json":
            return Json()
        if fmt in {"console", "text"}:
            return Console()
        return Json() if not sys.stderr.isatty() else Console()

    def renderer(self) -> structlog.types.Processor:
        raise NotImplementedError

    def exception_processors(self) -> list[structlog.types.Processor]:
        """What turns a call's ``exc_info`` into a traceback this renderer will emit.

        Abstract like :meth:`renderer`, so a format that formats no traceback of its own
        must say so rather than inherit the silence as a default."""
        raise NotImplementedError

    def apply(self) -> None:
        structlog.configure(
            processors=[
                # A request's bound context — the tenant it acts in — joins every line it logs.
                structlog.contextvars.merge_contextvars,
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt="iso"),
                *self.exception_processors(),
                _redact_fields,
                self.renderer(),
            ],
            logger_factory=structlog.PrintLoggerFactory(file=cast(TextIO, LiveStderr())),
            cache_logger_on_first_use=True,
        )


class Json(LogFormat):
    def renderer(self) -> structlog.types.Processor:
        return structlog.processors.JSONRenderer()

    def exception_processors(self) -> list[structlog.types.Processor]:
        """``format_exc_info`` renders the traceback into an ``exception`` field, which the
        JSON renderer alone will not do — without it every ``log.exception`` ships
        ``"exc_info": true`` and no trace at all."""
        return [structlog.processors.format_exc_info]


class Console(LogFormat):
    def renderer(self) -> structlog.types.Processor:
        """``exception_formatter`` is pinned to ``plain_traceback``; see
        ``test_console_leaves_the_traceback_to_its_own_renderer``."""
        return structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback)

    def exception_processors(self) -> list[structlog.types.Processor]:
        """None: ``ConsoleRenderer`` renders ``exc_info`` itself, and formatting it first
        would take that away from it."""
        return []


def configure(*, json_logs: bool | None = None) -> None:
    """Configure structlog once. ``json_logs`` overrides the env and TTY defaults."""
    global _configured
    if _configured is not None:
        return
    chosen = LogFormat.of(json_logs)
    chosen.apply()
    _configured = type(chosen)


def select(setting: SettingName) -> None:
    """Read the log format from ``setting`` — the running role's variable — re-applying it when it changes the
    renderer already configured."""
    global _configured, _format_setting
    _format_setting = setting
    if _configured is None:
        return
    chosen = LogFormat.of(None)
    if type(chosen) is not _configured:
        chosen.apply()
        _configured = type(chosen)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structlog logger bound to ``name``, configuring once."""
    configure()
    return structlog.get_logger(name)
