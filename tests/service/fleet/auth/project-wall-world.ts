import { expect, type Person, RUNNER_VERSION, type RunnerHost, type test, type Wire } from '../../../harness/fixtures';

/** What a request names: one project's records, each by the name a path parameter or a `{placeholder}` gives it. */
export type Records = Record<string, string>;

export interface Side {
  label: string;
  project: Project;
  host: RunnerHost;
  /** Someone who administers this project and nothing else. */
  person: Person;
  records: Records;
}

export type World = Parameters<Parameters<typeof test>[2]>[0];
type Tools = Pick<World, 'api' | 'clock' | 'fleet' | 'forge' | 'people' | 'runnerHosts' | 'tenant'>;

const OWNER = 'blizzard';
const FORGE = 'wall-forge';
const SECRET = 'wall-token';
const WATCH = 'wall-watch';
const PIXEL = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';

/** A call the scenario needs to have worked, and its body. */
export async function made<T = Record<string, string>>(call: Promise<{ ok: boolean; status: number; body: unknown }>): Promise<T> {
  const answer = await call;
  expect(answer.ok, `${answer.status}: ${JSON.stringify(answer.body)}`).toBe(true);
  return answer.body as T;
}

// The title of an issue ends in what its worker does with it.
const TASK = `import json, os, pathlib, subprocess
def sh(*args, inp=None):
    return subprocess.run(list(args), input=inp, check=True, capture_output=True, text=True).stdout
chunk = os.environ['BLIZZARD_CHUNK_ID']
item = json.loads(sh('blizzard', 'runner', 'work-items', chunk))['items'][0]
label, task = item['title'].split()[0], item['title'].split()[-1]
`;
const BUILD = `${TASK}
tool_call('Read', {'file_path': f'{label}.py'})
tool_call('Skill', {'skill': f'{label}-skill'})
tool_call('Agent', {'subagent_type': f'{label}-agent', 'prompt': f'{label} errand'})
from blizzard_mock.harness.engine import current_context
errand = {'role': 'user', 'content': f'{label} errand'}
read = {'type': 'tool_use', 'id': f'toolu_{chunk}', 'name': 'Read', 'input': {'file_path': f'{label}-errand.py'}}
for uuid, parent, role, message in (('asked', None, 'user', errand), ('read', 'asked', 'assistant', {'role': 'assistant', 'content': [read]})):
    current_context().transcript.record_raw(role, message, extra={'isSidechain': True, 'uuid': uuid, 'parentUuid': parent})
if task == 'ask':
    ask(f'{label} question?', [f'{label}-yes', f'{label}-no'])
if task == 'land':
    repo = pathlib.Path(os.environ['BLIZZARD_ENV_WORKDIRS'].split(',')[0]) / f'{label}-code'
    branch = f'feature/{chunk}'
    git = ('git', '-C', str(repo), '-c', 'user.email=mock@blizzard.local', '-c', 'user.name=Mock Harness')
    sh(*git, 'switch', '-C', branch)
    (repo / f'{chunk}.md').write_text(label)
    sh(*git, 'add', '-A')
    sh(*git, 'commit', '-m', f'feat: {label}')
    sh(*git, 'push', 'origin', branch)
    sha = sh(*git, 'rev-parse', 'HEAD').strip()
    sh('blizzard', 'runner', 'artifact', 'commit', '--repo', repo.name, '--branch', branch, '--commit', sha)
`;
const JUDGE = `${TASK}
if task != 'fail':
    verdict({'land': 'land', 'gate': 'gate'}.get(task, 'pass'), f'{label} built')
`;
const SWEEP = `import json, os, subprocess
def sh(*args, inp=None):
    return subprocess.run(list(args), input=inp, check=True, capture_output=True, text=True).stdout
item = json.loads(sh('blizzard', 'runner', 'work-items', os.environ['BLIZZARD_CHUNK_ID']))['items'][0]
scope = next(line for line in item['body'].splitlines() if line.startswith('Scope:')).split()[1]
label = scope.split('-')[0]
found = [{'op': 'add', 'class': f'{label}-class', 'locus': f'{label}.py:{n}', 'summary': f'{label} weed {n}', 'ref': f'F{n}'} for n in (1, 2)]
delta = {'scope': scope, 'revisions': {}, 'measurement': f'{label}: 2 flagged', 'findings': found}
docket = [{'ref': 'P1', 'class': f'{label}-class', 'title': f'{label} proposal', 'body': f'{label} body', 'findings': ['F1']}]
sh('blizzard', 'runner', 'artifact', 'create', '--name', 'delta', inp=json.dumps(delta))
sh('blizzard', 'runner', 'artifact', 'create', '--name', 'docket', inp=json.dumps(docket))
`;

