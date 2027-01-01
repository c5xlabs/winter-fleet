import { expect, test, type Wire } from '../../harness/fixtures';

test.use({ isolation: 'fresh-hub', userRole: 'admin' });

test.beforeEach(async ({ page, user, wideViewport }) => {
  await page.setViewportSize(wideViewport);
  await page.context().addCookies((await user.context.storageState()).cookies);
});

test.describe('Access keys', () => {
  test.use({ hubConfig: { flags: { 'access-keys': true, 'project-access': true } } });

  test('a person sees a new key once, then revokes it after reload', async ({ page, user, anonymous }) => {
    await page.goto('/settings/account');
    await page.getByRole('button', { name: 'Create key', exact: true }).click();
    await page.getByTestId('key-name').fill('release build');
    await page.getByTestId('key-acts-as').click();
    await page.getByRole('option', { name: 'contributor · Whole tenant', exact: true }).click();
    await page.getByTestId('key-days').fill('14');
    await page.getByTestId('key-submit').click();
    const secret = page.getByTestId('issued-key-value');
    await expect(secret).toBeVisible();
    const value = (await secret.innerText()).trim();
    await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {
      configurable: true, value: { writeText: () => Promise.reject(new Error('Denied')) },
    }));
    await page.getByRole('button', { name: 'Copy key' }).click();
    await expect(page.getByText(/copy it manually/i)).toBeVisible();
    await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: { writeText: async () => undefined } }));
    await page.getByRole('button', { name: 'Copy key' }).click();
    await expect(page.getByText(/copy it manually/i)).toHaveCount(0);
    await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
    await page.getByRole('button', { name: 'Copy key' }).click();
    await expect(page.getByText(/copy it manually/i)).toBeVisible();
    await expect(secret).toHaveText(value);
    const headers = { Authorization: `Bearer ${value}` };
    expect((await anonymous.get('/api/keys/self', { headers })).status).toBe(200);
    const [key] = (await user.api.get<Wire.KeyView[]>('/api/keys')).body;
    expect(key?.name).toBe('release build');
    expect(Date.parse(key!.expires_at) - Date.parse(key!.created_at)).toBe(14 * 86_400_000);

    await page.reload();
    const row = page.getByTestId('key-row').filter({ hasText: 'release build' });
    await expect(row).toContainText('contributor');
    await expect(secret).toHaveCount(0);
    await expect(page.locator('body')).not.toContainText(value);
    await row.getByRole('button', { name: /revoke/i }).click();
    await expect(page.getByRole('dialog')).toContainText(key!.hint);
    await page.context().setOffline(true);
    try {
      await page.getByRole('button', { name: 'Revoke key', exact: true }).click();
      await expect(row).toContainText('Revoking');
      expect((await anonymous.get('/api/keys/self', { headers })).status).toBe(200);
    } finally {
      await page.context().setOffline(false);
    }
    await expect(row).toContainText(/ended/i);
    expect((await anonymous.get('/api/keys/self', { headers })).status).toBe(401);
  });

  test('an admin sees another member’s last key use and revokes the key', async ({ page, people, anonymous }) => {
    const member = await people.create({ role: 'contributor' });
    const choices = await member.api.get<Wire.KeyChoices>('/api/keys/choices');
    const { role } = choices.body.roles.find(choice => choice.role.name === 'contributor')!;
    const issued = await member.api.post<Wire.IssuedKey>('/api/keys', {
      data: {
        name: 'nightly build',
        acts_as: { kind: 'person', role_id: role.role_id, area: { kind: 'tenant' } },
      },
    });
    expect(issued.status).toBe(201);
    const headers = { Authorization: `Bearer ${issued.body.value}` };
    expect((await anonymous.get('/api/keys/self', { headers })).status).toBe(200);
    const [used] = (await member.api.get<Wire.KeyView[]>('/api/keys')).body;
    expect(used?.last_used_at).toBeTruthy();

    await page.goto('/settings/account');
    await page.getByTestId('settings-tab-keys').click();
    const row = page.getByTestId('key-row').filter({ hasText: 'nightly build' });
    await expect(row).toContainText(member.username);
    const lastUse = row.getByTestId('key-last-used');
    await expect(lastUse).toBeVisible();
    await expect(lastUse).toHaveAttribute('datetime', used!.last_used_at!);
    await row.getByRole('button', { name: /revoke/i }).click();
    await expect(page.getByRole('dialog')).toContainText(used!.hint);
    await expect(page.getByRole('dialog')).toContainText(member.username);
    await page.getByRole('button', { name: 'Revoke key', exact: true }).click();
    await expect(row).toContainText(/ended/i);
    expect((await anonymous.get('/api/keys/self', { headers })).status).toBe(401);
  });
});

