import { expect, type Person, type Wire, test } from '../../harness/fixtures';

test.use({ isolation: 'fresh-hub', userRole: 'admin', hubConfig: { flags: { 'project-access': true } } });

async function roleNamed(admin: Person, name: string) {
  const roles = await admin.api.get<Wire.RoleView[]>('/api/roles');
  expect(roles.status).toBe(200);
  const role = roles.body.find((candidate) => candidate.name === name);
  if (!role) throw new Error(`Missing role ${name}`);
  return role;
}

async function seedIdentity(admin: Person, name: string, roleId: string, projectId: string) {
  const created = await admin.api.post('/api/identities', {
    data: { name, role_id: roleId, area: { kind: 'project', project_id: projectId } },
  });
  expect(created.status).toBe(201);
}

test('a tenant admin edits a role, moves its holder and removes the empty role', async ({
  page, wideViewport, user, project,
}) => {
  await page.setViewportSize(wideViewport);
  await page.context().addCookies((await user.context.storageState()).cookies);
  await page.goto('/settings/roles');
  await page.getByTestId('roles-new-name').fill('Readers');
  await page.getByTestId('roles-create').click();
  await page.getByRole('checkbox', { name: 'fleet:view for Readers' }).click();
  await expect.poll(async () => (await roleNamed(user, 'Readers')).verbs).toContain('fleet:view');
  await page.getByRole('button', { name: 'Details for Readers' }).click();
  await page.getByTestId('roles-rename').click();
  await page.getByTestId('roles-name').fill('Observers');
  await page.getByTestId('roles-save').click();
  const column = page.getByRole('columnheader').filter({ hasText: 'Observers' });
  await expect(column).toBeVisible();
  const role = await roleNamed(user, 'Observers');
  await seedIdentity(user, 'watch-bot', role.role_id, project.id);
  await page.reload();
  await expect(page.getByRole('checkbox', { name: 'fleet:view for Observers' })).toBeChecked();
  await column.getByTestId('roles-inspect').click();
  await expect(page.getByTestId('roles-holders')).toContainText('watch-bot');
  await page.getByTestId('roles-remove').click();
  await page.getByTestId('roles-remove-confirm-confirm').click();
  await expect(page.getByTestId('roles-refusals')).toContainText('watch-bot');
  await page.getByTestId('roles-target').click();
  await page.getByRole('option', { name: 'contributor', exact: true }).click();
  await page.getByTestId('roles-move').click();
  await expect.poll(async () => (await user.api.get<Wire.IdentityView[]>('/api/identities')).body).toMatchObject([
    { name: 'watch-bot', grant: { role: { name: 'contributor' }, area: { project_id: project.id } } },
  ]);
  await page.getByTestId('roles-remove').click();
  await page.getByTestId('roles-remove-confirm-confirm').click();
  await expect(column).toHaveCount(0);
  const roles = await user.api.get<Wire.RoleView[]>('/api/roles');
  expect(roles.status).toBe(200);
  expect(roles.body.map((entry) => entry.role_id)).not.toContain(role.role_id);
});

test('a project admin sees only local identities and can create, narrow and remove one', async ({
  page, wideViewport, user, people, project,
}) => {
  const manager = await people.create({ role: 'guest' });
  const admin = await roleNamed(user, 'admin');
  const winter = await user.api.post('/api/projects', { data: { slug: 'winter', name: 'winter' } });
  expect(winter.ok).toBe(true);
  const granted = await user.api.put(`/api/members/${manager.userId}/grants/winter`, {
    data: { role_id: admin.role_id },
  });
  expect(granted.status).toBe(200);
  const guest = await roleNamed(user, 'guest');
  await seedIdentity(user, 'local-bot', guest.role_id, winter.body.project_id);
  await seedIdentity(user, 'default-bot', guest.role_id, project.id);

  await page.setViewportSize(wideViewport);
  await page.context().addCookies((await manager.context.storageState()).cookies);
  await page.goto('/settings/identities');
  await expect(page.getByText('local-bot', { exact: true })).toBeVisible();
  await expect(page.getByText('default-bot', { exact: true })).toHaveCount(0);
  await page.getByTestId('identity-add').click();
  await page.getByTestId('identity-name').fill('build-bot');
  await expect(page.getByTestId('identity-area')).toContainText('winter');
  await page.getByTestId('identity-role').click();
  await page.getByRole('option', { name: 'contributor', exact: true }).click();
  await page.getByTestId('identity-save').click();
  const row = page.getByTestId('identity-row').filter({ hasText: 'build-bot' });
  await expect(row).toContainText('contributor · winter');
  await row.getByTestId('identity-edit').click();
  await page.getByTestId('identity-name').fill('reader-bot');
  await page.getByTestId('identity-role').click();
  await page.getByRole('option', { name: 'guest', exact: true }).click();
  await page.getByTestId('identity-save').click();
  const narrowed = page.getByTestId('identity-row').filter({ hasText: 'reader-bot' });
  await expect(narrowed).toContainText('guest · winter');
  await page.reload();
  await expect(narrowed).toContainText('guest · winter');
  await narrowed.getByTestId('identity-remove').click();
  await page.getByTestId('identity-remove-dialog-confirm').click();
  await expect(narrowed).toHaveCount(0);
  const remaining = await user.api.get<Wire.IdentityView[]>('/api/identities');
  expect(remaining.status).toBe(200);
  expect(remaining.body.map((identity) => identity.name).sort()).toEqual(['default-bot', 'local-bot']);
});

for (const [route, control] of [['roles', 'roles-new-name'], ['identities', 'identity-add']] as const) {
  test(`cold link to ${route} respects the enabled project-access flag`, async ({ browser, user, baseURL }) => {
    const { cookies } = await user.context.storageState();
    for (let attempt = 0; attempt < 8; attempt++) {
      const context = await browser.newContext({ baseURL });
      try {
        await context.addCookies(cookies);
        const page = await context.newPage();
        const flags = page.waitForResponse('**/api/flags');
        await page.goto(`/settings/${route}`);
        const response = await flags;
        expect(response.status()).toBe(200);
        expect((await response.json()).flags['project-access']).toBe(true);
        await expect(page.getByTestId(control)).toBeVisible();
        expect(new URL(page.url()).pathname).toBe(`/settings/${route}`);
      } finally {
        await context.close();
      }
    }
  });
}