const once = { max: 0, exhausted: 'escalate' };
const GRAPHS = [
  { name: 'wall-work', entry: 'build', icon: { media_type: 'image/png', data: PIXEL }, nodes: {
    build: { executor: 'runner', prompt: BUILD, retries: once, judgement: { prompt: JUDGE, choices: {
      pass: { description: 'Built.', to: 'done' }, land: { description: 'Lands.', to: 'deliver' }, gate: { description: 'Asks a person.', to: 'approve' },
    } } },
    approve: { executor: 'runner', judgement: { by: 'human', choices: { approve: { description: 'Ship it.', to: 'done' }, reject: { description: 'No.', to: 'done' } } } },
    deliver: { executor: 'hub', action: 'land', poll_interval: 1, judgement: { choices: {
      landed: { description: 'Landed.', to: 'done' }, conflict: { description: 'Conflict.', to: 'build' },
      failure: { description: 'Failed.', to: 'build' }, 'inherited-failure': { description: 'Base failed.', to: 'build' },
    } } },
  } },
  { name: 'wall-sweep', entry: 'sweep', nodes: {
    sweep: { executor: 'runner', prompt: SWEEP, produces: ['delta', 'docket'], retries: once, judgement: { prompt: "verdict('found', 'swept')\n", choices: { found: { description: 'Found.', to: 'deliver' } } } },
    deliver: { executor: 'hub', action: 'garden-deliver', with: { delta: 'delta', proposals: 'docket' }, judgement: { choices: {
      recorded: { description: 'Recorded.', to: 'done' }, invalid: { description: 'Invalid.', to: 'sweep' },
      'invalid-proposals': { description: 'Invalid docket.', to: 'sweep' }, failure: { description: 'Failed.', to: 'sweep' },
    } } },
  } },
];

/**
 * A sentinel woken by each proposal raised where its identity reaches, that identity granted `role` in `project` or
 * across the tenant.
 */
async function post(api: Tools['api'], name: string, role: string, project?: Project): Promise<Records> {
  const area = project === undefined ? { kind: 'tenant' } : { kind: 'project', project_id: project.id };
  const keeper = `${name}-keeper`;
  const { identity_id } = await made(api.post('/api/identities', { data: { name: keeper, role_id: role, area } }));
  const { sentinel } = await made<Wire.SentinelDefineResponse>(api.put('/api/sentinels', { data: {
    name, lifetime_scope: project === undefined ? 'tenant' : 'project', acts_as: keeper, wake: ['garden.proposal.raised'],
    session: { model: ['advanced'] }, instructions: `Watch ${name}.`,
  } }));
  return { sentinel: sentinel!.sentinel_id, sentinel_name: name, keeper: identity_id!, keeper_name: keeper };
}

/** Wakes the sentinel by hand in the project, and gives the wake's id. */
async function rouse(api: Tools['api'], sentinel: string, project: Project): Promise<string> {
  return (await made(api.post(`/api/sentinels/${sentinel}/wakes`, { data: { project: project.id } }))).wake_id!;
}

/**
 * A runner called `name` takes the project's sentinel, is handed its longest waiting wake, ships what was said and gives
 * the sentinel up. The sentinel saves notes and sends a report on the way. Gives the ids of the conversation and the report.
 */
