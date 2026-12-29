import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import { type DecisionView, listDecisionsApiDecisionsGet, LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/shell';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { hubDecisionsKey, lensedKey } from '../../core/query-keys';
import { injectProjectFilter } from '../../core/project-filter';
import { fromBoardDecision } from './gates.translate';

/**
 * Hub `GET /api/decisions` read — every open (unresolved) gate across the fleet,
 * through TanStack Query and the generated hub client (bzh:generated-client). Every
 * reader shares this one cache entry by key.
 *
 * Under a project lens the read carries `?project=`, so the hub narrows the list to the lensed project's gates
 * whatever the board's chunk list holds. The key carries both the lens and viewer reach.
 *
 * Freshness: `EVENT_INVALIDATION_REGISTRY` (`web/projects/hub/src/app/core/live/hub-live-updates.ts`).
 */
function decisionsQueryOptions(project: string | null, scope: string | null) {
  return {
      queryKey: [...lensedKey(hubDecisionsKey, project), scope],
      enabled: scope !== null,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<DecisionView[]> => {
        const { data, error } = await listDecisionsApiDecisionsGet({
          query: { project: project ?? undefined },
          signal,
          throwOnError: false,
        });
        if (error) throw error;
        return data?.decisions ?? [];
      },
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
  };
}

export function injectBoardDecisionsQuery() {
  const scope = inject(VIEWER_SCOPE);
  const projectFilter = injectProjectFilter();
  return injectQuery(() => ({
    ...decisionsQueryOptions(projectFilter(), scope()),
    select: (decisions: DecisionView[]) => decisions.map(fromBoardDecision),
  }));
}
