import { expect, test, traced, type Clock, type Wire } from '../../../harness/fixtures';

const flags = { 'agent-access': true, 'project-access': true };
test.use({ isolation: 'fresh-hub', runnerStarted: false, hubConfig: async ({ hubConfig }, use) => { await use({ ...hubConfig, flags }); } });

type World = Pick<Parameters<Parameters<typeof test>[2]>[0], 'api' | 'people' | 'fleetCli' | 'testHub' | 'runnerHosts' | 'repository' | 'issue' | 'project' | 'workerCheckpoint' | 'bearer'>;
type Change = 'demote' | 'remove' | 'none';

function agentGraph({ fleetCli, project, testHub, workerCheckpoint }: World, repositoryName: string, stateHome: string) {
  const node = (name: string, to: string) => {
    workerCheckpoint.release(name);
    return {
      executor: 'runner', session: 'fresh', acts_on_hub: name === 'schedule',
      prompt: [
        'import json, os, pathlib, subprocess',
        ...(name === 'build' ? [
          `repo = pathlib.Path(os.environ['WR_ENV_WORKDIRS'].split(',')[0]) / ${JSON.stringify(repositoryName)}`,
          "(repo / 'BUILD.md').write_text('nightly build')",
          "subprocess.run(['git', 'add', 'BUILD.md'], cwd=repo, check=True)",
          "subprocess.run(['git', '-c', 'user.name=Builder', '-c', 'user.email=builder@example.invalid', 'commit', '-m', 'feat: build nightly'], cwd=repo, check=True)",
        ] : []),
        "state = pathlib.Path(os.environ.get('XDG_STATE_HOME', ''))",
        "if not state.is_absolute(): state = pathlib.Path.home() / '.local/state'",
        "sessions = state / 'winter/fleet/sessions.json'",
        `visible = state == pathlib.Path(${JSON.stringify(stateHome)}) and sessions.is_file() and os.access(sessions, os.R_OK)`,
        `result = subprocess.run(${JSON.stringify([fleetCli.hubBinary, 'cadence', 'create', 'nightly', '--project', project.slug, '--cron', '0 3 * * *', '--zone', 'UTC', '--hub-url', testHub.coordinates.url])}, capture_output=True, text=True)`,
        workerCheckpoint.snippet(name, 'json.dumps([visible, result.returncode, result.stderr])'),
        ...(name === 'schedule' ? [workerCheckpoint.snippet('grant', 'os.environ["WH_TOKEN"]')] : []),
      ].join('\n'),
      judgement: { prompt: "verdict('pass', 'finished')\n", choices: { pass: { description: 'finished', to } } },
    };
  };
  workerCheckpoint.release('grant');
  return { name: 'default', entry: 'build', nodes: {
    build: node('build', 'approve'),
    approve: { executor: 'runner', judgement: { by: 'human', choices: { proceed: { description: 'Schedule it.', to: 'schedule' } } } },
    schedule: node('schedule', 'done'),
  } };
}

async function scenario(world: World, enrolledBy: 'admin' | 'contributor', change: Change, clock?: Clock) {
  const { api, people, fleetCli, testHub, runnerHosts, repository, issue, workerCheckpoint } = world;
  const operator = await people.create({ role: enrolledBy });
  const person = await people.create({ role: 'admin' });
  const stored = await people.create({ role: 'admin' });
  const repo = await repository();
  const roles = (await api.get<Wire.RoleView[]>('/api/roles')).body;
  if (enrolledBy === 'contributor') {
    // The built-in contributor needs one additional verb to enroll a host.
    const contributor = roles.find((r) => r.name === 'contributor')!;
    const grant = await api.patch(`/api/roles/${contributor.role_id}`, {
      headers: { 'If-Match': String(contributor.revision) }, data: { add: ['runner:add'] },
    });
    expect(grant.ok, JSON.stringify(grant.body)).toBe(true);
  }
  await fleetCli.login(operator, testHub.coordinates);
  const host = await runnerHosts.create({ operatorStateHome: fleetCli.stateHome, runnerRepositories: { [repo.name]: repo.origin! } });
  const local = fleetCli.onHost(host.home);
  await local.login(stored, testHub.coordinates);
  await host.restart();
  const role = roles.find((r) => r.name === 'admin')!;
  const identity = await api.post('/api/identities', { data: { name: 'scheduler', role_id: role.role_id, area: { kind: 'tenant' } } });
  expect(identity.status, JSON.stringify(identity.body)).toBe(201);
  const identity_id = identity.body.identity_id;
  const graph = agentGraph(world, repo.name, local.stateHome);
  const minted = await api.post('/api/graphs', { data: { definition_yaml: JSON.stringify(graph) } });
  expect(minted.status, JSON.stringify(minted.body)).toBe(201);
  const id = (await issue('schedule nightly', { repository: repo })).chunk.chunk_id;
  const path = `/api/chunks/${id}`;
  const edited = await api.patch(path, { data: { run_as: { kind: 'identity', identity_id } } });
  expect(edited.status, JSON.stringify(edited.body)).toBe(202);
  const promoted = await person.api.post(`${path}/promote`);
  expect(promoted.status, JSON.stringify(promoted.body)).toBe(202);
  const detail = async () => (await api.get<Wire.ChunkDetail>(path)).body;
  const advance = async () => {
    await clock?.advance(1);
    expect((await host.step()).outcome).toBe('completed');
    const chunk = await detail();
    return chunk.status;
  };
  await expect.poll(advance, { timeout: 45000 }).toBe('waiting_on_human');
  const earlyStarts = workerCheckpoint.arrivals('schedule');
  const member = `/api/members/${person.userId}`;
  const decision = (await detail()).decision!;
  if (change === 'remove') {
    const removed = await api.delete(member);
    expect(removed.ok, JSON.stringify(removed.body)).toBe(true);
  } else if (change === 'demote') {
    const demoted = await api.put(member, { data: { role: 'guest' } });
    expect(demoted.ok, JSON.stringify(demoted.body)).toBe(true);
  }
  await clock?.advance(1);
  const reply = await api.post(`/api/decisions/${decision.decision_id}/resolutions`, { data: { choice: 'proceed' } });
  expect(reply.ok, JSON.stringify(reply.body)).toBe(true);
  if (change === 'remove') {
    await advance();
    await advance();
  } else {
    await expect.poll(advance, { timeout: 45000 }).toBe('done');
  }
  return { host, id, detail, earlyStarts, local, operator, stored, identity_id, person };
}

