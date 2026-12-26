import { expect, test } from '../../harness/fixtures';

test.use({ isolation: 'fresh-tenant' });
test('Fleet status projects the seeded tenant and its open queue', async ({ issue, fleetCli, testHub, tenant, project }) => {
  const filed = await issue('Fleet status proof');
  const argv = ['status', '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--project', project.slug, '--json'];
  const reference = await fleetCli('python', 'hub', argv);
  expect(reference.code, reference.stderr).toBe(0);
  const candidate = await fleetCli('winter', 'hub', argv);
  expect(candidate).toEqual(reference);
  expect(JSON.parse(candidate.stdout)).toMatchObject({ chunks: [{ chunk_id: filed.chunk.chunk_id }], questions: [], runners: { runners: [] }, spend: { cost_usd: 0 } });
});

test.describe('Project access', () => {
  test.use({ isolation: 'fresh-hub', hubConfig: { flags: { 'project-access': true } } });

  test('A project identity holds the edited role until removed', async ({ fleetCli, testHub, tenant, project }) => {
    const run = async (...args: string[]) => {
      const result = await fleetCli('winter', 'hub', [
        ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
      ]);
      expect(result.code, result.stderr).toBe(0);
      return JSON.parse(result.stdout);
    };
    const role = await run('role', 'create', 'Reader', '--verb', 'fleet:view');
    expect(await run('role', 'list')).toContainEqual(expect.objectContaining({ role_id: role.role_id }));
    const edited = await run('role', 'edit', 'Reader', '--add', 'chunk:control');
    expect(edited.revision).toBeGreaterThan(role.revision);

    const identity = await run('identity', 'create', 'Watcher', '--role', role.role_id, '--project', project.slug);
    const area = { kind: 'project', project_id: project.id };
    expect(identity.grant).toMatchObject({ area, role: { role_id: role.role_id } });
    const shown = await run('role', 'show', role.role_id);
    expect(shown.verbs).toEqual(expect.arrayContaining(['fleet:view', 'chunk:control']));
    expect(shown.holders.identities).toMatchObject([{ id: identity.identity_id, area }]);
    expect((await run('role', 'edit', 'Reader', '--remove', 'chunk:control')).verbs).toEqual(['fleet:view']);
    await run('identity', 'edit', 'Watcher', '--role', 'contributor');
    expect((await run('identity', 'show', 'Watcher')).grant.role.name).toBe('contributor');
    await run('identity', 'edit', 'Watcher', '--tenant-wide', '--name', 'Observer');
    expect(await run('identity', 'show', 'Observer')).toMatchObject({
      identity_id: identity.identity_id, grant: { area: { kind: 'tenant' } },
    });
    expect(await run('identity', 'delete', 'Observer')).toMatchObject({ identity_id: identity.identity_id, deleted: true });
    expect(await run('identity', 'list')).toEqual([]);
    expect((await run('role', 'show', role.role_id)).holders.identities).toEqual([]);
  });
});