async function converse({ fleet }: Tools, name: string, project: Project): Promise<{ conversation_id: string; report_id: string }> {
  const runner = await fleet(name, { projects: [project.slug] });
  const harnesses = [{ harness_id: 'claude', default: true }];
  await made(runner.post('/api/fleet/runners', { data: {
    version: RUNNER_VERSION, workspace_id: name, capabilities: harnesses, sentinels: [{ serves: 'project', project: project.slug }],
  } }));
  const { conversation } = await made<Wire.SentinelTakeResponse>(runner.post('/api/fleet/sentinels/take', { data: { harnesses } }));
  const { conversation_id, lease: { version }, wake: { wake_id }, notes, hub_access } = conversation!;
  const held = `/api/fleet/sentinels/conversations/${conversation_id}`;
  await made(runner.post(`${held}/wakes/${wake_id}/started`, { data: { version } }));
  const headers = { Authorization: `Bearer ${hub_access!.token}` };
  await made(runner.put('/api/sentinels/~/notes', { headers, data: { text: `${name} notes` } }));
  const { report_id } = await made(runner.post('/api/sentinels/reports', { headers, data: { text: `${name} report` } }));
  const said = ['watched', 'done'].map((text, index) => ({
    index, kind: 'asst', text: `${name} ${text}`, wake_id, timestamp: null, tool: null, thinking_redacted: false, sidechain: null, truncated: false,
  }));
  await made(runner.post(`${held}/turns`, { data: { version, from_seq: 0, turns: said } }));
  await made(runner.post(`${held}/wakes/${wake_id}/closed`, { data: { version, outcome: 'finished', notes_revision: notes.revision } }));
  await made(runner.post(`${held}/end`, { data: { version, cause: 'rotated' } }));
  return { conversation_id, report_id: report_id! };
}

/**
 * The tenant's own records, which every project's requests name alike: its graphs, an urgency, a forge, a credential, a
 * role, and a sentinel whose identity reaches the whole tenant.
 */
export async function furnishTenant({ api, clock, forge, tenant }: Tools): Promise<Records> {
  await made(api.post('/api/secrets', { data: { name: SECRET, value: 'wall' } }));
  const forgeId = (await made(api.post('/api/forges', { data: { slug: FORGE, kind: 'github', api_base: forge.url } }))).forge_id!;
  const credential = await made(api.post('/api/credentials', { data: { slug: SECRET, forge: FORGE, binding: 'github.token', secret: SECRET } }));
  const urgency = await made(api.post('/api/urgencies', { data: { slug: 'soon', icon: { media_type: 'image/png', data: PIXEL } } }));
  const graphs = [];
  for (const graph of GRAPHS) graphs.push(await made<Wire.GraphView>(api.post('/api/graphs', { data: { definition_yaml: JSON.stringify(graph) } })));
  await made(api.patch('/api/settings', { data: { default_graph: 'wall-work' } }));
  const role = await made(api.post('/api/roles', { data: { name: 'reader', verbs: ['fleet:view'] } }));
  const watch = await post(api, WATCH, role.role_id!);
  const day = 24 * 60 * 60 * 1000;
  const [since, until] = [-day, day].map((offset) => new Date(clock.now().getTime() + offset).toISOString()) as [string, string];
  return {
    since, until, tenant: tenant.id, key_id: 'key_none', hub: 'hub', provider: 'stub', sweep: 'close_drain', document: 'config', secret: SECRET, forge: forgeId, credential: credential.credential_id!,
    urgency: urgency.urgency_id!, graph: graphs[0]!.graph_id, icon: graphs[0]!.mark!.icon_digest!, role: role.role_id!,
    wide: watch.sentinel!, wide_name: watch.sentinel_name!, wide_keeper: watch.keeper!, wide_keeper_name: watch.keeper_name!,
  };
}

interface Project { id: string; slug: string }

