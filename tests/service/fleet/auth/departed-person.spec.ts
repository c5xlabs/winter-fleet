import { expect, type HubApi, type Person, test, type Wire } from '../../../harness/fixtures';

// A person's work at each point of its life when they are removed or lose a verb, on a real hub that enforces the start
// check and a real runner. Every proof that something did not start stands beside a member's same kind of work that did,
// in the same passes.
test.use({ isolation: 'fresh-hub', clockMode: 'controlled', hubConfig: { access: { start_check: 'enforce' } } });

const DAY = 24 * 60 * 60;
const CADENCE = 'nightly';
const POINTS = ['ready', 'building', 'gated', 'landing'] as const;
type Point = (typeof POINTS)[number];
type World = Pick<Parameters<Parameters<typeof test>[2]>[0], 'api' | 'clock' | 'forge' | 'issue' | 'project' | 'repository' | 'runnerHosts' | 'workerCheckpoint'>;

const commit = (repo: string, name: string) => `import os, pathlib, subprocess
repo = pathlib.Path(os.environ['BLIZZARD_ENV_WORKDIRS'].split(',')[0]) / '${repo}'
def git(*args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.email=mock@blizzard.local', '-c', 'user.name=Mock Harness', *args], check=True, capture_output=True, text=True).stdout
git('switch', '-C', 'feature/${name}')
(repo / '${name}.md').write_text('built\\n')
git('add', '-A')
git('commit', '-m', 'feat: ${name}')
git('push', 'origin', 'feature/${name}')
subprocess.run(['blizzard', 'runner', 'artifact', 'commit', '--repo', '${repo}', '--branch', 'feature/${name}', '--commit', git('rev-parse', 'HEAD').strip()], check=True)
`;

/** `build`, a person's gate when `gate`, `review`, then the hub's landing. */
function graph(build: string, review: string, gate: boolean): string {
  const step = (script: string, to: string) => ({
    executor: 'runner', prompt: script, retries: { max: 1, exhausted: 'escalate' },
    judgement: { prompt: "verdict('pass', 'green')\n", choices: { pass: { description: 'Green.', to } } },
  });
  const choice = (to: string) => ({ description: `To ${to}.`, to });
  return JSON.stringify({ name: 'default', entry: 'build', nodes: {
    build: step(build, gate ? 'gate' : 'review'),
    ...(gate ? { gate: { executor: 'runner', judgement: { by: 'human', choices: { approve: choice('review'), reject: choice('build') } } } } : {}),
    review: step(review, 'deliver'),
    deliver: { executor: 'hub', action: 'land', poll_interval: 1, poll_timeout: 7 * DAY, judgement: { choices: {
      landed: choice('done'), conflict: choice('build'), failure: choice('build'), 'inherited-failure': choice('build'),
    } } },
  } });
}

