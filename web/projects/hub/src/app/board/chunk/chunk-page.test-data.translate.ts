import { chunkDetail, assetArtifactView, commitArtifactView, transitionView, workRefView } from 'fleet/testing';

export const CHUNK_ID = 'ch_01KXKVVF1J3D6H6VYZ3XYN3YJ9';

export const DETAIL = chunkDetail({
  chunk_id: CHUNK_ID,
  graph_id: 'gr_1',
  graph_name: 'default',
  current_node_id: 'nd_review',
  current_node_name: 'review',
  latest_epoch: 2,
  status: 'running',
  work_refs: [workRefView({ source: 'blizzard', ref: '26', label: 'blizzard#26', web_url: null })],
  history: [
    transitionView({
      choice_name: 'pass',
      epoch: 1,
      from_node_id: 'nd_build',
      from_node_name: 'build',
      graph_id: 'gr_1',
      graph_name: 'default',
      recorded_at: '2026-07-16T11:00:00.000Z',
      to_node_id: 'nd_review',
      to_node_name: 'review',
    }),
  ],
  artifacts: [
    assetArtifactView({
      key: 'review.findings.2',
      name: 'findings',
      node_id: 'nd_review',
      node_name: 'review',
      epoch: 2,
      content: 'THE FINDINGS BODY',
      recorded_at: '2026-07-16T11:30:00.000Z',
    }),
    commitArtifactView({
      key: 'build.branch.1',
      name: 'branch',
      node_id: 'nd_build',
      node_name: 'build',
      epoch: 1,
      repo: 'paul-gross/blizzard',
      branch_name: 'feature/x',
      branch_url: 'https://example.test/branch',
      commit_hash: 'abc1234',
      recorded_at: '2026-07-16T11:10:00.000Z',
    }),
  ],
});
