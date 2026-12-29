import { expect, type RunnerHost, test } from '../../../harness/fixtures';

const stub = {
  name: 'stub', type: 'oidc', display_name: 'Stub', issuer: '${idp}',
  client_id: 'blizzard-tests', client_secret_env: 'BLIZZARD_TEST_IDP_SECRET', emails_authoritative: true,
};
const second = { ...stub, name: 'oidc-b', display_name: 'Stub B' };

// Provider configuration and key rotation are hub-wide, and the runner declares its public origin before its first pass.
test.use({ isolation: 'fresh-hub', runnerStarted: false });

// Booted once the test has made its people, so no hub call that mutates waits across the boot on an idle connection.
// The first boot publishes the host's URL; the restart pinned to it declares that URL as its public origin before
// any pass reaches the hub.
async function boot(runnerHost: RunnerHost): Promise<void> {
  await runnerHost.restart();
  await runnerHost.stop();
  await runnerHost.reconfigure({ public_url: runnerHost.url });
  await runnerHost.restart();
}

test.describe('Project access', () => {
  test.use({ userRole: 'admin', hubConfig: { flags: { 'project-access': true } } });

  test('A project contributor works at the hub, cannot sign in to the runner and loses the stream on revocation', async ({
    api, events, federation, issue, people, project, runnerHost, user,
  }) => {
    const member = await people.create({ role: 'contributor' });
    const grants = `/api/members/${member.userId}/grants`;
    const local = `${grants}/${project.slug}`;
    const [grant] = (await member.api.get('/api/me')).body.grants as { role: { role_id: string } }[];
    expect((await api.put(local, { data: { role_id: grant!.role.role_id } })).status).toBe(200);
    expect((await api.delete(`${grants}/tenant`)).status).toBe(204);
    expect((await member.api.get('/api/me')).body.grants).toEqual([
      expect.objectContaining({ area: { kind: 'project', project_id: project.id } }),
    ]);

    await boot(runnerHost);
    const allowed = await federation.begin(runnerHost.url);
    expect((await allowed.authorize(user)).delivered?.state).toBe(allowed.state);
    const refused = await federation.begin(runnerHost.url);
    expect(await refused.authorize(member)).toMatchObject({ status: 400, delivered: undefined });

    const { chunk } = await issue('Project contribution');
    const stream = await events.open({ as: member, reconnect: false });
    const control = await events.open({ as: user, reconnect: false });
    expect((await member.api.post(`/api/chunks/${chunk.chunk_id}/promote`)).status).toBe(202);
    await stream.waitFor(frame => frame.event === 'chunk-changed'
      && frame.data.chunk_id === chunk.chunk_id && frame.data.status === 'ready');
    expect(stream.ended).toBe(false);
    expect((await api.delete(local)).status).toBe(204);
    await stream.waitForEnd({ timeout: 5_000 });
    expect((await user.api.post(`/api/chunks/${chunk.chunk_id}/demote`)).status).toBe(202);
    await control.waitFor(frame => frame.event === 'chunk-changed'
      && frame.data.chunk_id === chunk.chunk_id && frame.data.prev_status === 'ready' && frame.data.status === 'not_ready');
  });
});

test('test_the_wire_leg_ends_in_an_unlocked_runner_route', async ({ federation, runnerHost, user }) => {
  await boot(runnerHost);
  const bounce = await federation.begin(runnerHost.url);
  expect([302, 307]).toContain(await bounce.get('/'));

  const authorized = await bounce.authorize(user);
  expect(authorized.status).toBe(200);
  expect(authorized.delivered?.state).toBe(bounce.state);

  const completed = await bounce.complete(authorized.delivered!);
  expect(completed.status).toBe(303);
  expect(completed.session).toBe(true);
  expect(await bounce.get('/')).toBe(200);
});

test('test_key_rotation_is_picked_up_by_a_live_runner_with_no_restart', async ({ federation, runnerHost, user, api }) => {
  await boot(runnerHost);
  const pid = runnerHost.pid;

  const first = await federation.begin(runnerHost.url);
  const before = (await first.authorize(user)).delivered;
  expect((await first.complete(before!)).status).toBe(303);

  // A read first, so the connection the rotation rides is live after the bounce.
  expect((await api.get('/api/me')).status).toBe(200);
  expect((await api.post('/api/auth/rotate-signing-key')).status).toBe(204);

  // A bounce minted under the rotated key: the live runner's key refetch on a miss must accept it.
  const second = await federation.begin(runnerHost.url);
  const after = (await second.authorize(user)).delivered;
  expect(after?.keyId).not.toBe(before?.keyId);
  const completed = await second.complete(after!);
  expect(completed.status).toBe(303);
  expect(completed.session).toBe(true);
  expect(runnerHost.pid).toBe(pid);
});

test.describe('with two providers', () => {
  test.use({ hubConfig: { auth: { oauth: { provider: [stub, second] } } } });

  test('test_a_two_provider_bounce_resumes_through_the_login_chooser', async ({ federation, runnerHost, people }) => {
    const joined = await people.create({ provider: 'oidc-b' });
    await boot(runnerHost);
    const bounce = await federation.begin(runnerHost.url);

    const chooser = await bounce.authorize();
    expect([302, 307]).toContain(chooser.status);
    expect(chooser.location).toMatch(/^\/login\?return_to=/);
    expect(chooser.pending?.state).toBe(bounce.state);
    expect(chooser.pending?.client).toBeTruthy();

    const delivered = await bounce.resume(joined.email, 'oidc-b');
    expect(delivered.state).toBe(bounce.state);
    const completed = await bounce.complete(delivered);
    expect(completed.status).toBe(303);
    expect(completed.session).toBe(true);
  });
});
