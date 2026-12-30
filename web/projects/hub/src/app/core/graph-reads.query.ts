import { getGraphApiGraphsGraphIdGet, listGraphsApiGraphsGet, type GraphSummaryView, type GraphView } from 'fleet/hub-api';
import { hubGraphsKey } from './query-keys';

export const graphListOptions = {
  queryKey: hubGraphsKey,
  queryFn: async (): Promise<GraphSummaryView[]> => {
    const { data, error } = await listGraphsApiGraphsGet({ throwOnError: false });
    if (error) throw error;
    return data ?? [];
  },
};

export class GraphFetchError extends Error {
  constructor(readonly status: number) {
    super(`graph fetch failed with status ${status}`);
  }
}

export async function fetchGraph(id: string): Promise<GraphView> {
  const { data, error, response } = await getGraphApiGraphsGraphIdGet({
    path: { graph_id: id },
    throwOnError: false,
  });
  if (error) throw new GraphFetchError(response?.status ?? 0);
  return data!;
}
