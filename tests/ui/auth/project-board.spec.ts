import { expect, test } from '../../harness/fixtures';

test.use({ isolation: 'fresh-hub', userRole: 'admin', hubConfig: { flags: { 'project-access': true } } });

test('a winter contributor sees only winter moves and a missing blizzard chunk', async ({
  api, forge, repository, idp, page, user, wideViewport,
}) => {
  const repo = await repository();
  const createProject = async (slug: string) => {
    const created = await api.post('/api/projects', { data: { slug, name: slug } });
    expect(created.status).toBe(201);
    for (const kind of ['source-links', 'repository-links']) {
      expect((await api.put(`/api/projects/${slug}/${kind}/${repo.name}`)).ok).toBe(true);
    }
  };
  await createProject('winter');
  await createProject('blizzard');
  const ingest = async (project: string, title: string) => {
    const filed = await forge.createIssue(`${repo.owner}/${repo.name}`, { title });
    const created = await api.post('/api/chunks', { data: { project, tokens: [`${repo.tokenPrefix}:${filed.number}`] } });
    expect(created.status).toBe(201);
    return created.body.chunk_id as string;
  };
  const first = await ingest('winter', 'First winter task');
  const second = await ingest('winter', 'Second winter task');
  const hidden = await ingest('blizzard', 'Private blizzard task');
  const promote = async (id: string) => {
    expect((await api.post(`/api/chunks/${id}/promote`)).status).toBe(202);
    await expect.poll(async () => (await api.get(`/api/chunks/${id}`)).body.status).toBe('ready');
  };
  await promote(first);
  await promote(second);

  const email = 'winter-only@blizzard.test';
  await page.setViewportSize(wideViewport);
  await page.context().addCookies((await user.context.storageState()).cookies);
  await page.goto('/settings/members');
  await page.getByTestId('members-invite-email').fill(email);
  await page.getByTestId('members-invite-area').click();
  await page.getByRole('option', { name: 'winter', exact: true }).click();
  await page.getByTestId('members-invite-role').click();
  await page.getByRole('option', { name: 'contributor', exact: true }).click();
  await page.getByTestId('members-invite').click();
  const link = await page.getByTestId('members-invite-link').innerText();
  await page.context().clearCookies();
  await idp.profile(email);
  await page.goto(new URL(link).pathname);

  // Observe the board's own streaming fetch, including queue notifications that carry no chunk id.
  const network = await page.context().newCDPSession(page);
  await network.send('Network.enable');
  let streamId: string | undefined;
  let frames = '';
  network.on('Network.responseReceived', ({ requestId, response }) => {
    if (new URL(response.url).pathname === '/api/events/stream') streamId = requestId;
  });
  network.on('Network.dataReceived', ({ requestId, data }) => {
    if (requestId === streamId && data) frames += Buffer.from(data, 'base64').toString();
  });
  await page.getByTestId('login-provider-stub').click();
  const ready = page.locator('[data-col="ready"]').getByTestId('chunk-card');
  const order = () => ready.evaluateAll((cards) => cards.map((card) => card.getAttribute('data-chunk')));
  await expect.poll(order).toEqual([first, second]);
  await expect.poll(() => streamId).toBeDefined();
  await network.send('Network.streamResourceContent', { requestId: streamId! });

  // The later winter move is the barrier: its notification and rendered order must both arrive on this page.
  await promote(hidden);
  const moved = await api.post('/api/queue/placement', {
    data: { chunk_id: second, placement: { kind: 'gap', after_chunk_id: null, before_chunk_id: first } },
  });
  expect(moved.status).toBe(200);
  await expect.poll(order).toEqual([second, first]);
  await expect.poll(() => frames).toMatch(/event:\s*queue-changed/);
  expect(frames.match(/event:\s*queue-changed/g)).toHaveLength(1);
  expect(frames).not.toContain(hidden);
  await expect(page.locator(`[data-chunk="${hidden}"]`)).toHaveCount(0);

  await page.goto(`/board/chunk/${hidden}`);
  // The detail query exhausts the three default retries (1 + 2 + 4 seconds) before rendering a missing chunk.
  await expect(page.getByTestId('chunk-not-found')).toContainText('NOTHING FOUND', { timeout: 15_000 });
  await expect(page.getByText('Private blizzard task')).toHaveCount(0);
});
