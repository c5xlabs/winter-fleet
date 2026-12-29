import { injectQuery } from '@tanstack/angular-query-experimental';

import {
  getCadenceApiCadencesCadenceIdGet,
  type CadenceErrandView,
  type CadenceView,
  listCadenceErrandsApiCadencesCadenceIdErrandsGet,
  listCadencesApiCadencesGet,
  listProjectCadencesApiProjectsProjectCadencesGet,
} from 'fleet/hub-api';
import { LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/shell';
import { hubCadenceErrandsKey, hubCadencesKey, lensedKey } from '../../core/query-keys';
import type { Cadence, CadenceErrand } from './cadence.domain';
import { cadencePeople, fromCadenceErrandView, fromCadenceView } from './cadence.translate';
import { type GardenProjectSelection, injectSelectedProject } from './project-selection';

/**
 * The cadence list — every cadence, newest first, retired ones included and marked, each carrying its attention, its
 * errands counted by state, and its next moments. Under a project lens it is that project's cadences; on All it is the
 * tenant's; `selection` names the project read, as `injectHubScopesQuery`'s does. The cache keeps the wire response; its readers take {@link Cadence}. Read by the cadences tab, its detail, and any garden surface naming the cadences that keep a routine.
 */
export function injectHubCadencesQuery(selection: () => GardenProjectSelection = () => 'lens') {
  const project = injectSelectedProject(selection);
  return injectQuery(() => {
    const lens = project();
    return {
      queryKey: lensedKey(hubCadencesKey, lens),
      // Membership changes can flip awaiting_person without a GARDEN_CHANGED frame.
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
      queryFn: async (): Promise<CadenceView[]> => {
        const { data, error } =
          lens === null
            ? await listCadencesApiCadencesGet({ query: { include_retired: true }, throwOnError: false })
            : await listProjectCadencesApiProjectsProjectCadencesGet({
                path: { project: lens },
                query: { include_retired: true },
                throwOnError: false,
              });
        if (error) throw error;
        return data ?? [];
      },
      select: (wire: CadenceView[]): readonly Cadence[] => wire.map(fromCadenceView),
    };
  });
}

/**
 * One cadence's errands — each chore over each scope, with its state, the attention stopping it, its last run, and
 * when it is next due, as {@link CadenceErrand}s. Disabled while `cadenceId()` is `null`.
 */
export function injectHubCadenceErrandsQuery(cadenceId: () => string | null) {
  return injectQuery(() => {
    const id = cadenceId();
    return {
      queryKey: hubCadenceErrandsKey(id),
      enabled: id !== null,
      queryFn: async (): Promise<CadenceErrandView[]> => {
        const { data, error } = await listCadenceErrandsApiCadencesCadenceIdErrandsGet({
          path: { cadence_id: id! },
          throwOnError: false,
        });
        if (error) throw error;
        return data ?? [];
      },
      select: (wire: CadenceErrandView[]): readonly CadenceErrand[] => wire.map(fromCadenceErrandView),
    };
  });
}

/** Only the selected cadence's detail names people. Share the list's invalidation prefix. */
export function injectCadencePeopleQuery(cadenceId: () => string | null, viewerScope: () => string | null) {
  return injectQuery(() => {
    const id = cadenceId();
    const scope = viewerScope();
    return {
      queryKey: [...hubCadencesKey, 'people', id, scope],
      enabled: id !== null && scope !== null,
      refetchInterval: LIVE_COVERED_POLL_BACKSTOP_MS,
      queryFn: async ({ signal }) => {
        const { data, error } = await getCadenceApiCadencesCadenceIdGet({
          signal, path: { cadence_id: id! }, throwOnError: false,
        });
        if (error) throw error;
        return data!;
      },
      select: cadencePeople,
    };
  });
}