test.describe('Project access', () => {
  test.use({ hubConfig: { flags: { 'project-access': true } } });

  test('a project manager finds Members and grants by username only within their project', async ({
    page, user, people, project,
  }) => {
    const manager = await people.create({ role: 'guest' });
    const member = await people.create({ role: 'guest' });
    const roles = await user.api.get<Wire.RoleView[]>('/api/roles');
    const admin = roles.body.find(role => role.builtin === 'admin')!;
    const granted = await user.api.put(`/api/members/${manager.userId}/grants/${project.slug}`, {
      data: { role_id: admin.role_id },
    });
    expect(granted.status).toBe(200);
    await page.context().addCookies((await manager.context.storageState()).cookies);
    await page.goto('/settings/account');
    await page.getByTestId('settings-tab-members').click();
    await expect(page.getByTestId('members-invitations')).toHaveCount(0);
    await page.getByTestId('members-username').fill(member.username);
    await page.getByTestId('members-area').click();
    await expect(page.getByRole('option')).toHaveCount(1);
    await page.getByRole('option', { name: project.slug, exact: true }).click();
    await page.getByTestId('members-role').click();
    await page.getByRole('option', { name: 'contributor', exact: true }).click();
    await page.getByTestId('members-save-grant').click();
    const row = page.getByTestId('members-list-row').filter({ hasText: member.username });
    await expect(row.getByTestId('members-grant')).toContainText(`contributor · ${project.slug}`);
    await expect(row.getByTestId('members-list-revoke')).toHaveCount(0);
    await row.getByTestId('members-revoke-grant').click();
    await expect.poll(async () => {
      const result = await user.api.get<Wire.MemberView[]>('/api/members');
      return result.body.find(entry => entry.user_id === member.userId)?.grants;
    }).toEqual([expect.objectContaining({ area: { kind: 'tenant' }, role: expect.objectContaining({ name: 'guest' }) })]);
  });

  test('an edited invitation admits a guest to winter alone, then an admin changes that grant to contributor', async ({
    page, user, people,
  }) => {
    const project = await user.api.post('/api/projects', { data: { slug: 'winter', name: 'winter' } });
    expect(project.status).toBe(201);
    const email = 'winter-member@blizzard.test';
    await page.goto('/settings/members');
    await page.getByTestId('members-invite-email').fill(email);
    await page.getByTestId('members-invite-area').click();
    await page.getByRole('option', { name: 'winter', exact: true }).click();
    await page.getByTestId('members-invite-role').click();
    await page.getByRole('option', { name: 'contributor', exact: true }).click();
    await page.getByTestId('members-invite').click();
    const link = await page.getByTestId('members-invite-link').innerText();
    const token = new URL(link).pathname.split('/').at(-1)!;
    const invitation = page.getByTestId('members-invitation').filter({ hasText: email });
    await expect(invitation).toContainText('contributor');
    await expect(invitation).toContainText('winter');
    await invitation.getByRole('button', { name: /role/i }).click();
    await page.getByRole('option', { name: 'guest', exact: true }).click();
    await expect(invitation).toContainText('guest');
    const roles = await user.api.get<Wire.RoleView[]>('/api/roles');
    const guest = roles.body.find((role) => role.name === 'guest');
    expect(guest).toBeDefined();
    await expect.poll(async () => {
      const listed = await user.api.get<Wire.InvitationListResponse>('/api/invitations');
      return listed.body.invitations.find((entry) => entry.email === email)?.role_id;
    }).toBe(guest?.role_id);

    await expect(invitation.getByTestId('members-invitation-role')).toBeEnabled();
    const accepted = await people.signIn(email, { invite: token });
    expect(accepted.session).toBeTruthy();
    const grants = async () => {
      const members = await user.api.get<Wire.MemberView[]>('/api/members');
      return members.body.find((member) => member.email === email)?.grants;
    };
    const winterOnly = (name: string) => [expect.objectContaining({
      area: expect.objectContaining({ kind: 'project', project_id: project.body.project_id }),
      role: expect.objectContaining({ name }),
    })];
    expect(await grants()).toEqual(winterOnly('guest'));
    await page.reload();
    const member = page.getByTestId('members-list-row').filter({ hasText: email });
    await expect(member).toContainText('winter');
    await member.getByRole('button', { name: /role/i }).click();
    await page.getByRole('option', { name: 'contributor', exact: true }).click();
    await expect(member).toContainText('contributor');
    await expect.poll(grants).toEqual(winterOnly('contributor'));
  });
});

