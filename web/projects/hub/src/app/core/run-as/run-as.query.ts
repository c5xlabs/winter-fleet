import { inject } from '@angular/core';
import { injectQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { getSettingsApiSettingsGet, hubApi } from 'fleet/hub-api';
import { hubGraphKey, hubTenantSettingsKey } from '../query-keys';
import { fetchGraph, graphListOptions } from '../graph-reads.query';
import { previewGraph, runAsOption } from './run-as.translate';

export function injectRunAsChoices(project: () => string) {
  return injectQuery(() => {
    const id = project();
    return {
      queryKey: ['hub', 'run-as-choices', id],
      enabled: !!id,
      queryFn: async () => {
        const { data, error } = await hubApi.runAsChoicesApiRunAsChoicesGet({ query: { project: id }, throwOnError: false });
        if (error) throw error;
        return data ?? [];
      },
      select: (choices: hubApi.RunAsView[]) => choices.map(runAsOption),
    };
  });
}

export function injectRunAsSteps(graph: () => string | readonly string[] | null, project: () => string) {
  const client = inject(QueryClient);
  const selected = () => project() ? graph() : null;
  const settings = injectQuery(() => ({
    queryKey: hubTenantSettingsKey,
    enabled: selected() === '',
    queryFn: async () => {
      const { data, error } = await getSettingsApiSettingsGet({ throwOnError: false });
      if (error) throw error;
      return data!;
    },
    select: (settings: hubApi.SettingsView) => settings.default_graph,
  }));
  const graphs = injectQuery(() => ({ ...graphListOptions, enabled: selected() !== null }));
  return injectQuery(() => {
    const selectedGraph = selected();
    const root = selectedGraph === '' ? settings.data() : selectedGraph;
    const roots = typeof root === 'string' ? [root] : root;
    const ids = graphs.data()?.filter(g => g.effective).map(g => [g.name, g.graph_id] as const);
    const pinned = graphs.data()?.find(g => g.graph_id === root)?.graph_id;
    return {
      queryKey: ['hub', 'run-as-steps', roots, pinned, ids],
      enabled: !!roots && !!ids,
      retry: false,
      queryFn: async () => {
        const byName = new Map(ids);
        const resolve = (name: string) => {
          const id = byName.get(name);
          if (!id) throw new Error(`Unknown graph: ${name}`);
          return id;
        };
        const steps: string[] = [];
        // A queued chunk keeps its mint even when another graph now owns its name.
        const reachable = new Set(pinned ? [pinned] : roots?.map(resolve));
        for (const id of reachable) {
          const wire = await client.ensureQueryData({ queryKey: hubGraphKey(id), queryFn: () => fetchGraph(id) });
          const preview = previewGraph(wire);
          steps.push(...preview.steps);
          for (const target of preview.targets) reachable.add(resolve(target));
        }
        return steps;
      },
    };
  });
}
