import { expect, type Frame, type Person, test } from '../../../harness/fixtures';
import { type Answer, breaches, declared, idsOf, unmatched, unseen, walk } from './project-wall-walk';
import { entwine, furnish, furnishTenant, grow, ingest, made, work } from './project-wall-world';

// Someone granted one project learns nothing of another: whatever they ask of any route the hub declares, and whatever
// reaches them unasked, holds nothing of the other project and does not change as work goes on there. What they may
// infer is that another project exists: a slug taken, an issue or a wait held by "a chunk in another project".
test.use({ isolation: 'fresh-hub', clockMode: 'controlled', hubConfig: { flags: { 'project-access': true, sentinels: true } } });

const ELSEWHERE = 'a chunk in another project';

test('test_a_person_of_one_project_learns_nothing_of_another_on_any_declared_route', async ({
  api, clock, events, fleet, forge, people, project, runnerHosts, tenant,
}) => {
  // Two runners each work through a round, and one through a second, between walks of every route.
  test.setTimeout(480_000);
  const tools = { api, clock, fleet, forge, people, runnerHosts, tenant };
  const shared = await furnishTenant(tools);
  const own = await furnish(tools, shared, 'winter', project);
  const hidden = 'avalanche';
  const { project_id } = await made(api.post('/api/projects', { data: { slug: hidden, name: hidden } }));
  const other = await furnish(tools, shared, hidden, { id: project_id!, slug: hidden });
  await work(tools, own, 1);
  await work(tools, other, 1);
  await entwine(tools, own, other);

  const operations = await declared(api);
  expect(unmatched(operations)).toEqual({ unasked: [], undeclared: [] });
  expect(unmatched([...operations, { route: 'GET /api/added', filters: false }]).unasked).toEqual(['GET /api/added']);

  const collect = async (routes = operations): Promise<Answer[]> => {
    const spare = (await people.signIn(own.person.email)).api!;
    return walk({ session: own.person.api, spare }, routes, own.records, other.records);
  };
  const adminReads = () => walk({ session: api, spare: api }, operations, own.records, other.records, true);
  // An edit of a chunk of the person's own, which their stream is sure to carry: all that came before it has arrived.
  const edits = (frames: readonly Frame[]) => frames.flatMap(({ event, data }, index) =>
    (event === 'chunk-changed' && data.chunk_id === own.records.ready && data.cause === 'edited' ? [index] : []));
  const edit = (effort: string) => made(api.patch(`/api/chunks/${own.records.ready}`, { data: { default_effort: effort } }));
  const live = async (as?: Person, seen = 1) => {
    const stream = await events.open({ as, reconnect: false });
    await expect.poll(() => edits(stream.frames).length).toBe(seen);
    return stream;
  };

  await edit('low');
  const theirs = await live(own.person);
  const everyones = await live();
  const rest = await collect();
  const adminRest = await adminReads();

  const before = Object.values(other.records);
  await work(tools, other, 2);
  const added = await grow(tools, other);
  const worked = await collect();
  const adminWorked = await adminReads();
  await edit('high');
  for (const stream of [theirs, everyones]) await expect.poll(() => edits(stream.frames).length).toBe(2);
  const replayed = await live(own.person, 2);

  const admin = (await made(api.get('/api/me'))).user_id!;
  const marks = [...new Set([
    hidden, other.person.username, ...idsOf([...before, ...added, ...Object.values(other.records)], [...adminRest, ...adminWorked], [...Object.values(own.records), admin]),
    // The tenant's own records, which a grant in one project does not show either: every runner is named for the first.
    // The id of the runner on the person's own chunks is no mark: a worker is told it, so their transcripts hold it.
    'runner-local', own.records.host_id!, shared.forge!, shared.credential!, shared.secret!,
    shared.wide!, shared.wide_name!, shared.wide_keeper!, shared.wide_keeper_name!,
  ])];

  expect([...rest, ...worked].filter(({ asExpected }) => !asExpected)).toEqual([]);
  expect(breaches(rest, worked, marks)).toEqual([]);
  expect(unseen(rest, adminRest, adminWorked, marks)).toEqual([]);

  // What the person may infer: that another project holds the issue, the wait or the slug.
  const refusal = (request: string) => worked.find((answer) => answer.request.startsWith(request) && answer.status === 409)?.text;
  expect(refusal('POST /api/chunks[')).toContain(`"existing_chunk_id":"${ELSEWHERE}"`);
  expect(refusal('DELETE /api/chunks/{chunk_id}[{"chunk_id":"needed"}')).toContain(`a standing prerequisite for ${ELSEWHERE} and`);
  expect(refusal('PATCH /api/projects/{project}[')).toContain('project slug <taken> is already taken');

  // Live, the person hears nothing between the two edits, while the tenant's admin hears the other project's work. A
  // stream opened afterwards replays to them the last of what the first one carried, as far back as the hub keeps.
  const between = (frames: readonly Frame[]) => frames.slice(edits(frames)[0]! + 1, edits(frames)[1]);
  expect(between(theirs.frames)).toEqual([]);
  expect(between(everyones.frames).filter(({ data }) => data.project_id === other.project.id)).not.toEqual([]);
  const told = ({ event, data }: Frame) => ({ event, data });
  expect(replayed.frames.map(told)).toEqual(theirs.frames.slice(-replayed.frames.length).map(told));
  expect(marks.filter((mark) => JSON.stringify(theirs.frames).includes(mark))).toEqual([]);

  // The walk sees a leak: one more chunk moves a count, and a description carries the other project's name.
  const seeded = async (route: string, seed: () => Promise<unknown>): Promise<string[]> => {
    const routes = operations.filter((operation) => operation.route === route);
    const clean = await collect(routes);
    expect(breaches(clean, clean, marks)).toEqual([]);
    await seed();
    return breaches(clean, await collect(routes), marks);
  };
  const count = await seeded('GET /api/chunk-counts', () => ingest(tools, own, 'land'));
  expect(count).toContainEqual(expect.stringMatching(/^GET \/api\/chunk-counts\[\] \(none\):\n/));
  const name = await seeded('GET /api/projects', () => made(api.patch(`/api/projects/${own.project.id}`, { data: { description: `beside ${hidden}` } })));
  expect(name).toContain(`GET /api/projects[] (none): ${hidden}`);
});
