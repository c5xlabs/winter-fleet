import { chunkCountsView, chunkDetail, chunkSummary, transitionView } from 'fleet/testing';

export const CHUNK = (chunkId: string, status: Parameters<typeof chunkSummary>[0]['status']) =>
  chunkSummary({
    chunk_id: chunkId,
    graph_id: 'gr_1',
    status,
    terminal: status === 'done' || status === 'stopped',
    promotable: status === 'not_ready',
    current_node_id: 'nd_build',
    current_node_name: 'build',
    work_refs: [],
    runner_id: 'runner-local',
    environment_count: 1,
    graph_name: 'default',
    graph_progress: [],
  });

/** All-time counts — `done` far above the board list's card count, since the list is windowed. */
export const COUNTS = chunkCountsView({
  total: 46,
  not_ready: 2,
  ready: 2,
  running: 1,
  delivering: 0,
  waiting_on_human: 1,
  needs_human: 0,
  paused: 0,
  stopped: 0,
  done: 40,
  terminal: 40,
});

export const DETAIL = (chunkId: string) =>
  chunkDetail({
    ...CHUNK(chunkId, 'running'),
    graph_name: 'default',
    latest_epoch: 1,
    history: [
      transitionView({ to_node_id: 'nd_build', to_node_name: 'build', epoch: 1, recorded_at: '2026-07-16T11:00:00.000Z', graph_id: 'gr_1', graph_name: 'default' }),
    ],
    artifacts: [],
    open_prs: [],
    closed_prs: [],
    landed_repos: [],
  });