/** `person`'s chunk at each point of its life, and their cadence, due but not yet swept; with what drives and reads them. */
async function workOf(person: Person, { api, clock, forge, issue, project, repository, runnerHosts, workerCheckpoint }: World) {
  const repo = await repository();
  const host = await runnerHosts.create({
    runnerRepositories: { [repo.name]: repo.origin! },
    runnerConfig: { workspace: [{ id: 'workspace-local', max_environments: 16n }], runner: [{ name: 'runner-local', agents: 16n }] },
  });
  const detail = async (id: string) => (await api.get<Wire.ChunkDetail>(`/api/chunks/${id}`)).body;
  /** Steps the host and the hub until `reached` holds of the chunk. */
  const until = async (id: string, what: string, reached: (chunk: Wire.ChunkDetail) => boolean) => {
    await expect.poll(async () => {
      expect((await host.step()).outcome).toBe('completed');
      await clock.advance(2);
      await api.flowStep();
      const chunk = await detail(id);
      expect(['needs_human', 'stopped'], JSON.stringify(chunk.escalation)).not.toContain(chunk.status);
      return reached(chunk);
    }, { timeout: 90_000, intervals: [100], message: what }).toBe(true);
  };
  const done = (id: string, name: string) => until(id, `${name} is done`, (chunk) => chunk.status === 'done');
  /** Promotes a chunk as `by`, whom it then answers to. Its workers report each step they run at a checkpoint. */
  const promoted = async (by: HubApi, name: string, { gate = false, hold = false } = {}) => {
    if (!hold) workerCheckpoint.release(`${name}-build`);
    workerCheckpoint.release(`${name}-review`);
    const build = workerCheckpoint.snippet(`${name}-build`) + commit(repo.name, name);
    const definition_yaml = graph(build, workerCheckpoint.snippet(`${name}-review`), gate);
    expect((await api.post('/api/graphs', { data: { definition_yaml } })).status).toBe(201);
    const id = (await issue(name, { repository: repo })).chunk.chunk_id;
    expect((await by.post(`/api/chunks/${id}/promote`)).status).toBe(202);
    return id;
  };
  const cadence = async (by: HubApi, slug: string) => {
    const routine = await api.post(`/api/projects/${project.slug}/routines`, { data: { slug, graph_name: 'default', default_scope_slug: slug } });
    expect(routine.status, JSON.stringify(routine.body)).toBe(201);
    const created = await by.post<Wire.CadenceView>(`/api/projects/${project.slug}/cadences`, {
      data: { slug, spacing: '1h', chores: [{ routine: slug, key: 'plain', promote: false }] },
    });
    expect(created.status, JSON.stringify(created.body)).toBe(201);
    return created.body.cadence_id;
  };
  const since = clock.now().toISOString();
  /** Sweeps the cadences and names every routine with a run so far. */
  const minted = async () => {
    await api.sweep('cadence');
    const before = new Date(clock.now().getTime() + 1000).toISOString();
    const runs = await api.get<Wire.RunRowView[]>(`/api/runs?since=${since}&until=${before}`);
    expect(runs.status, JSON.stringify(runs.body)).toBe(200);
    return runs.body.map((run) => run.routine_name);
  };
  const checksPending = async (armed: boolean) => {
    const name = `${repo.owner}/${repo.name}`;
    const answer = armed ? await forge.call('POST', '/_levers/checks_pending', { repo: name })
      : await forge.call('DELETE', `/_levers/checks_pending?repo=${encodeURIComponent(name)}`);
    expect(answer.status).toBe(200);
  };
  /** How often each of the chunk's steps has run: its build and review as workers arrived, its landing in turns taken. */
  const ran = async (id: string, name: string) => {
    const { items } = (await api.get<Wire.ChunkFlowSubmissionsView>(`/api/chunks/${id}/flow-submissions`)).body;
    let turns = 0;
    for (const { submission_id } of items) {
      turns += (await api.get<Wire.SubmissionTurnsPage>(`/api/chunks/${id}/flow-submissions/${submission_id}/turns`)).body.items.length;
    }
    return { build: workerCheckpoint.arrivals(`${name}-build`), review: workerCheckpoint.arrivals(`${name}-review`), landed: turns > 0 };
  };
  /** A staying member's own chunk, from the queue to landed behind everything above, and their cadence's mint. */
  const othersGoOn = async (name: string) => {
    const id = await promoted(api, name);
    await cadence(api, name);
    await done(id, name);
    expect(await minted()).toContain(name);
  };

  const gated = await promoted(person.api, 'gated', { gate: true });
  await until(gated, 'gated waits for a person', (chunk) => chunk.status === 'waiting_on_human');
  // A member's chunk waits on its checks at the head of the line, so the person's stands in it with no turn taken.
  await checksPending(true);
  const ahead = await promoted(api, 'ahead');
  await until(ahead, 'ahead waits on its checks', (chunk) => chunk.pending !== null);
  const landing = await promoted(person.api, 'landing');
  await until(landing, 'landing is in the line', (chunk) => chunk.flow_places.length > 0);
  const building = await promoted(person.api, 'building', { hold: true });
  await until(building, 'building has a worker', () => workerCheckpoint.arrivals('building-build') > 0);
  const nightly = await cadence(person.api, CADENCE);
  // Promoted last, with no pass of the host after it.
  const ready = await promoted(person.api, 'ready');
  const ids: Record<Point, string> = { ready, building, gated, landing };
  expect(await Promise.all(POINTS.map(async (point) => [point, (await detail(ids[point])).status, await ran(ids[point], point)]))).toEqual([
    ['ready', 'ready', { build: 0, review: 0, landed: false }],
    ['building', 'running', { build: 1, review: 0, landed: false }],
    ['gated', 'waiting_on_human', { build: 1, review: 0, landed: false }],
    ['landing', 'delivering', { build: 1, review: 1, landed: false }],
  ]);

  /** What each was waiting for happens: the build ends, the gate is approved, and the checks of the line turn green. */
  const unblock = async () => {
    workerCheckpoint.release('building-build');
    const { decision } = await detail(gated);
    expect((await api.post(`/api/decisions/${decision!.decision_id}/resolutions`, { data: { choice: 'approve' } })).ok).toBe(true);
    await checksPending(false);
    await done(ahead, 'ahead');
  };
  /** Each record marked as waiting, and the person it waits for. The list marks a chunk; only its detail names them. */
  const awaiting = async () => {
    const { chunks } = (await api.get<{ chunks: Wire.ChunkSummary[] }>('/api/chunks?awaiting_person=true')).body;
    const marks: Record<string, string | undefined> = {};
    for (const { chunk_id } of chunks) marks[chunk_id] = (await detail(chunk_id)).awaiting_person?.person?.user_id;
    return { chunks: marks, cadence: (await api.get<Wire.CadenceView>(`/api/cadences/${nightly}`)).body.awaiting_person?.person?.user_id };
  };
  return { ids, host, repo, detail, until, done, ran, minted, othersGoOn, unblock, awaiting };
}

