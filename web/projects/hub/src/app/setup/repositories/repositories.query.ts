import { inject } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query-experimental';

import {
  getRepositoryApiRepositoriesRepositoryGet,
  hubApi,
  type RepositorySummary,
} from 'fleet/hub-api';
import { VIEWER_SCOPE } from '../../core/auth/me.query';
import { hubChecksKey, hubConfigKey, hubConfigRecordKey } from '../../core/query-keys';
import { injectRepositoryListOptions } from '../../core/repositories.query';
import type { LandingPolicy, Repository } from './repository.domain';
import { fromLandingPolicyNeeds, fromRepositoryChecks, fromRepositorySummary } from './repository.translate';

type LandingPolicyNeedsView = hubApi.LandingPolicyNeedsView;

const NOUN = 'repositories';

/** Effective checks for the selected active repository, idle without a selection. */
export function injectRepositoryChecksQuery(repositoryId: () => string | null) {
  return injectQuery(() => {
    const repository = repositoryId();
    return {
      queryKey: [...hubChecksKey, 'repository', repository],
      enabled: repository !== null,
      select: fromRepositoryChecks,
      queryFn: async () => {
        const { data, error } = await hubApi.getRepositoryChecksApiRepositoriesRepositoryChecksGet({
          path: { repository: repository! },
          throwOnError: false,
        });
        if (error) throw error;
        return data!;
      },
    };
  });
}

/** `GET /api/repositories` — every repository, retired ones too while `includeRetired()` holds, as domain
 * {@link Repository} records. Freshness: `hubConfigKey` (`web/projects/hub/src/app/core/query-keys.ts`). */
export function injectRepositoryListQuery(includeRetired: () => boolean) {
  const options = injectRepositoryListOptions(includeRetired);
  return injectQuery(() => ({
    ...options(),
    select: (repositories: RepositorySummary[]): readonly Repository[] => repositories.map(fromRepositorySummary),
  }));
}

/** `GET /api/repositories/{repository}` — one repository by its id or slug, as a domain {@link Repository},
 * at rest while `key()` is `null`. */
export function injectRepositoryRecordQuery(key: () => string | null) {
  const viewerScope = inject(VIEWER_SCOPE);
  return injectQuery(() => {
    const scope = viewerScope();
    const recordName = key();
    return {
      queryKey: [...hubConfigRecordKey(NOUN, recordName), scope],
      enabled: recordName !== null && scope !== null,
      queryFn: async ({ signal }: { signal: AbortSignal }): Promise<RepositorySummary> => {
        const { data, error } = await getRepositoryApiRepositoriesRepositoryGet({
          signal,
          path: { repository: recordName! },
          throwOnError: false,
        });
        if (error) throw error;
        return data!;
      },
      select: fromRepositorySummary,
    };
  });
}

/** `GET /api/config/landing-policies` — every landing policy, in the hub's order, as the policies a form may
 * offer. Freshness: `hubConfigKey` (`web/projects/hub/src/app/core/query-keys.ts`). */
export function injectLandingPolicyChoicesQuery() {
  return injectQuery(() => ({
    queryKey: [...hubConfigKey, 'landing-policies'],
    queryFn: async (): Promise<LandingPolicyNeedsView[]> => {
      const { data, error } = await hubApi.listLandingPoliciesApiConfigLandingPoliciesGet({ throwOnError: false });
      if (error) throw error;
      return data ?? [];
    },
    select: (needs: LandingPolicyNeedsView[]): readonly LandingPolicy[] => fromLandingPolicyNeeds(needs),
  }));
}
