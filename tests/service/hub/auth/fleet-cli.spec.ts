import { expect, test } from '../../../harness/fixtures';

test.use({ isolation: 'fresh-tenant', userRole: 'admin' });

test.describe('Access keys', () => {
  test.use({ isolation: 'fresh-hub', hubConfig: { flags: { 'access-keys': true, 'project-access': true } } });

  test('a permitted namesake cannot replace a forbidden role ID', async ({ fleetCli, testHub, tenant, user, people }) => {
    const choices = await user.api.get('/api/keys/choices');
    const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
    const id = roles.find(({ role }) => role.name === 'admin')!.role.role_id;
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    await fleetCli.login(user, testHub.coordinates);
    const shadow = await run('role', 'create', id, '--verb', 'fleet:view');
    expect(shadow.code, shadow.stderr).toBe(0);
    const name = 'rol_00000000000000000000000000';
    const named = await run('role', 'create', name, '--verb', 'fleet:view');
    expect(named.code, named.stderr).toBe(0);
    const namedId = JSON.parse(named.stdout).role_id;
    expect(namedId).not.toBe(name);
    const guest = await people.create({ role: 'guest' });
    await fleetCli.login(guest, testHub.coordinates);
    const available = await guest.api.get('/api/keys/choices');
    expect(available.body.roles).toContainEqual(expect.objectContaining({
      role: expect.objectContaining({ name: id, role_id: JSON.parse(shadow.stdout).role_id }),
    }));
    const result = await run('key', 'create', 'shadow-cli', '--role', id);
    expect(result.code, result.stderr).toBe(1);
    expect(result.stderr).toContain('permission required: needs');
    expect((await guest.api.get('/api/keys')).body).toEqual([]);
    const issued = await run('key', 'create', 'cli-probe', '--role', name);
    expect(issued.code, issued.stderr).toBe(0);
    expect(JSON.parse(issued.stdout).key.acts_as.role.role_id).toBe(namedId);
  });

  test('a forbidden identity ID takes precedence over an allowed identity name', async ({ fleetCli, testHub, tenant, user, people }) => {
    const choices = await user.api.get('/api/keys/choices');
    const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
    const identity = async (name: string, role: string) => {
      const roleId = roles.find(item => item.role.name === role)!.role.role_id;
      const response = await user.api.post('/api/identities', { data: {
        name, role_id: roleId, area: { kind: 'tenant' },
      } });
      expect(response.status).toBe(201);
      return response.body.identity_id as string;
    };
    const forbidden = await identity('private', 'admin');
    const permitted = await identity(forbidden, 'guest');
    const name = 'aid_00000000000000000000000000';
    const namedId = await identity(name, 'guest');
    expect(namedId).not.toBe(name);
    const guest = await people.create({ role: 'guest' });
    const available = await guest.api.get('/api/keys/choices');
    expect(available.body.identities).toContainEqual(expect.objectContaining({ name: forbidden, identity_id: permitted }));
    await fleetCli.login(guest, testHub.coordinates);
    const result = await fleetCli('winter', 'hub', [
      'key', 'create', 'probe', '--identity', forbidden, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id,
    ]);
    expect(result.code, result.stderr).toBe(1);
    expect(result.stderr).toContain('cannot act as this identity');
    expect((await guest.api.get('/api/keys')).body).toEqual([]);
    const issued = await fleetCli('winter', 'hub', [
      'key', 'create', 'named', '--identity', name, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    expect(issued.code, issued.stderr).toBe(0);
    expect(JSON.parse(issued.stdout).key.acts_as.identity_id).toBe(namedId);
  });

  test.describe('past the listing cutoff', () => {
    test.use({ clockMode: 'controlled' });

    test('an ended ID still takes precedence over a live name', async ({ fleetCli, testHub, tenant, user, clock }) => {
      const run = (...args: string[]) => fleetCli('winter', 'hub', [
        'key', ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
      ]);
      await fleetCli.login(user, testHub.coordinates);
      const original = await run('create', 'original', '--role', 'guest');
      expect(original.code, original.stderr).toBe(0);
      const id = JSON.parse(original.stdout).key.key_id;
      expect((await run('revoke', id)).code).toBe(0);
      expect((await user.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ key_id: id, state: 'ended' }));
      await clock.advance(91 * 86400);
      await fleetCli.login(user, testHub.coordinates);
      const namesake = await run('create', id, '--role', 'guest');
      expect(namesake.code, namesake.stderr).toBe(0);
      const live = expect.objectContaining({ name: id, key_id: JSON.parse(namesake.stdout).key.key_id, state: 'live' });
      expect((await user.api.get('/api/keys')).body).toEqual([live]);
      const revoked = await run('revoke', id);
      expect(revoked.code, revoked.stderr).toBe(0);
      expect(JSON.parse(revoked.stdout).revoked).toBe(id);
      expect((await user.api.get('/api/keys')).body).toEqual([live]);
    });
  });

  test('a manager revokes the issued ID before a personal namesake', async ({ fleetCli, testHub, tenant, user, people }) => {
    const member = await people.create({ role: 'contributor' });
    const choices = await member.api.get('/api/keys/choices');
    const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
    const guest = roles.find(({ role }) => role.name === 'guest')!.role;
    const issued = await member.api.post('/api/keys', { data: {
      name: 'target', acts_as: { kind: 'person', role_id: guest.role_id, area: { kind: 'tenant' } },
    } });
    expect(issued.status).toBe(201);
    const id = (issued.body.key as { key_id: string }).key_id;
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      'key', ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    const peer = await people.create({ role: 'guest' });
    await fleetCli.login(peer, testHub.coordinates);
    const personal = await run('create', id, '--role', 'guest');
    expect(personal.code, personal.stderr).toBe(0);
    const refused = await run('revoke', id);
    expect(refused.code).toBe(1);
    expect(refused.stderr).toContain('Key not found');
    expect((await member.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ key_id: id, state: 'live' }));
    expect((await peer.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ name: id, state: 'live' }));
    await fleetCli.login(user, testHub.coordinates);
    const namesake = await run('create', id, '--role', 'guest');
    expect(namesake.code, namesake.stderr).toBe(0);
    const revoked = await run('revoke', id);
    expect(revoked.code, revoked.stderr).toBe(0);
    expect((await member.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ key_id: id, state: 'ended' }));
    expect((await user.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ name: id, state: 'live' }));
  });

  test('a guest can still revoke a personal key whose name resembles an ID', async ({ fleetCli, testHub, tenant, people }) => {
    const guest = await people.create({ role: 'guest' });
    await fleetCli.login(guest, testHub.coordinates);
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      'key', ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    for (const name of ['key_backup', 'key_00000000000000000000000000']) {
      const created = await run('create', name, '--role', 'guest');
      expect(created.code, created.stderr).toBe(0);
      const id = JSON.parse(created.stdout).key.key_id;
      expect(id).not.toBe(name);
      const revoked = await run('revoke', name);
      expect(revoked.code, revoked.stderr).toBe(0);
      expect(JSON.parse(revoked.stdout).revoked).toBe(id);
      expect((await guest.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ key_id: id, state: 'ended' }));
    }
  });

  test('only a manager key can revoke another member’s key by ID', async ({ fleetCli, testHub, tenant, user, people }) => {
    const member = await people.create({ role: 'contributor' });
    const choices = await member.api.get('/api/keys/choices');
    const roles = choices.body.roles as { role: { name: string; role_id: string } }[];
    const guest = roles.find(({ role }) => role.name === 'guest')!.role;
    const issued = await member.api.post('/api/keys', { data: {
      name: 'target', acts_as: { kind: 'person', role_id: guest.role_id, area: { kind: 'tenant' } },
    } });
    expect(issued.status).toBe(201);
    const id = (issued.body.key as { key_id: string }).key_id;
    await fleetCli.login(user, testHub.coordinates);
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      'key', ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    for (const [name, role, state] of [['reader', 'guest', 'live'], ['manager', 'admin', 'ended']] as const) {
      const created = await run('create', name, '--role', role, '--install');
      expect(created.code, created.stderr).toBe(0);
      const revoked = await run('revoke', id, '--as-key', name);
      expect(revoked.code, revoked.stderr).toBe(role === 'admin' ? 0 : 1);
      expect((await member.api.get('/api/keys')).body).toContainEqual(expect.objectContaining({ key_id: id, state }));
      if (role === 'guest') expect.soft(revoked.stderr).toContain('Key not found');
    }
  });

  test('a key named like an ID is revoked by its issued ID', async ({ fleetCli, testHub, tenant, user }) => {
    await fleetCli.login(user, testHub.coordinates);
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      'key', ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    const name = 'key_01ARZ3NDEKTSV4RRFFQ69G5FAV';
    const issued = await run('create', name, '--role', 'guest');
    expect(issued.code, issued.stderr).toBe(0);
    const id = JSON.parse(issued.stdout).key.key_id;
    expect(id).not.toBe(name);
    const revoked = await run('revoke', name);
    expect(revoked.code, revoked.stderr).toBe(0);
    expect(JSON.parse(revoked.stdout).revoked).toBe(id);
    const listed = await run('list');
    expect(listed.code, listed.stderr).toBe(0);
    expect(JSON.parse(listed.stdout)).toContainEqual(expect.objectContaining({ key_id: id, name, state: 'ended' }));
  });

  test('a named guest key cannot borrow the signed-in administrator’s access', async ({ fleetCli, testHub, tenant, user }) => {
    await fleetCli.login(user, testHub.coordinates);
    const run = (...args: string[]) => fleetCli('winter', 'hub', [
      ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
    ]);
    const created = await run('key', 'create', 'key_backup', '--role', 'guest', '--expires-days', '10', '--install');
    expect(created.code, created.stderr).toBe(0);
    const listed = await run('key', 'list', '--all');
    expect(listed.code, listed.stderr).toBe(0);
    expect(JSON.parse(listed.stdout)).toContainEqual(expect.objectContaining({ name: 'key_backup' }));
    const refused = await run('key', 'list', '--all', '--as-key', 'key_backup');
    expect(refused.code).toBe(1);
    expect(refused.stderr).toContain('user:manage');
    const revoked = await run('key', 'revoke', 'key_backup');
    expect(revoked.code, revoked.stderr).toBe(0);
    const ended = await run('whoami', '--as-key', 'key_backup');
    expect(ended.code).toBe(1);
    expect(ended.stderr).toContain('key key_backup was revoked on');
  });
});

