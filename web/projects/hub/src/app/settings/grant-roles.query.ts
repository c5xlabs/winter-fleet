import { injectQuery } from '@tanstack/angular-query-experimental';
import { listRolesApiRolesGet } from 'fleet/hub-api';
import { grantRolesKey } from '../core/query-keys';

/** Members and automation identities choose from the same role catalogue. */
export function injectGrantRolesQuery(enabled: () => boolean = () => true) {
  return injectQuery(() => ({
    queryKey: grantRolesKey,
    enabled: enabled(),
    queryFn: async () => {
      const { error, data } = await listRolesApiRolesGet({ throwOnError: false });
      if (error) throw error;
      return data.map(role => ({ value: role.role_id, label: role.name }));
    },
  }));
}
