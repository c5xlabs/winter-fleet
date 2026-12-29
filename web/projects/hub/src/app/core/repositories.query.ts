import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import { listRepositoriesApiRepositoriesGet, type RepositorySummary } from 'fleet/hub-api';
import { VIEWER_SCOPE } from './auth/me.query';
import { hubConfigListKey } from './query-keys';

/** `GET /api/repositories` — the tenant's live repositories, which the Delivery page joins a flow onto to name the
 * forge-side repository a chunk's change is on. Shares the Setup list's key, so one read serves both. Freshness:
 * `hubConfigKey` (`web/projects/hub/src/app/core/query-keys.ts`). */
export function injectRepositoryListOptions(includeRetired: () => boolean = () => false) {
  const viewerScope = inject(VIEWER_SCOPE);
  return () => repositoryListOptions(includeRetired(), viewerScope());
}

function repositoryListOptions(retired: boolean, scope: string | null) {
  return {
    queryKey: [...hubConfigListKey('repositories', retired), scope],
    enabled: scope !== null,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<RepositorySummary[]> => {
      const { data, error } = await listRepositoriesApiRepositoriesGet({
        signal,
        query: { include_retired: retired },
        throwOnError: false,
      });
      if (error) throw error;
      return data?.repositories ?? [];
    },
  };
}

export function injectLaneRepositoriesQuery() {
  return injectQuery(injectRepositoryListOptions());
}
