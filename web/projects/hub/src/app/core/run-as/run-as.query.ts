import { inject } from '@angular/core';
import { injectQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { hubApi } from 'fleet/hub-api';
import { hubGraphKey } from '../query-keys';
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
  const graphs = injectQuery(() => ({ ...graphListOptions, enabled: selected() !== null }));
  return injectQuery(() => {
    const root = selected();
    const defaultProject = root === '' ? project() : null;
    const roots = typeof root === 'string' ? [root] : root;
    const ids = graphs.data()?.filter(g => g.effective).map(g => [g.name, g.graph_id] as const);
    const pinned = graphs.data()?.find(g => g.graph_id === root)?.graph_id;
    return {
      queryKey: ['hub', 'run-as-steps', defaultProject, roots, pinned, ids],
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
        const reachable = new Set<string>();
        let defaultName: string | undefined;
        // Edges may legally name a graph with no enabled mint. Only a missing root
        // makes the preview unavailable; keep the steps in all reachable mints.
        const follow = (targets: readonly string[]) => {
          for (const target of targets) {
            const id = byName.get(target);
            if (id && target !== defaultName) reachable.add(id);
          }
        };
        if (defaultProject) {
          const { data, error } = await hubApi.runAsDefaultGraphApiProjectsProjectRunAsDefaultGraphGet({
            path: { project: defaultProject }, throwOnError: false,
          });
          if (error) throw error;
          if (!data) throw new Error('The default graph is unavailable.');
          defaultName = data.name;
          steps.push(...data.steps.map(step => `${data.name} / ${step}`));
          follow(data.targets);
        } else if (pinned) {
          reachable.add(pinned);
        } else {
          for (const name of roots ?? []) reachable.add(resolve(name));
        }
        for (const id of reachable) {
          const wire = await client.ensureQueryData({ queryKey: hubGraphKey(id), queryFn: () => fetchGraph(id) });
          const preview = previewGraph(wire);
          steps.push(...preview.steps);
          follow(preview.targets);
        }
        return steps;
      },
    };
  });
}
