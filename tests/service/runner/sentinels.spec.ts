import { expect, runnerTest as test } from '../../harness/fixtures';

// A runner that binds no workspace and serves no project: it can work no chunk, and runs sentinels all the same.
test.use({
  runnerStarted: false,
  runnerSentinels: true,
  runnerConfig: { workspace: [], runner: [{ name: 'runner-local', projects: [], sentinels: [{ serves: 'tenant' }] }] },
});

test('a runner with no workspace runs a sentinel', async ({ mockHub, runnerHost }) => {
  await mockHub.levers.arm('fleet_flags', { payload: { sentinels: true } });
  await runnerHost.restart();
  const instructions = '<behavior-script>\n[{"say": "Saw {{wake.summary}}."}]\n</behavior-script>';
  const { sentinel_id } = (await mockHub.seed.sentinel({ name: 'lone', instructions, wakes: [{ summary: 'one' }, { summary: 'two' }] })).body;
  await expect.poll(async () => {
    expect((await runnerHost.step()).outcome).toBe('completed');
    const { wakes, conversations } = (await mockHub.seed.readSentinel(sentinel_id)).body;
    return { wakes: wakes.map((wake) => wake.outcome), ran: conversations.map((each) => [each.cause, each.turns.map(({ turn }) => turn.text).filter((text) => text?.startsWith('Saw'))]) };
  }, { timeout: 25_000 }).toEqual({ wakes: ['finished', 'finished'], ran: [['queue-empty', ['Saw one.', 'Saw two.']]] });
  expect((await runnerHost.runners['runner-local']!.status()).body.sentinels_refused).toBeNull();
});
