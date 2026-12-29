import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import { getWorkSourceApiWorkSourcesSourceGet, listWorkSourcesApiWorkSourcesGet, type WorkSourceSummary } from 'fleet/hub-api';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { hubConfigListKey, hubConfigRecordKey } from '../../core/query-keys';
import type { WorkSource } from './work-source.domain';
import { fromWorkSourceSummary } from './work-source.translate';

const NOUN = 'work-sources';

/** `GET /api/work-sources` — every work source, retired ones too while
 * `includeRetired()` holds. Freshness: `hubConfigKey` (`web/projects/hub/src/app/core/query-keys.ts`). */
export function injectWorkSourcesQuery(includeRetired: () => boolean) {
  const viewerScope = inject(VIEWER_SCOPE);
  return injectQuery(() => {
    const scope = viewerScope();
    const retired = includeRetired();
    return {
      queryKey: [...hubConfigListKey(NOUN, retired), scope],
      enabled: scope !== null,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<WorkSourceSummary[]> => {
        const { data, error } = await listWorkSourcesApiWorkSourcesGet({
          signal,
          query: { include_retired: retired },
          throwOnError: false,
        });
        if (error) throw error;
        return data?.sources ?? [];
      },
      select: (wire: WorkSourceSummary[]): readonly WorkSource[] => wire.map(fromWorkSourceSummary),
    };
  });
}

/** `GET /api/work-sources/{source}` — one work source by its id or slug, at rest while `key()` is `null`. */
export function injectWorkSourceQuery(key: () => string | null) {
  const viewerScope = inject(VIEWER_SCOPE);
  return injectQuery(() => {
    const scope = viewerScope();
    const source = key();
    return {
      queryKey: [...hubConfigRecordKey(NOUN, source), scope],
      enabled: source !== null && scope !== null,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<WorkSourceSummary> => {
        const { data, error } = await getWorkSourceApiWorkSourcesSourceGet({
          signal,
          path: { source: source! },
          throwOnError: false,
        });
        if (error) throw error;
        return data!;
      },
      select: (wire: WorkSourceSummary): WorkSource => fromWorkSourceSummary(wire),
    };
  });
}
