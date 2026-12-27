import { expect, stepChunkUntil, test } from '../../../harness/fixtures';

test.use({ isolation: 'fresh-hub', hubConfig: { auth: { mode: 'none' } } });

test('the first sign-in adopts a chunk run without any tenant members', async ({ api, freshHub, issue, runnerHost, testHub }) => {
  test.slow();
  const graph = {
    name: 'default', entry: 'build',
    nodes: { build: { executor: 'runner', prompt: "print('worked')\n", judgement: { prompt: "verdict('pass', 'done')\n", choices: { pass: { description: 'done', to: 'done' } } } } },
  };
  expect((await api.post('/api/graphs', { data: { definition_yaml: JSON.stringify(graph) } })).status).toBe(201);
  const { chunk } = await issue('work before sign-in');
  const id = chunk.chunk_id;
  expect((await api.post(`/api/chunks/${id}/promote`)).status).toBe(202);
  expect(await stepChunkUntil(runnerHost, api, id, (status) => status === 'done')).toBe('done');
  expect((await api.get('/api/members')).body).toEqual([]);
  expect((await api.get(`/api/chunks/${id}`)).body).toMatchObject({ accountable: { user_id: 'operator' } });
  await runnerHost.stop();
  await freshHub.stop();

  await freshHub.start({ auth: { mode: 'oauth' } });
  const admin = await testHub.superuser();
  expect(admin).toBeDefined();
  const person = { user_id: admin!.userId };
  expect((await api.get(`/api/chunks/${id}`)).body).toMatchObject({
    status: 'done',
    accountable: person,
    accountable_history: [
      { person, cause: 'carried-over' },
      { person: { user_id: 'operator' }, cause: 'promoted' },
      { person: { user_id: 'operator' }, cause: 'ingested' },
    ],
  });
});