test.describe('Project access', () => {
  test.use({ isolation: 'fresh-hub', hubConfig: { flags: { 'project-access': true } } });

  test('Invitations resolve role names that look like role IDs', async ({ fleetCli, testHub, tenant, project, user }) => {
    await fleetCli.login(user, testHub.coordinates);
    const run = async (...args: string[]) => {
      const result = await fleetCli('winter', 'hub', [
        ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
      ]);
      expect(result.code, result.stderr).toBe(0);
      return JSON.parse(result.stdout);
    };
    const name = 'rol_guest_gardeners';
    const role = await run('role', 'create', name, '--verb', 'fleet:view');
    const { invitation } = await run('invite', 'create', '--email', 'garden@example.com', '--role', name, '--project', project.slug);
    expect(invitation).toMatchObject({ role_id: role.role_id, project_id: project.id });
    const edit = (key: string) => run('invite', 'edit', invitation.invitation_id, '--role', key);
    expect((await edit('guest')).role_id).not.toBe(role.role_id);
    expect(await edit(name)).toMatchObject({ role_id: role.role_id, project_id: project.id });
  });

  test('Moving a role preserves both areas and each grant can be revoked independently', async ({
    fleetCli, testHub, tenant, project, people, user,
  }) => {
    const member = await people.create({ role: 'guest' });
    await fleetCli.login(user, testHub.coordinates);
    const run = async (...args: string[]) => {
      const result = await fleetCli('winter', 'hub', [
        ...args, '--hub-url', testHub.coordinates.url, '--tenant', tenant.id, '--json',
      ]);
      expect(result.code, result.stderr).toBe(0);
      return JSON.parse(result.stdout);
    };
    const expectGrants = async (...grants: object[]) => {
      const members = await run('member', 'list');
      const row = members.find((item: { user_id: string }) => item.user_id === member.userId);
      expect(row).toMatchObject({ grants: expect.arrayContaining(grants) });
      expect(row.grants).toHaveLength(grants.length);
    };
    const grant = (area: Record<string, unknown>, name: string) => expect.objectContaining({
      area: expect.objectContaining(area), role: expect.objectContaining({ name }),
    });
    const wide = { kind: 'tenant' };
    const local = { kind: 'project', project_id: project.id };
    const reader = await run('role', 'create', 'Reader', '--verb', 'fleet:view');
    await run('member', 'grant', member.userId, 'Reader');
    await run('member', 'grant', member.userId, reader.role_id, '--project', project.slug);
    await expectGrants(grant(wide, 'Reader'), grant(local, 'Reader'));

    await run('role', 'move', 'Reader', 'contributor');
    await run('role', 'delete', reader.role_id);
    expect(await run('role', 'list')).not.toContainEqual(expect.objectContaining({ role_id: reader.role_id }));
    await expectGrants(grant(wide, 'contributor'), grant(local, 'contributor'));
    await run('member', 'revoke', member.userId, '--tenant-role');
    await expectGrants(grant(local, 'contributor'));
    await run('member', 'revoke', member.userId, '--project', project.slug);
    await expectGrants();
  });
});

test('Removing a member hands their unfinished chunk to the named administrator', async ({ fleetCli, testHub, tenant, issue, people, user }) => {
  const hub = testHub.coordinates;
  const departing = await people.create({ role: 'admin' });
  const filed = await issue('Transfer this unfinished chunk');
  await fleetCli.login(user, hub);
  const run = async (...args: string[]) => {
    const result = await fleetCli('winter', 'hub', [...args, '--hub-url', hub.url, '--tenant', tenant.id, '--json']);
    expect(result.code, result.stderr).toBe(0);
    return JSON.parse(result.stdout);
  };
  const chunk = () => run('chunk', 'get', filed.chunk.chunk_id);
  const original = (await chunk()).accountable.user_id;
  expect(await run('handover', original, departing.userId)).toMatchObject({ chunks: 1 });
  expect(await run('member', 'work', departing.userId)).toEqual({ chunks: 1, cadences: 0, sentinels: 0 });
  expect((await chunk()).accountable.user_id).toBe(departing.userId);
  await run('member', 'revoke', departing.userId, '--hand-to', user.userId);
  expect(await run('member', 'list')).not.toContainEqual(expect.objectContaining({ user_id: departing.userId }));
  expect((await chunk()).accountable.user_id).toBe(user.userId);
});
