import * as fs from 'node:fs';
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

test.describe('Sentinels', () => {
  test.use({ isolation: 'fresh-hub', hubConfig: { flags: { 'project-access': true, sentinels: true } } });

  test('A sentinel is defined from its files, woken, paused and removed', async ({ fleetCli, testHub, tenant, project }, info) => {
    const target = ['--hub-url', testHub.coordinates.url, '--tenant', tenant.id];
    const text = async (args: string[], input?: string) => {
      const stdin = input === undefined ? undefined : { url: '', leaseId: '', token: '', input };
      const result = await fleetCli('winter', 'hub', [...args, ...target], stdin);
      expect(result.code, result.stderr).toBe(0);
      return result.stdout;
    };
    const run = async (...args: string[]) => JSON.parse(await text([...args, '--json']));
    await run('identity', 'create', 'Gardener', '--role', 'contributor');
    expect(await run('sentinel', 'list')).toEqual([]);

    const folder = info.outputPath('definition');
    fs.mkdirSync(folder);
    fs.writeFileSync(`${folder}/gardener.md`, 'Tend the garden.\nLeave a note.\n');
    const file = `${folder}/gardener.yaml`;
    fs.writeFileSync(file, [
      'name: gardener', 'lifetime_scope: project', 'acts_as: Gardener', 'wake:', '  - garden.proposal.raised',
      'session: {}', 'instructions: ./gardener.md', '',
    ].join('\n'));
    expect(await run('sentinel', 'apply', file, '--dry-run')).toMatchObject({ outcome: 'created', sentinel: null });
    expect(await run('sentinel', 'list')).toEqual([]);
    expect(await run('sentinel', 'apply', file)).toMatchObject({ outcome: 'created', sentinel: { name: 'gardener' } });
    expect(await run('sentinel', 'apply', file)).toMatchObject({ outcome: 'unchanged' });

    const yaml = await text(['sentinel', 'get', 'gardener', '--yaml']);
    expect(yaml).toContain('Tend the garden.');
    expect(await text(['sentinel', 'apply', '-'], yaml)).toBe('sentinel gardener unchanged\n');

    fs.writeFileSync(`${folder}/gardener.md`, '/garden now');
    expect(await run('sentinel', 'apply', file)).toMatchObject({ outcome: 'updated' });
    const command = await text(['sentinel', 'get', 'gardener', '--yaml']);
    expect(await text(['sentinel', 'apply', '-'], command)).toBe('sentinel gardener unchanged\n');

    const wake = await run('sentinel', 'wake', 'gardener', '--project', project.slug);
    expect(wake).toMatchObject({ kind: 'by-hand', project: { slug: project.slug } });
    await run('sentinel', 'wake', 'gardener', '--again', wake.wake_id);
    const shown = await run('sentinel', 'show', 'gardener', '--project', project.slug);
    expect(shown.seats).toMatchObject([{ project: { project_id: project.id }, queued: 2 }]);
    expect(shown.seats[0].queue[0].wake_id).toBe(wake.wake_id);
    expect((await run('sentinel', 'show', 'gardener', '--project', 'absent')).seats).toEqual([]);

    expect((await run('sentinel', 'pause', 'gardener')).standing.paused).toBe(true);
    expect((await run('sentinel', 'resume', 'gardener')).standing.paused).toBe(false);

    fs.writeFileSync(file, 'name: gardener\nwake: []\ninstructions: ./gardener.md\n');
    const refused = await fleetCli('winter', 'hub', ['sentinel', 'apply', file, ...target]);
    expect(refused.code).toBe(1);
    expect(refused.stderr.split('\n')).toEqual(expect.arrayContaining([
      'lifetime_scope: expected nonempty text', 'wake: expected at least one wake',
    ]));

    expect(await run('sentinel', 'delete', 'gardener')).toEqual({ sentinel: 'gardener', deleted: true });
    expect(await run('sentinel', 'list')).toEqual([]);
  });
});

test.describe('Sentinels off', () => {
  test.use({ isolation: 'fresh-hub', hubConfig: { flags: { sentinels: false } } });

  test('A sentinel command says its flag is off', async ({ fleetCli, testHub, tenant }) => {
    const result = await fleetCli('winter', 'hub', [
      'sentinel', 'list', '--hub-url', testHub.coordinates.url, '--tenant', tenant.id,
    ]);
    expect(result.code).toBe(1);
    expect(result.stderr).toContain('behind the flag sentinels, which is off');
  });
});