/** What a project holds by its own configuration, everything in it named for `label`; and the repository's origin. */
async function configure({ api, forge }: Tools, label: string, project: Project): Promise<{ origin: string; records: Records }> {
  const base = `/api/projects/${project.id}`;
  const slug = `${label}-code`;
  const { origin } = await forge.createRepository(OWNER, slug);
  const linked = { forge: FORGE, credential: SECRET };
  const source = await made(api.post('/api/work-sources', { data: { slug, name: slug, provider: 'github', locator: `${OWNER}/${slug}`, ...linked } }));
  const repository = await made(api.post('/api/repositories', { data: { slug, name: slug, owner: OWNER, repo: slug, base_branch: 'main', ...linked } }));
  await made(api.put(`${base}/source-links/${slug}`));
  await made(api.put(`${base}/repository-links/${slug}`));
  const check = `${label}-check`;
  for (const owner of [`/api/repositories/${slug}`, base, `${base}/repository-links/${slug}`]) {
    const { revision } = await made<{ revision: number }>(api.get(`${owner}/checks`));
    await made(api.post(`${owner}/checks`, { headers: { 'If-Match': String(revision) }, data: { slug: check, command: `make ${label}` } }));
  }
  const scope = `${label}-scope`;
  const routineSlug = `${label}-routine`;
  const routine = await made(api.post(`${base}/routines`, { data: { slug: routineSlug, name: routineSlug, graph_name: 'wall-sweep', default_scope_slug: scope } }));
  const chores = [{ key: `${label}-chore`, routine: routineSlug, scopes: 'all', mode: 'full' }];
  const cadence = await made(api.post(`${base}/cadences`, { data: { slug: `${label}-cadence`, spacing: '1h', chores } }));
  return { origin: origin!, records: {
    source: source.work_source_id!, repository: repository.repository_id!, check, scope, routine_id: routine.routine_id!, routine_slug: routineSlug,
    cadence_id: cadence.cadence_id!,
  } };
}

/** A runner that serves the project, on a host of its own. */
async function enrol({ api, runnerHosts }: Tools, project: Project, repositories: Record<string, string>): Promise<{ host: RunnerHost; records: Records }> {
  // A second host's runner is enrolled under the first one's name with a number after it.
  const { runners: all } = await made<{ runners: Wire.RunnerView[] }>(api.get('/api/runners'));
  const enrolled = all.filter((each) => each.runner_name?.startsWith('runner-local')).length;
  const name = enrolled === 0 ? 'runner-local' : `runner-local-${enrolled}`;
  const host = await runnerHosts.create({
    runnerRepositories: repositories,
    // A chunk that waits for a person keeps its environment, so there is one for each of two rounds.
    runnerConfig: { transcripts: { ship: true }, workspace: [{ id: 'workspace-local', max_environments: 16n }], runner: [{ name, agents: 16n, projects: [{ project: project.slug, workspace: 'workspace-local' }] }] },
  });
  const { runners } = await made<{ runners: { runner_id: string; host_id: string }[] }>(api.get('/api/runners'));
  const runner = runners.find((each) => each.runner_id === host.runners[name]!.id)!;
  return { host, records: { runner_id: runner.runner_id, host_id: runner.host_id } };
}

/** Someone who administers the project and nothing else. */
async function join({ api, people }: Tools, project: Project): Promise<Person> {
  const roles = await made<Wire.RoleView[]>(api.get('/api/roles'));
  const admin = roles.find((role) => role.name === 'admin')!.role_id;
  const person = await people.create({ role: 'admin' });
  await made(api.put(`/api/members/${person.userId}/grants/${project.id}`, { data: { role_id: admin } }));
  await made(api.delete(`/api/members/${person.userId}/grants/tenant`));
  return person;
}

/** One project with its own source, repository, checks, garden, people and runner, everything it holds named for `label`. */
export async function furnish(tools: Tools, tenant: Records, label: string, project: Project): Promise<Side> {
  const configured = await configure(tools, label, project);
  const { host, records } = await enrol(tools, project, { [`${label}-code`]: configured.origin });
  const person = await join(tools, project);
  const posted = await post(tools.api, `${label}-sentinel`, tenant.role!, project);
  const wake = await rouse(tools.api, posted.sentinel!, project);
  const watched = await converse(tools, `${label}-watcher`, project);
  return { label, project, host, person, records: {
    ...tenant, project: project.id, slug: project.slug, ...configured.records, ...records, ...posted, ...watched, wake, member: person.userId, also_member: person.userId,
  } };
}

