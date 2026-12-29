import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import { fleetSpendApiSpendGet, type FleetSpendView, LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/shell';
import { hubFleetSpendKey, lensedKey } from '../../core/query-keys';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { injectProjectFilter } from '../../core/project-filter';
import { fromFleetSpendView } from './fleet-spend.translate';

/**
 * Hub `GET /api/spend?since=&until=` read — the fleet-wide usage/cost total over a
 * caller-chosen window, through TanStack Query
 * and the generated hub client. `since`/`until` are functions so the caller can
 * recompute them (e.g. local start-of-day rolling over) without re-wiring the query;
 * both ride in the query key so a new window is its own cache entry — `until` included,
 * or two windows sharing a `since` but differing in `until` would collide on one entry.
 * `until` is omitted from the request when the accessor returns `undefined` — an
 * open-ended tail. Under a project lens the read sends `?project=` and keys on it, so the total is the lensed project's
 * own spend. `enabled` holds the read back while it is false — the app root reads it before the tenant it is
 * scoped to may be settled.
 */
export function injectHubFleetSpendDomainQuery(
  since: () => string,
  until: () => string | undefined = () => undefined,
  enabled: () => boolean = () => true,
) {
  const options = fleetSpendQueryOptions(since, until, enabled);
  return injectQuery(() => ({ ...options(), select: fromFleetSpendView }));
}

function fleetSpendQueryOptions(since: () => string, until: () => string | undefined, enabled: () => boolean) {
  const viewerScope = inject(VIEWER_SCOPE);
  const projectFilter = injectProjectFilter();
  return () => {
    const project = projectFilter();
    const scope = viewerScope();
    return {
      queryKey: [...lensedKey([...hubFleetSpendKey, since(), until()], project), scope],
      enabled: scope !== null && enabled(),
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<FleetSpendView> => {
        const { data, error } = await fleetSpendApiSpendGet({
          signal,
          query: { since: since(), until: until(), project: project ?? undefined },
          throwOnError: false,
        });
        if (error) throw error;
        return data as FleetSpendView;
      },
      // Covered by chunk-changed (EVENT_INVALIDATION_REGISTRY, core/live/hub-live-updates.ts) — usage
      // rides the same fact a chunk-changed frame reports. See LIVE_COVERED_POLL_BACKSTOP_MS.
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
    };
  };
}
