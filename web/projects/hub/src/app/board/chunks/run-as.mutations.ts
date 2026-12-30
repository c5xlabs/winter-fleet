import type { RunAsSelection } from '../../core/run-as.domain';
import { inject } from '@angular/core';
import { injectMutation, QueryClient } from '@tanstack/angular-query-experimental';
import { patchChunkApiChunksChunkIdPatch } from 'fleet/hub-api';
import { chunkRunAsMutationKey } from '../../core/mutation-keys';
import { hubChunkKey } from '../../core/query-keys';

export interface ChunkRunAsVars { readonly chunkId: string; readonly runAs: RunAsSelection }

export function injectChunkRunAsMutation() {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: chunkRunAsMutationKey,
    mutationFn: async ({ chunkId, runAs }: ChunkRunAsVars): Promise<void> => {
      const { error } = await patchChunkApiChunksChunkIdPatch({ path: { chunk_id: chunkId }, body: { run_as: runAs }, throwOnError: false });
      if (error) throw error;
    },
    onSettled: (_data, _error, vars) => client.invalidateQueries({ queryKey: hubChunkKey(vars.chunkId) }),
  }));
}
