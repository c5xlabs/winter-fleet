import { injectQuery } from '@tanstack/angular-query-experimental';
import { listIdentitiesApiIdentitiesGet } from 'fleet/hub-api';
import { hubIdentitiesKey } from '../../core/query-keys';
import { fromIdentity } from './identities.translate';

export function injectIdentitiesQuery() {
  return injectQuery(() => ({
    queryKey: hubIdentitiesKey,
    queryFn: async () => {
      const { error, data } = await listIdentitiesApiIdentitiesGet({ throwOnError: false });
      if (error) throw error;
      return (data ?? []).map(fromIdentity);
    },
  }));
}
