import { expect, runnerTest as test, stepUntil, stepUntilHeld, type MockChunkSpec } from '../../harness/fixtures';

for (const shell of [false, true]) {
  test(`a running step finishes when its person leaves and ${shell ? 'holds for a shell step' : 'releases the environment'}`, async ({ mockHub, runnerHost, workerCheckpoint }) => {
    const runner = runnerHost.runners['runner-local']!;
    const build = {
      executor: 'runner', session: 'resume', judged_by: 'worker', prompt: workerCheckpoint.snippet('build'),
      judgement_prompt: "verdict('pass', 'the build is green')\n",
      choices: [{ name: 'pass', description: 'built', to: 'review' }],
    };
    const review: MockChunkSpec['nodes'][string] = shell
      ? { executor: 'runner', mode: 'shell', checks: [], choices: [{ name: 'pass', to: 'done' }, { name: 'fail', to: 'escalate' }] }
      : { ...build, prompt: 'pass\n', choices: [{ name: 'pass', to: 'done' }] };
    const seeded = await mockHub.seed.chunk({ entry: 'build', nodes: { build, review }, work_refs: [{ source: 'mock', ref: 'toy-api/issues/1' }] });
    expect(seeded.status).toBe(201);
    const id = seeded.body.chunk_id;
    const leases = async () => (await runner.leases()).body.items.filter((item) => item.chunk_id === id);
    const held = async () => (await runnerHost.api.environments()).body.workspaces.flatMap((workspace) => workspace.items)
      .filter((item) => item.chunk_id === id && item.held);
    await stepUntilHeld(runnerHost, id, workerCheckpoint, 'build');
    const original = await held();
    expect(original).toHaveLength(1);
    await mockHub.levers.arm('person_left', { chunk_id: id });
    workerCheckpoint.release('build');
    await stepUntil(runnerHost, leases, (rows) => rows[0]?.closed_at != null);
    for (let i = 0; i < 3; i++) expect((await runnerHost.step()).outcome).toBe('completed');
    expect(await leases()).toHaveLength(1);
    expect(await held()).toEqual(shell ? original : []);
    if (shell) {
      await mockHub.levers.clear('person_left', id);
      await stepUntil(runnerHost, leases, (rows) => rows.some((row) => row.node_name === 'review' && row.closed_at != null));
      expect(await held()).toEqual([]);
    }
  });
}
