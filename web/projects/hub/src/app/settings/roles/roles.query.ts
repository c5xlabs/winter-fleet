import { injectQuery } from '@tanstack/angular-query-experimental';
import { hubApi } from 'fleet/hub-api';
import { hubRolesKey } from '../../core/query-keys';
import { fromRole, fromVerb } from './roles.translate';

export function injectRolesQuery() {
  return injectQuery(() => ({
    queryKey: hubRolesKey,
    queryFn: async () => {
      const [roles, verbs] = await Promise.all([
        hubApi.listRolesApiRolesGet({ throwOnError: false }),
        hubApi.verbsApiRolesVerbsGet({ throwOnError: false }),
      ]);
      if (roles.error || verbs.error) throw roles.error ?? verbs.error;
      return { roles: roles.data.map(fromRole), verbs: verbs.data.map(fromVerb) };
    },
  }));
}
