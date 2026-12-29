import { injectQuery } from '@tanstack/angular-query-experimental';

import { LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/core';
import { type EventView, hubApi, listEventsApiEventsGet } from 'fleet/hub-api';
import type { EventLogEntry, KnownEventSeverity } from './event-log.domain';
import { fromActorView, fromEventView, toEventLogSeverity } from './event-log.translate';
import { hubEventsKey, lensedKey } from '../core/query-keys';
import { can, injectMeQuery } from '../core/auth/me.query';
import { injectProjectFilter } from '../core/project-filter';

/** The event feed's filter axes — `null`/`undefined` on any of them means
 * "unfiltered" for that axis, matching the hub's own query-param contract. */
export interface HubEventsFilters {
  readonly actor?: string | null;
  readonly target?: { id: string; at: string; until: string; kind: string; chunk: string | null } | null;
  readonly severity?: KnownEventSeverity | null;
  readonly runnerId?: string | null;
  readonly chunkId?: string | null;
}

export function injectEventActorsQuery() {
  const me = injectMeQuery();
  const projectFilter = injectProjectFilter();
  return injectQuery(() => {
    const session = me.data();
    const project = projectFilter();
    return {
      enabled: !!session,
      queryKey: lensedKey([...hubEventsKey, 'actors', session?.user_id, session?.reach], project),
      queryFn: async ({ signal }) => {
        const { data, error } = await hubApi.listEventActorsApiEventsActorsGet({
          query: { project: project ?? undefined }, signal, throwOnError: false,
        });
        if (error) throw error;
        return (data ?? []).map(fromActorView);
      },
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
    };
  });
}

/**
 * Hub `GET /api/events` read — the operational event feed, through
 * TanStack Query and the generated hub client (bzh:generated-client). `filters`
 * is a function so a caller-owned signal set recomputes it reactively; each
 * distinct filter combination rides in the query key, so it caches as its own
 * entry — same idiom as {@link injectHubFleetSpendDomainQuery}'s `since` window. The project lens is one more axis, read
 * from the shell rather than the caller: under a lens the read sends `?project=` (the hub keeps the events of the
 * project's chunks and of the runners that serve it) and keys on it.
 *
 * Freshness: `EVENT_INVALIDATION_REGISTRY` (`web/projects/hub/src/app/core/live/hub-live-updates.ts`).
 */
export function injectHubEventsQuery(filters: () => HubEventsFilters = () => ({})) {
  const me = injectMeQuery();
  const projectFilter = injectProjectFilter();
  return injectQuery(() => {
    const f = filters();
    const project = projectFilter();
    const session = me.data();
    const runner = can(session, 'fleet:view') ? f.runnerId ?? null : null;
    const target = f.target ?? null;
    const chunk = target ? target.chunk : f.chunkId ?? null;
    return {
      enabled: !!session,
      queryKey: lensedKey([...hubEventsKey, session?.user_id, session?.reach, f.severity ?? null, runner, chunk, target, f.actor ?? null], project),
      queryFn: async ({ signal }): Promise<EventView[]> => {
        let cursor: string | undefined;
        // Only detail links page through ties in their narrow timestamp window.
        for (let page = 0; page < 10; page++) {
          const { data, error } = await listEventsApiEventsGet({
            query: {
              actor: f.actor ?? undefined,
              severity: f.severity ? toEventLogSeverity(f.severity) : undefined,
              runner_id: runner ?? undefined,
              chunk_id: chunk ?? undefined,
              project: project ?? undefined,
              since: target?.at, until: target?.until, kind: target?.kind, cursor,
            },
            signal,
            throwOnError: false,
          });
          if (error) throw error;
          const rows = data?.events ?? [];
          if (!target || !data?.next_cursor || rows.some(row => String(row.id) === target.id)) return rows;
          cursor = data.next_cursor;
        }
        return [];
      },
      select: (wire: EventView[]): readonly EventLogEntry[] => wire.map(fromEventView),
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
    };
  });
}