for (const outcome of ['transfer', 'waiting', 'refusal'] as const) {
  test(`removing a member with unfinished work: ${outcome}`, async ({ page, people, user, issue, project }) => {
    const departing = await people.create({ role: 'admin' });
    const successor = await people.create({ role: 'admin' });
    const { chunk } = await issue('Unfinished work');
    const detail = await user.api.get(`/api/chunks/${chunk.chunk_id}`);
    const moved = await user.api.post('/api/handovers', {
      data: { from_user_id: detail.body.accountable.user_id, to_user_id: departing.userId },
    });
    expect(moved.body).toMatchObject({ chunks: 1 });
    const routines = await departing.api.post(`/api/projects/${project.slug}/routines`, {
      data: { slug: 'sweep', graph_name: 'garden-routine', default_scope_slug: 'sweep' },
    });
    expect(routines.status).toBe(201);
    const cadence = await departing.api.post(`/api/projects/${project.slug}/cadences`, {
      data: { slug: 'nightly', schedule: { cron: '0 20 * * *', zone: 'UTC' }, chores: [{ key: 'plain', routine: 'sweep' }] },
    });
    expect(cadence.status).toBe(201);

    await page.goto('/settings/members');
    const row = page.getByTestId('members-list-row').filter({ hasText: departing.username });
    await row.getByTestId('members-list-revoke').click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toContainText(/1 chunk/i);
    await expect(dialog).toContainText(/1 cadence/i);
    await dialog.getByRole('button', { name: /hand|takes over/i }).click();
    await page.getByRole('option', { name: outcome === 'waiting' ? /waiting/i : successor.username }).click();
    if (outcome === 'refusal') {
      // The choice was valid when the dialog opened. Another administrator demotes the taker before confirmation.
      const demoted = await user.api.put(`/api/members/${successor.userId}`, { data: { role: 'guest' } });
      expect(demoted.status).toBe(200);
    }
    await dialog.getByRole('button', { name: /^(remove|revoke)/i }).click();
    if (outcome === 'refusal') {
      await expect(page.getByText(/hand work to yourself or another tenant admin/i)).toBeVisible();
      await expect(row).toBeVisible();
    } else {
      await expect(row).toHaveCount(0);
    }
    const owner = outcome === 'transfer' ? successor : departing;
    const work = await user.api.get(`/api/members/${owner.userId}/work`);
    expect(work.body).toEqual({ chunks: 1, cadences: 1, sentinels: 0 });
    const after = await user.api.get(`/api/chunks/${chunk.chunk_id}`);
    expect(after.body.accountable.user_id).toBe(owner.userId);
    const nightly = await user.api.get<Wire.CadenceDetail>(`/api/cadences/${cadence.body.cadence_id}`);
    expect(nightly.body.accountable?.user_id).toBe(owner.userId);
    if (outcome === 'waiting') {
      expect(after.body.awaiting_person).toMatchObject({ person: { user_id: departing.userId } });
      expect(nightly.body.awaiting_person).toMatchObject({ person: { user_id: departing.userId } });
    } else {
      expect(after.body.awaiting_person).toBeNull();
      expect(nightly.body.awaiting_person).toBeNull();
    }
  });
}
