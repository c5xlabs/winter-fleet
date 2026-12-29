import { inject } from '@angular/core';
import { type InfiniteData, injectInfiniteQuery } from '@tanstack/angular-query-experimental';
import { hubApi } from 'fleet/hub-api';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { hubChunkKey } from '../../core/query-keys';
import { toChunkAct } from './chunk-acts.translate';

/** Shares the detail invalidation prefix; the viewer determines which names are visible. */
export function injectChunkActsQuery(chunkId: () => string | null, enabled: () => boolean) {
  const viewer = inject(VIEWER_SCOPE);
  return injectInfiniteQuery(() => {
    const id = chunkId();
    const scope = viewer();
    return {
      queryKey: [...hubChunkKey(id), 'acts', scope],
      enabled: enabled() && id !== null && scope !== null,
      initialPageParam: undefined as string | undefined,
      queryFn: async ({ pageParam, signal }: { pageParam: string | undefined; signal: AbortSignal }) => {
        const { data, error } = await hubApi.listChunkActsApiChunksChunkIdActsGet({
          path: { chunk_id: id! }, query: { cursor: pageParam }, signal, throwOnError: false,
        });
        if (!data) throw error;
        return data;
      },
      getNextPageParam: (page: hubApi.ActPageView) => page.next_cursor ?? undefined,
      select: (data: InfiniteData<hubApi.ActPageView>) => data.pages.flatMap(page => page.entries.map(toChunkAct)),
    };
  });
}
