import { expect, test, type Wire } from '../../../harness/fixtures';
import { accepting, conversations, define, ended, made, proposal, raise, restsAt, said, SERVING, until } from './sentinel-world';

test.use({ isolation: 'fresh-tenant', ...SERVING });
test.setTimeout(120_000);

const SWEEP = `import json, os, subprocess
def publish(name, content):
    subprocess.run(['blizzard', 'runner', 'artifact', 'create', '--name', name], input=json.dumps(content), check=True, text=True)
item = json.loads(subprocess.run(['blizzard', 'runner', 'work-items', os.environ['BLIZZARD_CHUNK_ID']], check=True, capture_output=True, text=True).stdout)['items'][0]
scope = next(line for line in item['body'].splitlines() if line.startswith('Scope:')).split()[1]
publish('delta', {'scope': scope, 'revisions': {}, 'measurement': '1 flagged', 'findings': [
    {'op': 'add', 'class': 'tidy', 'locus': 'app.py:1', 'summary': 'a weed', 'ref': 'F1'}]})
publish('docket', [{'ref': f'P{n}', 'class': 'tidy', 'title': title, 'body': f'{title}, in full.', 'findings': ['F1']}
                   for n, title in enumerate(('Tidy this', 'Tidy that'), 1)])
`;
const GARDEN = { name: 'two-proposals', entry: 'sweep', nodes: {
  sweep: { executor: 'runner', prompt: SWEEP, produces: ['delta', 'docket'], retries: { max: 0, exhausted: 'escalate' },
    judgement: { prompt: "verdict('found', 'swept')\n", choices: { found: { description: 'Found.', to: 'deliver' } } } },
  deliver: { executor: 'hub', action: 'garden-deliver', with: { delta: 'delta', proposals: 'docket' }, judgement: { choices: {
    recorded: { description: 'Recorded.', to: 'done' }, invalid: { description: 'Invalid.', to: 'sweep' },
    'invalid-proposals': { description: 'Invalid docket.', to: 'sweep' }, failure: { description: 'Failed.', to: 'sweep' },
  } } },
} };

test('a sentinel accepts one proposal a routine raised and leaves the other', async ({ api, people, runnerHost }) => {
  const person = await people.create({ role: 'admin' });
  // One run's proposals are raised at one instant, so the script goes by which is handed over first, not by title.
  const name = await define(person, 'gardener', [
    { winter: ['garden-proposal', 'accept', '{{wake.subject.id}}', '--reason', 'Worth doing.', '--json'], when: { '{{wake.waiting_behind_it}}': '1' } },
    { say: 'Done with {{wake.subject.id}}.' },
  ]);

  await made(api.post('/api/graphs', { data: { definition_yaml: JSON.stringify(GARDEN) } }));
  const routine = await made(api.post('/api/routines', { data: { slug: 'sweep', name: 'sweep', graph_name: GARDEN.name, default_scope_slug: 'all' } }));
  const { chunk_id: run } = await made(api.post(`/api/routines/${routine.routine_id}/run`, { data: { scope_slug: 'all', mode: 'full' } }));
  await made(api.post(`/api/chunks/${run}/promote`));
  await expect.poll(async () => {
    await runnerHost.step();
    return (await made<Wire.ChunkDetail>(api.get(`/api/chunks/${run}`))).status;
  }, { timeout: 60_000 }).toBe('done');

  const [first, second] = await until(runnerHost, api, name, ended(2));
  expect(first).toMatchObject({ end_cause: 'rotated', wakes: [{ outcome: 'finished' }] });
  expect(second).toMatchObject({ end_cause: 'queue-empty', wakes: [{ outcome: 'finished' }] });
  // One conversation at a time: the second opened once the first had ended.
  expect(Date.parse(second!.opened_at)).toBeGreaterThanOrEqual(Date.parse(first!.ended_at!));
  const [accepted, left] = [first!, second!].map((each) => each.wakes![0]!.subject!.id) as [string, string];
  await expect.poll(() => said(api, first!)).toContain(`Done with ${accepted}.`);
  await expect.poll(() => said(api, second!)).toContain(`Done with ${left}.`);

  const { proposals } = await made<Wire.GardenProposalsPageView>(api.get('/api/garden-proposals'));
  const closures = Object.fromEntries((proposals ?? []).map((each) => [each.proposal_id, [each.origin, each.closure?.closure ?? null]]));
  expect(closures).toEqual({ [accepted]: ['routine-run', 'accepted'], [left]: ['routine-run', null] });

  const chunk = /ch_[0-9A-Z]{26}/.exec(await said(api, first!))![0];
  const minted = await made<Wire.ChunkDetail>(api.get(`/api/chunks/${chunk}`));
  expect(minted.accountable?.user_id).toBe(person.userId);
  const { entries: acts } = await made<Wire.ActPageView>(api.get(`/api/chunks/${chunk}/acts`));
  expect(acts!.length).toBeGreaterThan(0);
  for (const act of acts!) {
    expect(act).toMatchObject({ via: 'sentinel', via_name: name, person: { user_id: person.userId }, wake_id: first!.wakes![0]!.wake_id });
  }
  await restsAt(runnerHost, api, name, 2);
});

test('a sentinel is refused what its role lacks and what lies in another project', async ({ api, people, runnerHost }) => {
  const person = await people.create({ role: 'admin' });
  const projects = [];
  for (const slug of ['within', 'beyond']) projects.push((await made(api.post('/api/projects', { data: { slug, name: slug } }))).project_id!);
  const [within, beyond] = projects as [string, string];
  const outside = await raise(api, 'Outside', beyond);
  const control = await raise(api, 'To be held', within);
  const { chunk_id: chunk } = await made(api.post(`/api/garden-proposals/${control}/accept`, { data: {} }));

  const name = await define(person, 'confined', [
    { winter: ['chunk', 'promote', chunk!], as: 'promoted' },
    { winter: ['garden-proposal', 'accept', outside, '--json'], as: 'reached' },
    ...accepting('Inside'),
  ], { project: within });
  const inside = await raise(api, 'Inside', within);

  const [only] = await until(runnerHost, api, name, ended(1));
  expect(only).toMatchObject({ end_cause: 'queue-empty', project: { project_id: within }, wakes: [{ outcome: 'finished' }] });
  await expect.poll(() => said(api, only!)).toMatch(/needs chunk:control[\s\S]*unknown garden proposal/);

  // What it holds there worked in the same session, so neither refusal was a credential that reached nothing.
  expect((await proposal(api, inside)).closure?.closure).toBe('accepted');
  expect((await proposal(api, outside)).closure).toBeNull();
  expect((await made<Wire.ChunkDetail>(api.get(`/api/chunks/${chunk}`))).status).toBe('not_ready');
  expect(await conversations(api, name)).toHaveLength(1);
});
