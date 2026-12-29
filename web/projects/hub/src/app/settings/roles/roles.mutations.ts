import { inject } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query-experimental';
import { hubApi } from 'fleet/hub-api';
import { changeRoleKey } from '../../core/mutation-keys';
import { hubIdentitiesKey, hubMeKey, hubMembersKey, memberInvitationsKey, hubRolesKey } from '../../core/query-keys';
import type { RoleChange } from './roles.domain';
import { editBody } from './roles.translate';

async function writeRole(change: RoleChange) {
  if (change.kind === 'create') {
    return hubApi.createRoleApiRolesPost({ body: { name: change.name, verbs: [] }, throwOnError: false });
  }
  const path = { role_id: change.role.id };
  switch (change.kind) {
    case 'remove':
      return hubApi.deleteRoleApiRolesRoleIdDelete({ path, throwOnError: false });
    case 'move':
      return hubApi.moveRoleApiRolesRoleIdMovesPost({ path, body: { to_role_id: change.target }, throwOnError: false });
    default:
      return hubApi.editRoleApiRolesRoleIdPatch({
        path, headers: { 'If-Match': String(change.role.revision) }, body: editBody(change), throwOnError: false,
      });
  }
}

export function injectRoleChangeMutation() {
  const client = inject(QueryClient);
  return injectMutation(() => ({
    mutationKey: changeRoleKey,
    mutationFn: async (change: RoleChange) => {
      const { error } = await writeRole(change);
      if (error) throw error;
    },
    onSettled: async () => {
      await Promise.all([hubRolesKey, hubMeKey, hubMembersKey, memberInvitationsKey, hubIdentitiesKey]
        .map(queryKey => client.invalidateQueries({ queryKey })));
    },
  }));
}
