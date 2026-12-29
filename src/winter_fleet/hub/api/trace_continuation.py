"""The hub continues an incoming trace only for a caller whose credential resolves, never over a websocket;
anyone else starts a fresh root. FastAPI's telemetry extracts the headers before any middleware, so the gate
wraps it. The hub's app also documents the tenant header its routes read, once, in its spec."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from winter_fleet.foundation.platform_tracing.handle import IPlatformTracing
from winter_fleet.foundation.registry.interface import ServiceAbsent
from winter_fleet.hub.api.auth_session import (
    DEPRECATED_TENANT_HEADER_COMPONENT,
    DEPRECATED_TENANT_HEADER_PARAMETER,
    TENANT_HEADER_COMPONENT,
    TENANT_HEADER_PARAMETER,
    PresentedSession,
)
from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException

_TRACE_HEADERS = frozenset({b"traceparent", b"tracestate", b"baggage"})


PrincipalCheck = Callable[[Request], bool]


def principal_check(
    runner_resolves: PrincipalCheck, identity_resolves: PrincipalCheck, *, none_mode: bool
) -> PrincipalCheck:
    """Build the pre-routing gate from named auth capabilities, without retaining a resolver.

    A step bearer takes precedence in either mode. The implicit operator has no verified credential.
    An unavailable auth service likewise starts a fresh trace.
    """

    def check(request: Request) -> bool:
        try:
            if PresentedSession(request).step_token() is not None:
                return identity_resolves(request)
            return runner_resolves(request) or (not none_mode and identity_resolves(request))
        except (ServiceAbsent, ProblemHTTPException):
            return False

    return check


class TraceGatedFastAPI(FastAPI):
    #: Installed at composition and replaced alongside the process in the process-replacement test seam.
    principal_check: PrincipalCheck

    def __init__(self, *args: Any, platform_tracing: IPlatformTracing, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.platform_tracing = platform_tracing

    def openapi(self) -> dict[str, Any]:
        """The spec, documenting the tenant header and its deprecated spelling once, under ``components.parameters``."""
        if self.openapi_schema is None:
            spec = super().openapi()
            parameters = spec.setdefault("components", {}).setdefault("parameters", {})
            parameters[TENANT_HEADER_COMPONENT] = TENANT_HEADER_PARAMETER
            parameters[DEPRECATED_TENANT_HEADER_COMPONENT] = DEPRECATED_TENANT_HEADER_PARAMETER
        return super().openapi()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and (
            _carries_trace_headers(scope)
            or (scope["type"] == "http" and PresentedSession(Request(scope)).step_token() is not None)
        ):
            # Cache step attribution even on public routes without an incoming parent.
            scope["app"] = self
            if scope["type"] == "websocket" or not await run_in_threadpool(self._resolves, scope):
                scope["headers"] = [(k, v) for k, v in scope["headers"] if k.lower() not in _TRACE_HEADERS]
        await super().__call__(scope, receive, send)

    def _resolves(self, scope: Scope) -> bool:
        with self.platform_tracing.suppressed():
            return self.principal_check(Request(scope))


def _carries_trace_headers(scope: Scope) -> bool:
    return any(k.lower() in _TRACE_HEADERS for k, _ in scope["headers"])
