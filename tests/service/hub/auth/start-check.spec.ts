import { expect, test } from '../../../harness/fixtures';

// The setting is hub-wide, so the test owns its hub.
test.use({ isolation: 'fresh-hub' });

const GRAPH = JSON.stringify({
  name: 'default',
  entry: 'build',
  nodes: {
    build: {
      executor: 'runner',
      prompt: '# build',
      judgement: { prompt: '# judge', choices: { pass: { description: 'green', to: 'deliver' } } },
      retries: { max: 1, exhausted: 'escalate' },
    },
    deliver: {
      executor: 'hub',
      action: 'pass',
      judgement: { choices: { success: { description: 'Delivered.', to: 'done' }, failure: { description: 'Failed.', to: 'build' } } },
    },
  },
});

// Well inside the minute after which the hub would look at an unchanged delivery line again unprompted.
const WITHOUT_THE_FLOOR = { timeout: 20_000 };

test('work held for a person who left starts on a running hub once the setting returns to log', async ({ api, people, issue, mockRunner }) => {
  expect((await api.post('/api/graphs', { data: { definition_yaml: GRAPH } })).status).toBe(201);
  const leaver = await people.create({ role: 'admin' });
  const promoted = async (title: string, by: typeof api) => {
    const id = (await issue(title)).chunk.chunk_id;
    expect((await by.post(`/api/chunks/${id}/promote`)).status).toBe(202);
    return id;
  };
  const status = async (id: string) => (await api.get(`/api/chunks/${id}`)).body.status;
  const choose = (value: string) => api.post('/api/admin/settings/apply', { data: { access: { start_check: value } } });
  const runner = await mockRunner('start-check');
  expect((await runner.drive('register')).body.status).toBe(201);
  const claims = async (id: string) => (await runner.drive('claim', { chunk_id: id })).body.claimed;

  const running = await promoted('running when its person leaves', leaver.api);
  const ready = await promoted('ready when its person leaves', leaver.api);
  const kept = await promoted('answers to a member', api);
  expect(await claims(running)).toBe(true);
  expect(await claims(kept)).toBe(true);

  expect((await choose('enforce')).status).toBe(200);
  expect((await api.delete(`/api/members/${leaver.userId}`)).status).toBe(204);
  const waiting = (await api.get('/api/chunks?awaiting_person=true')).body.chunks.map((chunk: { chunk_id: string }) => chunk.chunk_id);
  expect(waiting.sort()).toEqual([ready, running].sort());

  expect(await claims(ready)).toBe(false);
  await runner.drive('complete', { chunk_id: running, choice: 'pass' });
  await runner.drive('complete', { chunk_id: kept, choice: 'pass' });
  // The later chunk's delivery is the barrier: the hub has judged the line, and passed the earlier one over.
  await expect.poll(() => status(kept), WITHOUT_THE_FLOOR).toBe('done');
  expect(await status(running)).toBe('delivering');

  const refused = await choose('warn');
  expect(refused.status).toBe(422);
  expect(JSON.stringify(refused.body)).toContain('access.start_check must be one of');

  expect((await choose('log')).status).toBe(200);
  await expect.poll(() => status(running), WITHOUT_THE_FLOOR).toBe('done');
  expect(await claims(ready)).toBe(true);
});