/** One more of everything the project was furnished with, and a chunk of the tenant's own urgency. Gives the ids of what it adds. */
export async function grow(tools: Tools, { label, project, records }: Side): Promise<string[]> {
  const more = await configure(tools, `${label}-more`, project);
  const runner = await enrol(tools, project, { [`${label}-more-code`]: more.origin });
  const person = await join(tools, project);
  const posted = await post(tools.api, `${label}-more-sentinel`, records.role!, project);
  const wakes = [];
  for (const sentinel of [posted.sentinel!, records.sentinel!, records.wide!]) wakes.push(await rouse(tools.api, sentinel, project));
  const watched = await converse(tools, `${label}-more-watcher`, project);
  await made(tools.api.patch(`/api/chunks/${records.ready}`, { data: { urgency: 'soon' } }));
  return [...Object.values(more.records), ...Object.values(posted), ...wakes, ...Object.values(watched), ...Object.values(runner.records), person.userId];
}

export async function ingest({ api, forge }: Tools, side: Side, task: string): Promise<string> {
  const slug = `${side.label}-code`;
  const issue = await forge.createIssue(`${OWNER}/${slug}`, { title: `${side.label} ${task}`, body: side.label });
  return (await made(api.post('/api/chunks', { data: { tokens: [`${slug}:${issue.number}`], project: side.project.id } }))).chunk_id!;
}

/** Steps the project's host and the hub until the chunk has settled, and reads it. */
async function settled({ api, clock }: Tools, side: Side, id: string, status: string): Promise<Wire.ChunkDetail> {
  let detail: Wire.ChunkDetail | undefined;
  // The host's own reads want a session here, so the hub is what says how far the worker is.
  await expect.poll(async () => {
    await side.host.step();
    await clock.advance(1);
    await api.flowStep();
    detail = await made<Wire.ChunkDetail>(api.get(`/api/chunks/${id}`));
    return ['done', 'needs_human', 'stopped', 'waiting_on_human'].includes(detail.status);
  }, { timeout: 120_000, intervals: [100], message: `${side.label} chunk ${id} settles` }).toBe(true);
  expect(detail!.status, JSON.stringify(detail)).toBe(status);
  return detail!;
}

/**
 * A round of everything that happens in a project: its runner lands a chunk, asks a question, waits at a gate, stops
 * for a person and sweeps the garden; its people file, invite and configure; and a chunk is left ready. A second round
 * first settles the question and the gate the one before it left. The side's records name what the latest round left.
 */
