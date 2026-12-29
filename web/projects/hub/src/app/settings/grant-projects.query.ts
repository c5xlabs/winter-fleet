import { injectQuery } from '@tanstack/angular-query-experimental';
import { hubApi } from 'fleet/hub-api';
import { grantProjectsKey } from '../core/query-keys';

/** Grant choices follow management reach, independently of the fleet lens. */
export function injectGrantProjectsQuery(enabled: () => boolean = () => true) {
  return injectQuery(() => ({
    queryKey: grantProjectsKey,
    enabled: enabled(),
    queryFn: async () => {
      const { error, data } = await hubApi.grantProjectsApiRolesProjectsGet({ throwOnError: false });
      if (error) throw error;
      return data.map(({ project_id, slug, name }) => ({ project_id, slug, name }));
    },
  }));
}
