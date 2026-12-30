import { expect, test as base, type OtlpSink } from '../../../harness/fixtures';
import { fleetClient, type FleetCli } from '../../../harness/fleet-cli';

const test = base.extend<{ sink: OtlpSink }>({
  sink: async ({ otlpSink }, use) => use(await otlpSink()),
  hubEnv: async ({ sink }, use) => use({ OTEL_EXPORTER_OTLP_ENDPOINT: sink.endpoint }),
});

test.use({
  isolation: 'fresh-hub', userRole: 'admin',
  hubConfig: {
    flags: { 'access-keys': true, 'project-access': true },
    tracing: { platform: true, platform_sample_ratio: 1 },
  },
});

test('browserless queue access by code, sign-in and pasted key through rotation and revocation', async ({
  fleetCli, fleetTools, user, tenant, testHub, freshHub, hubLog, sink,
}, info) => {
  // Two real device polls plus fresh hub startup.
  test.slow();
  const hub = testHub.coordinates;
  const api = user.api;
  const choices = await api.get('/api/keys/choices');
  expect(choices.status).toBe(200);
  const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
  const role_id = roles.find(({ role }) => role.name === 'admin')!.role.role_id;
  const key = (name: string) => ({ name, acts_as: { kind: 'person', role_id, area: { kind: 'tenant' } } });
  const login = async (machine: FleetCli, grant: object) => {
    const result = await machine.loginCode(hub, async (user_code) => {
      const headers = { Origin: hub.url };
      const lookup = await api.post('/api/auth/device/lookups', { headers, data: { user_code } });
      expect(lookup.status).toBe(200);
      expect(lookup.body.machine_name).toBe('build-box');
      const approval = await api.post(`/api/auth/device/requests/${lookup.body.request_id}/approval`, { headers, data: { grant } });
      expect(approval.status).toBe(204);
    });
    expect(result.code, result.stderr).toBe(0);
  };
  const queue = (machine: FleetCli) => machine('winter', 'hub', [
    'queue', 'get', '--hub-url', hub.url, '--tenant', tenant.id, '--json',
  ]);
  const read = async (machine: FleetCli) => {
    const result = await queue(machine);
    expect(result.code, result.stderr).toBe(0);
    expect(JSON.parse(result.stdout).entries).toEqual([]);
  };

  await login(fleetCli, { kind: 'key', tenant_id: tenant.id, key: key('original') });
  await read(fleetCli);
  const keys = (await api.get('/api/keys')).body as { name: string; key_id: string }[];
  const original = keys.find(k => k.name === 'original')!;

  const signedIn = fleetClient(fleetTools, info.outputPath('session-home'));
  await login(signedIn, { kind: 'session' });
  await read(signedIn);

  const issued = await api.post('/api/keys', { data: { ...key(original.name), replaces: original.key_id } });
  expect(issued.status).toBe(201);
  const replacement = issued.body as { value: string; key: { key_id: string } };
  const pasted = fleetClient(fleetTools, info.outputPath('paste-home'));
  await pasted.installKey(hub, replacement.value);
  await read(pasted);
  await read(fleetCli);
  await fleetCli.installKey(hub, replacement.value);
  await read(fleetCli);
  expect((await api.delete(`/api/keys/${original.key_id}`)).status).toBe(204);
  await read(fleetCli);
  expect((await api.delete(`/api/keys/${replacement.key.key_id}`)).status).toBe(204);
  const refused = await queue(fleetCli);
  expect(refused.code).toBe(1);
  expect(refused.stderr).toContain('key original was revoked');

  await freshHub.stop();
  const spans = sink.spans();
  expect(spans.some(span => span.name === 'GET /api/queue')).toBe(true);
  const logs = hubLog.lines();
  expect(logs.length).toBeGreaterThan(0);
  // Match even the original value, which only the client saw. Never print a leaking record.
  for (const records of [logs.map(line => line.raw), spans]) {
    expect(/wfk_[0-9A-Za-z]{49}/.test(JSON.stringify(records))).toBe(false);
  }
});
