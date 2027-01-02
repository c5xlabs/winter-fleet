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

const admin = { name: 'Morgan', user_id: 'admin' };
const contributor = { name: 'Sam', user_id: 'contributor' };
const at = '2026-07-13T12:00:00Z';

export const PEOPLE_DETAIL = chunkDetail({
  ...ROUTED_DETAIL, chunk_id: 'ch_people', accountable: admin,
  awaiting_person: { person: admin, since: at },
  accountable_history: [
    { person: admin, cause: 'promoted', at },
    { person: contributor, cause: 'ingested', at: '2026-07-12T12:00:00Z' },
  ],
});

export function pagedActsWithRetry() {
  let failOlder = true;
  return ({ search }: { search: string }, { chunk_id }: { chunk_id: string }) => {
    if (new URLSearchParams(search).has('cursor') && failOlder) {
      failOlder = false;
      throw new Error('Page unavailable');
    }
    return actsPage(chunk_id, search);
  };
}

function actsPage(chunkId: string, search: string) {
  if (chunkId !== 'ch_people') return { entries: [], next_cursor: null };
  const older = new URLSearchParams(search).get('cursor') === 'older';
  return {
    entries: [{
      act_id: older ? '1' : '2', at, kind: older ? 'chunk.pause' : 'chunk.resume',
      person: older ? contributor : admin, identity: null, via: 'session', via_name: null, key_id: null, wake_id: null, conversation_id: null, call_id: null, turn_seq: null,
      subject: { kind: 'chunk', id: chunkId, name: chunkId }, verb: null,
    }],
    next_cursor: older ? null : 'older',
  };
}
