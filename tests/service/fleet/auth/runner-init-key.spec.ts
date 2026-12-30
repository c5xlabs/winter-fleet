import { expect, test } from '../../../harness/fixtures';

test.use({
  isolation: 'fresh-hub', coldInit: true, runnerStarted: false,
  hubConfig: { flags: { 'access-keys': true, 'project-access': true } },
});

test('runner init enrolls a host with the key installed by winter hub', async ({ api, testHub, fleetCli, runnerHosts }) => {
  // A fresh authenticated hub and a cold host migration take nearly 30 seconds together.
  test.slow();
  const choices = await api.get('/api/keys/choices');
  expect(choices.status).toBe(200);
  const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
  const admin = roles.find(({ role }) => role.name === 'admin')!.role;
  const identity = await api.post('/api/identities', { data: { name: 'enrollment', role_id: admin.role_id, area: { kind: 'tenant' } } });
  expect(identity.status).toBe(201);
  const issued = await api.post('/api/keys', { data: {
    name: 'build-box', acts_as: { kind: 'identity', identity_id: identity.body.identity_id },
  } });
  expect(issued.status).toBe(201);
  const { value, key } = issued.body as { value: string; key: { key_id: string } };
  const operatorStateHome = await fleetCli.installKey(testHub.coordinates, value);
  const who = await fleetCli('winter', 'hub', ['whoami', '--as-key', 'build-box', '--hub-url', testHub.coordinates.url]);
  expect(who.code, who.stderr).toBe(0);
  expect(who.stdout).toContain('enrollment');
  expect(who.stdout).toContain('build-box');
  const automatic = await fleetCli('winter', 'hub', ['whoami', '--json', '--hub-url', testHub.coordinates.url]);
  expect(automatic.code, automatic.stderr).toBe(0);
  expect(JSON.parse(automatic.stdout).acts_as).toMatchObject({ kind: 'identity', name: 'enrollment', identity_id: identity.body.identity_id });
  const host = await runnerHosts.create({ operatorStateHome });
  const runner = host.runners['runner-local']!;
  expect((await api.get(`/api/runners/${runner.id}`)).status).toBe(200);
  expect(host.initHostFile).not.toContain(value);
  expect(JSON.stringify(host.hubTokens())).not.toContain(value);
  const feed = await api.get(`/api/events?actor=identity:${identity.body.identity_id}`);
  expect(feed.body.events).toContainEqual(expect.objectContaining({
    act: expect.objectContaining({ kind: 'host.add', verb: 'runner:add', via: 'key', via_name: 'build-box', key_id: key.key_id }),
  }));
});