/** Every chunk landed, each step run once, and the cadence minted. */
async function expectAllWentOn({ ids, host, repo, detail, done, ran, minted }: Awaited<ReturnType<typeof workOf>>) {
  for (const point of POINTS) {
    await done(ids[point], point);
    expect((await detail(ids[point])).landed, point).toBe(true);
    expect(await ran(ids[point], point), point).toEqual({ build: 1, review: 1, landed: true });
  }
  expect(await host.originTree(repo.name, 'main')).toEqual(expect.arrayContaining(POINTS.map((point) => `${point}.md`)));
  expect(await minted()).toContain(CADENCE);
}

test('work of a person who left stops at its next start and goes on once handed over the next day', async ({
  api, clock, forge, issue, people, project, repository, runnerHosts, workerCheckpoint,
}) => {
  test.setTimeout(300_000);
  const leaver = await people.create({ role: 'admin' });
  const successor = await people.create({ role: 'admin' });
  const work = await workOf(leaver, { api, clock, forge, issue, project, repository, runnerHosts, workerCheckpoint });
  const { ids, detail, until, ran, minted, othersGoOn, unblock, awaiting } = work;
  expect(await awaiting()).toEqual({ chunks: {}, cadence: undefined });

  expect((await api.delete(`/api/members/${leaver.userId}`)).status).toBe(204);
  await unblock();
  for (const point of ['building', 'gated'] as const) {
    await until(ids[point], `${point} is recorded at its review`, (chunk) => chunk.current_node_name === 'review');
  }

  const nothingStarted = async () => {
    expect(await Promise.all(POINTS.map(async (point) => [point, await ran(ids[point], point)]))).toEqual([
      ['ready', { build: 0, review: 0, landed: false }],
      ['building', { build: 1, review: 0, landed: false }],
      ['gated', { build: 1, review: 0, landed: false }],
      ['landing', { build: 1, review: 1, landed: false }],
    ]);
    expect((await detail(ids.landing)).flow_places.map((place) => place.state)).toEqual(['passed-over']);
    expect(await minted()).not.toContain(CADENCE);
    expect(await awaiting()).toEqual({ chunks: Object.fromEntries(Object.values(ids).map((id) => [id, leaver.userId])), cadence: leaver.userId });
  };
  await othersGoOn('same-day');
  await nothingStarted();
  await clock.advance(DAY);
  await othersGoOn('next-day');
  await nothingStarted();

  const handed = await api.post('/api/handovers', { data: { from_user_id: leaver.userId, to_user_id: successor.userId } });
  expect([handed.status, handed.body]).toEqual([200, { chunks: POINTS.length, cadences: 1, sentinels: 0 }]);
  expect(await awaiting()).toEqual({ chunks: {}, cadence: undefined });
  await expectAllWentOn(work);
  for (const point of POINTS) expect((await detail(ids[point])).accountable?.user_id, point).toBe(successor.userId);
});

test('work of a person who lost their verbs and stays goes on', async ({
  api, clock, forge, issue, people, project, repository, runnerHosts, workerCheckpoint,
}) => {
  test.setTimeout(300_000);
  const person = await people.create({ role: 'admin' });
  const work = await workOf(person, { api, clock, forge, issue, project, repository, runnerHosts, workerCheckpoint });

  expect((await api.put(`/api/members/${person.userId}`, { data: { role: 'guest' } })).ok).toBe(true);
  const refused = await person.api.post(`/api/chunks/${work.ids.ready}/pause`);
  expect([refused.status, refused.body.verb]).toEqual([403, 'chunk:control']);
  // Read while all of it is open: a chunk that is done is never marked.
  expect(await work.awaiting()).toEqual({ chunks: {}, cadence: undefined });

  await work.unblock();
  await expectAllWentOn(work);
  for (const point of POINTS) expect((await work.detail(work.ids[point])).accountable?.user_id, point).toBe(person.userId);
});
