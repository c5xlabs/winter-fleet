import { expect, test } from '../../../harness/fixtures';
import { loginThroughCli } from '../../../harness/login';

test.use({ isolation: 'fresh-tenant', userRole: 'admin' });

test('Removing a member hands their unfinished chunk to the named administrator', async ({ fleetCli, testHub, tenant, issue, people, user }) => {
  const hub = testHub.coordinates;
  const departing = await people.create({ role: 'admin' });
  const filed = await issue('Transfer this unfinished chunk');
  await loginThroughCli({
    hub, person: user, env: {},
    run: (args, _env, prompt) => fleetCli('winter', 'hub', [...args.slice(1), '--hub-url', hub.url], undefined, prompt),
  });
  const run = async (...args: string[]) => {
    const result = await fleetCli('winter', 'hub', [...args, '--hub-url', hub.url, '--tenant', tenant.id, '--json']);
    expect(result.code, result.stderr).toBe(0);
    return JSON.parse(result.stdout);
  };
  const chunk = () => run('chunk', 'get', filed.chunk.chunk_id);
  const original = (await chunk()).accountable.user_id;
  expect(await run('handover', original, departing.userId)).toMatchObject({ chunks: 1 });
  expect(await run('member', 'work', departing.userId)).toEqual({ chunks: 1, cadences: 0 });
  expect((await chunk()).accountable.user_id).toBe(departing.userId);
  await run('member', 'revoke', departing.userId, '--hand-to', user.userId);
  expect(await run('member', 'list')).not.toContainEqual(expect.objectContaining({ user_id: departing.userId }));
  expect((await chunk()).accountable.user_id).toBe(user.userId);
});
