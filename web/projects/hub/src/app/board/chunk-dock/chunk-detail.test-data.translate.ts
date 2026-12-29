import { chunkDetail, decisionView } from 'fleet/testing';

export const ROUTED_DETAIL = chunkDetail({
  graph_name: null,
  current_node_name: null,
  chunk_id: 'ch_routed',
  graph_id: 'gr_1',
  status: 'running',
  status_if_paused: 'paused',
  pausable: true,
  completable: true,
  current_node_id: 'nd_build',
  latest_epoch: 1,
  work_refs: [],
  history: [],
  artifacts: [],
  route: { runner_id: 'rn_01', runner_name: null, workspace_id: 'ws_01', environment_ids: [] },
});

export const GATE_DETAIL = chunkDetail({
  graph_name: null,
  current_node_name: null,
  chunk_id: 'ch_gate',
  graph_id: 'gr_1',
  status: 'waiting_on_human',
  status_if_paused: 'waiting_on_human',
  pausable: true,
  completable: true,
  current_node_id: 'nd_gate',
  latest_epoch: 1,
  work_refs: [],
  history: [],
  artifacts: [],
  decision: decisionView({
    decision_id: 'de_42',
    chunk_id: 'ch_gate',
    node_id: 'nd_gate',
    node_name: 'approve-gate',
    epoch: 1,
    submitted_at: '2026-07-13T00:00:01Z',
    choices: [
      { name: 'approve', description: 'Ship it.', requires_checks: false, would_override_red_checks: false },
      { name: 'reject', description: 'Send it back.', requires_checks: false, would_override_red_checks: false },
    ],
    check_results: [],
    transitioned: false,
  }),
});