export async function work(tools: Tools, side: Side, round: number): Promise<void> {
  const { api } = tools;
  const { label, project, records } = side;
  const base = `/api/projects/${project.id}`;
  if (records.question_id !== undefined) {
    await made(api.post(`/api/questions/${records.question_id}/answers`, { data: { answer: 'pass' } }));
    await settled(tools, side, records.asking!, 'done');
    await made(api.post(`/api/decisions/${records.decision_id}/resolutions`, { data: { choice: 'approve' } }));
    await settled(tools, side, records.gated!, 'done');
  }
  const run = async (id: string, status: string): Promise<Wire.ChunkDetail> => {
    await made(api.post(`/api/chunks/${id}/promote`));
    return settled(tools, side, id, status);
  };
  records.chunk_id = await ingest(tools, side, 'land');
  expect((await run(records.chunk_id, 'done')).landed).toBe(true);
  records.asking = await ingest(tools, side, 'ask');
  records.question_id = (await run(records.asking, 'waiting_on_human')).questions[0]!.question_id;
  records.gated = await ingest(tools, side, 'gate');
  records.decision_id = (await run(records.gated, 'waiting_on_human')).decision!.decision_id;
  await run(await ingest(tools, side, 'fail'), 'needs_human');
  records.run = (await made(api.post(`/api/routines/${records.routine_id}/run`, { data: {} }))).chunk_id!;
  await run(records.run, 'done');

  const { items } = await made<Wire.ChunkFlowSubmissionsView>(api.get(`/api/chunks/${records.chunk_id}/flow-submissions`));
  records.submission_id = items[0]!.submission_id;
  const { flows } = await made<{ flows: { flow_id: string; repository_id: string }[] }>(api.get('/api/flows'));
  records.flow_id = flows.find((flow) => flow.repository_id === records.repository)!.flow_id;
  const { findings } = await made<{ findings: { finding_id: string }[] }>(api.get(`${base}/findings`));
  [records.finding_id, records.superseded] = [findings[0]!.finding_id, findings[1]!.finding_id];
  const { proposals } = await made<{ proposals: { proposal_id: string }[] }>(api.get(`${base}/garden-proposals`));
  records.proposal_id = proposals[0]!.proposal_id;
  const { segments } = await made<{ segments: { segment_id: string; node_id: string }[] }>(api.get(`/api/chunks/${records.chunk_id}/transcripts`));
  [records.segment_id, records.node] = [segments[0]!.segment_id, segments[0]!.node_id];
  const { journey } = await made<{ journey: { segment: { lease_id: string | null } }[] }>(api.get('/api/env-timeline/step', { params: { chunk_id: records.chunk_id } }));
  records.lease = journey.find(({ segment }) => segment.lease_id !== null)!.segment.lease_id!;

  const name = `${label}-${round}`;
  const area = { kind: 'project', project_id: project.id };
  await made(api.patch(base, { data: { description: `${name} in hand` } }));
  await made(api.post(`${base}/scopes`, { data: { slug: name } }));
  const { identity_id } = await made(api.post('/api/identities', { data: { name, role_id: records.role, area } }));
  const invited = await made<{ invitation: { invitation_id: string } }>(
    api.post('/api/invitations', { data: { email: `${name}@blizzard.test`, role_id: records.role, project_id: project.id } }),
  );
  Object.assign(records, { identity_id, invitation_id: invited.invitation.invitation_id });
  const filed = await file(tools, side);
  Object.assign(records, { ref: filed.ref, resting: filed.chunk_id, also_resting: filed.chunk_id });
  records.ready = records.also_ready = await ingest(tools, side, 'land');
  await made(api.post(`/api/chunks/${records.ready}/promote`));
  await api.sweep('event_derivation');
}

async function file({ api }: Tools, { label, project }: Side): Promise<{ ref: string; chunk_id: string }> {
  const filed = await made(api.post('/api/work-sources/hub/items', { params: { project: project.id }, data: { title: `${label} item`, body: label } }));
  return { ref: String(filed.ref), chunk_id: filed.chunk_id! };
}

/** Ties the two projects together wherever a record of one can point at a record of the other. */
export async function entwine(tools: Tools, own: Side, other: Side): Promise<void> {
  const { api, forge } = tools;
  const wait = (chunk: string, on: string) => made(api.post(`/api/chunks/${chunk}/dependencies`, { data: { prerequisite_chunk_id: on } }));
  own.records.needed = (await file(tools, own)).chunk_id;
  await wait(own.records.resting!, other.records.resting!);
  await wait(other.records.resting!, own.records.needed);
  for (const [side, by] of [[own, other], [other, own]] as const) {
    await made(api.post('/api/findings/supersede', { data: { finding_ids: [side.records.superseded], superseded_by: by.records.finding_id, note: 'the same' } }));
  }
  // An issue of the person's own source that the other project holds.
  const slug = `${own.label}-code`;
  await made(api.put(`/api/projects/${other.project.id}/source-links/${slug}`));
  const issue = await forge.createIssue(`${OWNER}/${slug}`, { title: 'held elsewhere', body: '' });
  own.records.held = `${slug}:${issue.number}`;
  await made(api.post('/api/chunks', { data: { tokens: [own.records.held], project: other.project.id } }));
  own.records.taken = other.project.slug;
  // The tenant's sentinel wakes in both projects, and is hidden as the other project's own is. The person's requests
  // name their own where the other project's name it, so that it is asked for beside one that does not exist.
  await rouse(api, other.records.wide!, own.project);
  other.records.wide_wake = await rouse(api, other.records.wide!, other.project);
  Object.assign(own.records, { wide: own.records.sentinel, wide_name: own.records.sentinel_name, wide_wake: own.records.wake });
}
