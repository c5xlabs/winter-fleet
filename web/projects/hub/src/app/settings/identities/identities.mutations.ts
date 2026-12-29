import { inject } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query-experimental';
import {
  createIdentityApiIdentitiesPost, deleteIdentityApiIdentitiesIdentityIdDelete, editIdentityApiIdentitiesIdentityIdPatch,
} from 'fleet/hub-api';
import { changeIdentityKey } from '../../core/mutation-keys';
import { hubIdentitiesKey, hubRolesKey } from '../../core/query-keys';
import type { IdentityDraft } from './identities.domain';
import { identityBody, identityRefusal } from './identities.translate';

export function injectIdentityMutation() {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: changeIdentityKey,
    mutationFn: async (change: IdentityDraft | { remove: string }): Promise<void> => {
      if ('remove' in change) {
        const { error } = await deleteIdentityApiIdentitiesIdentityIdDelete({
          path: { identity_id: change.remove }, throwOnError: false,
        });
        if (error) throw identityRefusal(error);
        return;
      }
      const body = identityBody(change);
      const { error } = change.id === null
        ? await createIdentityApiIdentitiesPost({ body, throwOnError: false })
        : await editIdentityApiIdentitiesIdentityIdPatch({ path: { identity_id: change.id }, body, throwOnError: false });
      if (error) throw error;
    },
    onSettled: async () => {
      await Promise.all([hubIdentitiesKey, hubRolesKey].map(queryKey => client.invalidateQueries({ queryKey })));
    },
  }));
}
