import { inject } from '@angular/core';
import { injectMutation, QueryClient } from '@tanstack/angular-query-experimental';
import { createKeyApiKeysPost, revokeKeyApiKeysKeyIdDelete } from 'fleet/hub-api';
import { changeAccessKey, revokeAccessKey } from '../../core/mutation-keys';
import { hubAccessKeys } from '../../core/query-keys';
import type { NewKey } from './keys.domain';
import { keyBody } from './keys.translate';

/** Deliver the value straight to the open view; the mutation cache only receives void. */
export function injectKeyMutation(reveal: (value: string) => void) {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: changeAccessKey,
    gcTime: 0,
    mutationFn: async (change: NewKey): Promise<void> => {
      const { data, error } = await createKeyApiKeysPost({ body: keyBody(change), throwOnError: false });
      if (error) throw error;
      reveal(data.value);
    },
    onSettled: () => client.invalidateQueries({ queryKey: hubAccessKeys }),
  }));
}

export function injectRevokeKeyMutation() {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: revokeAccessKey,
    mutationFn: async (id: string): Promise<void> => {
      const { error } = await revokeKeyApiKeysKeyIdDelete({ path: { key_id: id }, throwOnError: false });
      if (error) throw error;
    },
    onSettled: () => client.invalidateQueries({ queryKey: hubAccessKeys }),
  }));
}
