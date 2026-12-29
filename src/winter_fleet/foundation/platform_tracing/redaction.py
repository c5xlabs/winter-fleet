"""Remove access keys and URL queries and fragments before exporting finished spans."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import Link, SpanContext, Status, TraceState
from opentelemetry.util.types import AnyValue, Attributes

from winter_fleet.foundation.key_token import KEY_PATTERN

_DROPPED = frozenset({"url.query"})
_URLS = frozenset({"url.full", "http.url", "http.target"})


def redacted_text(value: str) -> str:
    return KEY_PATTERN.sub("[redacted]", value)


def _clean(value: AnyValue) -> AnyValue:
    if isinstance(value, str):
        return redacted_text(value)
    if isinstance(value, Mapping):
        return {redacted_text(key): _clean(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, bytes):
        return tuple(_clean(item) for item in value)
    return value


def _bare(value: AnyValue) -> AnyValue:
    if not isinstance(value, str):
        return value
    # The receiver may already have replaced user-info with "[redacted]". A URL parser
    # treats those brackets as an IPv6 literal. Only the two suffix delimiters matter here.
    return value.partition("?")[0].partition("#")[0]


def redacted(attributes: Attributes) -> dict[str, AnyValue]:
    return {
        redacted_text(key): _clean(_bare(value) if key in _URLS else value)
        for key, value in (attributes or {}).items()
        if key not in _DROPPED
    }


def redacted_resource(resource: Resource) -> Resource:
    # Resource labels are opaque metadata, even when named like span URL attributes.
    attributes = {redacted_text(key): _clean(value) for key, value in resource.attributes.items()}
    schema = redacted_text(resource.schema_url)
    if attributes == resource.attributes and schema == resource.schema_url:
        return resource
    return Resource(attributes, schema)


def _scope(scope: InstrumentationScope | None) -> InstrumentationScope | None:
    if scope is None:
        return None
    name = redacted_text(scope.name)
    version = redacted_text(scope.version) if scope.version else scope.version
    schema = redacted_text(scope.schema_url) if scope.schema_url else scope.schema_url
    attributes = redacted(scope.attributes)
    if (name, version, schema, attributes) == (scope.name, scope.version, scope.schema_url, scope.attributes or {}):
        return scope
    return InstrumentationScope(name, version, schema, attributes)


def _event(event: Event) -> Event:
    name = redacted_text(event.name)
    attributes = redacted(event.attributes)
    if name == event.name and attributes == (event.attributes or {}):
        return event
    return Event(name, attributes, event.timestamp)


def _context(context: SpanContext) -> SpanContext:
    state = context.trace_state
    if not state:
        return context
    # A replacement marker is legal in values but not in vendor names. Drop a matching vendor entirely.
    entries = [(name, redacted_text(value)) for name, value in state.items() if not KEY_PATTERN.search(name)]
    if entries == list(state.items()):
        return context
    return SpanContext(context.trace_id, context.span_id, context.is_remote, context.trace_flags, TraceState(entries))


def _link(link: Link) -> Link:
    attributes = redacted(link.attributes)
    context = _context(link.context)
    return link if context is link.context and attributes == (link.attributes or {}) else Link(context, attributes)


def _status(status: Status) -> Status:
    if not status.description:
        return status
    description = redacted_text(status.description)
    return status if description == status.description else Status(status.status_code, description)


class RedactingExporter(SpanExporter):
    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([self._rebuilt(span) for span in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)

    @staticmethod
    def _rebuilt(span: ReadableSpan) -> ReadableSpan:
        return ReadableSpan(
            name=redacted_text(span.name),
            context=_context(span.context) if span.context is not None else None,
            parent=_context(span.parent) if span.parent is not None else None,
            resource=redacted_resource(span.resource),
            attributes=redacted(span.attributes),
            events=tuple(_event(event) for event in span.events),
            links=tuple(_link(link) for link in span.links),
            kind=span.kind,
            status=_status(span.status),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=_scope(span.instrumentation_scope),
        )
