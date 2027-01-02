// bzh:frontend-domain-boundary — the one place the event-log wire is read.
import { openLookup, openUnknown } from 'fleet/core';
import { hubApi, type EventView } from 'fleet/hub-api';

import type { EventActor, EventLogEntry, EventSeverity, KnownEventSeverity } from './event-log.domain';

/** What a choice's label names its kind, for the kinds whose names an identity can share. */
const NAMED_KINDS: Readonly<Record<string, string>> = { key: 'Key', sentinel: 'Sentinel' };

/** The actor choices. A key and a sentinel read as what they are, since an identity can share their names. Two of a kind
 * sharing a name, as a replaced key and its replacement do, also carry the end of their ids. */
export function fromActorViews(actors: readonly hubApi.ActorView[]): EventActor[] {
  return actors.map(({ actor, kind, name }) => {
    if (!Object.hasOwn(NAMED_KINDS, kind)) return { value: actor, label: name };
    const shared = actors.filter((other) => other.kind === kind && other.name === name).length > 1;
    const label = `${NAMED_KINDS[kind]} ${name}`;
    return { value: actor, label: shared ? `${label} (${actor.slice(-4)})` : label };
  });
}

/** An event's severity; a value this build does not list reads as unknown, raw. */
export const eventSeverity = openLookup<hubApi.EventLogSeverity, EventSeverity>(
  { info: 'info', warning: 'warning', critical: 'critical' },
  openUnknown,
);

const WIRE_SEVERITY: Readonly<Record<KnownEventSeverity, hubApi.EventLogSeverity>> = {
  info: hubApi.EventLogSeverity.INFO,
  warning: hubApi.EventLogSeverity.WARNING,
  critical: hubApi.EventLogSeverity.CRITICAL,
};

/** A severity filter as `GET /api/events`'s own `severity` query param. */
export function toEventLogSeverity(severity: KnownEventSeverity): hubApi.EventLogSeverity {
  return WIRE_SEVERITY[severity];
}

/** An event-log row as the domain holds it. */
export function fromEventView(wire: EventView): EventLogEntry {
  return {
    act: wire.act ? {
      agent: wire.act.via_name ?? wire.act.via,
      identity: wire.act.identity?.name ?? null,
      person: wire.act.person?.name ?? null,
      action: wire.act.kind,
      subject: wire.act.subject.name || wire.act.subject.id,
    } : undefined,
    id: wire.id,
    recordedAt: wire.recorded_at,
    severity: eventSeverity(wire.severity),
    kind: wire.kind,
    message: wire.message,
    runnerId: wire.runner_id,
    runnerName: wire.runner_name,
    chunkId: wire.chunk_id,
    leaseId: wire.lease_id,
    nodeName: wire.node_name,
    detail: wire.detail,
  };
}