async function checkBehavior(world: World, state: Awaited<ReturnType<typeof scenario>>, change: Change) {
  const { api, testHub, workerCheckpoint, project, bearer } = world;
  const { host, id, detail, earlyStarts, local, operator, stored, identity_id, person } = state;
  const enrollment = await api.get<Wire.HostRegistryListResponse>('/api/hosts');
  expect(enrollment.body.hosts).toMatchObject([{ added_by: operator.username }]);
  const who = await local('winter', 'hub', ['whoami', '--hub-url', testHub.coordinates.url]);
  expect(who.code, who.stderr).toBe(0);
  expect(who.stdout).toContain(stored.username);
  expect(earlyStarts).toBe(0);
  const command = (node: string) => {
    const [visible, code, stderr] = JSON.parse(workerCheckpoint.payload(node));
    expect(visible, `${node} can read the host admin's session file`).toBe(true);
    return [code, stderr];
  };
  expect(command('build')).toEqual([1, 'error: this step has no access to the hub\n']);
  const cadences = async () => (await api.get<Wire.CadenceView[]>(`/api/projects/${project.slug}/cadences`)).body;
  if (change === 'remove') {
    expect((await detail()).awaiting_person).not.toBeNull();
    const leases = await host.socketApi.leasesForChunk(host.runners['runner-local']!.runnerId, id);
    expect(leases.items.map((lease) => lease.node_name)).toEqual(['build']);
    expect(workerCheckpoint.arrivals('schedule')).toBe(0);
    expect(await cadences()).toEqual([]);
    return;
  }
  const result = command('schedule');
  if (change === 'demote') {
    expect(result).toEqual([1, expect.stringContaining('cadence:edit')]);
    expect(await cadences()).toEqual([]);
  } else {
    expect(result).toEqual([0, '']);
    const created = await cadences();
    expect(created).toMatchObject([{ slug: 'nightly' }]);
    const feed = await api.get('/api/events?actor=agents');
    expect(feed.body.events).toContainEqual(expect.objectContaining({ chunk_id: id, act: expect.objectContaining({
      via: 'agent', via_name: 'schedule', identity: { identity_id, name: 'scheduler' }, person: { user_id: person.userId, name: person.username },
      kind: 'cadence.create', verb: 'cadence:edit', subject: expect.objectContaining({ name: created[0]!.slug }),
    }) }));
  }
  const ended = await (await bearer(workerCheckpoint.payload('grant'))).get('/api/me');
  expect(ended.status).toBe(401);
  expect(ended.body.type).toBe('urn:blizzard:problem:step-ended');
}

for (const [role, change] of [['admin', 'none'], ['contributor', 'none'], ['admin', 'demote'], ['admin', 'remove']] as const) {
  test(`agent access on a host enrolled by ${role}, membership change: ${change}`, async ({ api, people, fleetCli, testHub, runnerHosts, repository, issue, project, workerCheckpoint, bearer }) => {
    test.setTimeout(150000);
    const world = { api, people, fleetCli, testHub, runnerHosts, repository, issue, project, workerCheckpoint, bearer };
    await checkBehavior(world, await scenario(world, role, change), change);
  });
}

test.describe('trace companion', () => {
  test.use({ clockMode: 'controlled' });
  traced('agent cadence command and hub request share the schedule step', async ({ api, people, fleetCli, testHub, runnerHosts, repository, issue, project, workerCheckpoint, bearer, clock, flushTraces, freshHub, traceSink }) => {
    test.setTimeout(150000);
    const { host, id } = await scenario({ api, people, fleetCli, testHub, runnerHosts, repository, issue, project, workerCheckpoint, bearer }, 'admin', 'none', clock);
    await clock.advance(1);
    await flushTraces(host);
    await host.stop();
    await freshHub.stop();
    const spans = traceSink.spans();
    const step = spans.find((s) => s.name === 'step schedule' && s.attributes['blizzard.chunk.id'] === id)!;
    expect(step).toBeDefined();
    const trace = spans.filter((s) => s.traceId === step.traceId);
    const command = trace.find((s) => s.name === 'hub cadence create' && s.parentSpanId === step.spanId)!;
    expect(command).toBeDefined();
    const request = trace.find((s) => s.name === 'POST /api/projects/{project}/cadences' && s.parentSpanId === command.spanId);
    expect(request?.attributes['blizzard.agent.chunk.id']).toBe(id);
  });
});
