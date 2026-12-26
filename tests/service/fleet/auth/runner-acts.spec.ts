import { type Bounce, expect, type Federation, type RunnerHost, test } from '../../../harness/fixtures';
import type { Person } from '../../../harness/people';

// A person signed in to a runner's own pages acts there, and the hub's record names them.
test.use({ isolation: 'fresh-hub', runnerStarted: false });

// One attempt that never judges itself, so the chunk stops for a person.
const GRAPH = JSON.stringify({
  name: 'default-delivery',
  entry: 'build',
  nodes: {
    build: {
      executor: 'runner',
      prompt: 'pass\n',
      judgement: { prompt: 'pass\n', choices: { pass: { description: 'Built.', to: 'done' } } },
      retries: { max: 0, exhausted: 'escalate' },
    },
  },
});

async function signedIn(federation: Federation, host: RunnerHost, person: Person): Promise<Bounce> {
  const bounce = await federation.begin(host.url);
  const { delivered } = await bounce.authorize(person);
  expect((await bounce.complete(delivered!)).session).toBe(true);
  return bounce;
}

test('test_a_pause_a_resume_and_a_requeue_from_a_runners_page_name_the_signed_in_person', async ({ api, federation, issue, people, repository, runnerHosts }) => {
  test.setTimeout(120_000);
  const contributor = await people.create({ role: 'contributor' });
  const guest = await people.create({ role: 'guest' });
  const repo = await repository();
  // The first boot publishes the host's URL; the restart declares it as the origin sign-in returns to.
  const host = await runnerHosts.create({ runnerRepositories: { [repo.name]: repo.origin! } });
  await host.restart();
  await host.stop();
  await host.reconfigure({ public_url: host.url });
  await host.restart();
  expect((await api.post('/api/graphs', { data: { definition_yaml: GRAPH } })).status).toBe(201);
  const { chunk } = await issue('runner acts', { repository: repo });
  const id = chunk.chunk_id;
  await api.post(`/api/chunks/${id}/promote`);
  // Stepped over the host's socket and read at the hub: the host's own TCP reads want a session here.
  await expect.poll(async () => {
    await host.step();
    return (await api.get(`/api/chunks/${id}`)).body.status;
  }, { timeout: 60_000 }).toBe('needs_human');
  const page = `/runners/${host.runners['runner-local']!.runnerId}/api/chunks/${id}`;
  type Acts = { entries: { kind: string; person: { user_id: string; name: string } | null; via: string }[] };
  const acts = async (): Promise<Acts['entries']> => ((await api.get(`/api/chunks/${id}/acts`)).body as unknown as Acts).entries;

  const theirs = await signedIn(federation, host, guest);
  const refused = await theirs.post(`${page}/pause`);
  expect(refused.status).toBe(403);
  expect(refused.body).toMatchObject({ type: 'urn:blizzard:problem:permission-required', verb: 'chunk:control' });

  const mine = await signedIn(federation, host, contributor);
  expect((await mine.post(`${page}/pause`)).status).toBe(202);
  expect((await mine.post(`${page}/resume`)).status).toBe(202);
  expect((await mine.post(`${page}/requeues`, { note: 'try the other schema' })).status).toBe(202);
  await host.step();

  await expect.poll(async () => (await acts()).slice(0, 3).map(({ kind }) => kind)).toEqual(['chunk.requeue', 'chunk.resume', 'chunk.pause']);
  const person = { user_id: contributor.userId, name: contributor.username };
  for (const act of (await acts()).slice(0, 3)) expect(act).toMatchObject({ person, via: 'runner' });
});
