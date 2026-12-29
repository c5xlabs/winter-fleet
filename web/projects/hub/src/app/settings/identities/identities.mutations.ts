import { inject } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query-experimental';
import {
  createIdentityApiIdentitiesPost, deleteIdentityApiIdentitiesIdentityIdDelete, editIdentityApiIdentitiesIdentityIdPatch,
} from 'fleet/hub-api';
import { changeIdentityKey } from '../../core/mutation-keys';
import { hubIdentitiesKey, hubRolesKey } from '../../core/query-keys';
import type { IdentityChange } from './identities.domain';
import { identityBody, identityPatch, identityRefusal } from './identities.translate';

export function injectIdentityMutation() {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: changeIdentityKey,
    mutationFn: async (change: IdentityChange): Promise<void> => {
      if ('remove' in change) {
        const { error } = await deleteIdentityApiIdentitiesIdentityIdDelete({
          path: { identity_id: change.remove }, throwOnError: false,
        });
        if (error) throw identityRefusal(error);
        return;
      }
      const { error } = change.id === null
        ? await createIdentityApiIdentitiesPost({ body: identityBody(change), throwOnError: false })
        : await editIdentityApiIdentitiesIdentityIdPatch({
          path: { identity_id: change.id }, body: identityPatch(change), throwOnError: false,
        });
      if (error) throw error;
    },
    onSettled: async () => {
      await Promise.all([hubIdentitiesKey, hubRolesKey].map(queryKey => client.invalidateQueries({ queryKey })));
    },
  }));
}
