import { expect, test, type Wire } from '../../../harness/fixtures';
import { accepting, conversations, define, ended, made, proposal, raise, restsAt, SERVING, until } from './sentinel-world';

test.use({ isolation: 'fresh-tenant', ...SERVING });

test.describe('on a clock the test moves', () => {
  test.use({ isolation: 'fresh-hub', clockMode: 'controlled' });
  test.setTimeout(180_000);

  test('a runner lost after an accept keeps nothing: the act stands and another runner goes on', async ({ api, clock, people, bearer, runnerHosts }) => {
    const person = await people.create({ role: 'admin' });
    const name = await define(person, 'watched', [
      ...accepting('First'),
      { stall: 'forever', when: { '{{proposal.title}}': 'First' } },
      { say: 'Done.' },
    ]);
    const first = await raise(api, 'First');
    await clock.advance(1);
    const second = await raise(api, 'Second');
    const lost = await runnerHosts.create();
    await until(lost, api, name, (found) => found.length === 1 && (found[0]!.wakes![0]!.acts ?? []).length > 0);
    await lost.kill();

    const other = 'runner-local-1';
    const next = await runnerHosts.create({ runnerConfig: { runner: [{ name: other, sentinels: [{ serves: 'tenant' }] }] } });
    // The seat is still the lost runner's, so nobody else is given it.
    await next.step();
    expect(await conversations(api, name)).toHaveLength(1);
    await clock.advance(121);
    const [gone, went] = await until(next, api, name, ended(2));
    expect(gone).toMatchObject({ end_cause: 'runner-lost', maybe_incomplete: true, wakes: [{ outcome: 'runner-lost', subject: { id: first } }] });
    expect(went).toMatchObject({ end_cause: 'queue-empty', runner: { name: other }, wakes: [{ outcome: 'finished', subject: { id: second } }] });
    expect((await proposal(api, first)).closure?.closure).toBe('accepted');

    await lost.restart();
    await expect.poll(async () => { await lost.step(); return lost.log(); }).toContain('sentinel seat was already taken back');
    const back = await bearer(lost.hubTokens().runners['runner-local']!);
    const renewed = await back.post(`/api/fleet/sentinels/conversations/${gone!.conversation_id}/renewals`, { data: { version: 1 } });
    expect(renewed.status).toBe(409);
    await restsAt(lost, api, name, 2);
  });

  test('events wait through an expired sign-in and all run once it is renewed', async ({ api, clock, people, runnerHost }) => {
    const person = await people.create({ role: 'admin' });
    const name = await define(person, 'patient', [{ say: 'Done.' }]);
    runnerHost.expireSignIn();
    const raised: string[] = [];
    for (let n = 1; n <= 5; n++) {
      raised.push(await raise(api, `Proposal ${n}`));
      await clock.advance(1);
    }

    await until(runnerHost, api, name, ended(1), { clock });
    await clock.advance(61);
    const failed = await until(runnerHost, api, name, ended(2), { clock });
    // Neither started an event: each was given back to the head of the queue.
    for (const each of failed) expect(each).toMatchObject({ end_cause: 'start-failed', wakes: [] });

    runnerHost.renewSignIn();
    await clock.advance(121);
    const ran = (await until(runnerHost, api, name, ended(7), { clock })).slice(2);
    expect(ran.map((each) => each.end_cause)).toEqual([...Array(4).fill('rotated'), 'queue-empty']);
    expect(ran.map((each) => each.wakes!.map((wake) => [wake.subject!.id, wake.outcome]))).toEqual(raised.map((id) => [[id, 'finished']]));
    await restsAt(runnerHost, api, name, 7);
  });
});

test('an event that stalls is stopped at its limit and the next one starts', async ({ api, people, runnerHost }) => {
  // The shortest limit a definition takes is a minute of the host's own time.
  test.setTimeout(180_000);
  const person = await people.create({ role: 'admin' });
  const name = await define(person, 'slow', [
    { say: 'Looking.' },
    { stall: 'forever', when: { '{{wake.waiting_behind_it}}': '1' } },
  ], { limit: '1m' });
  const stalled = await raise(api, 'Stalls');
  const next = await raise(api, 'Follows');

  const found = await until(runnerHost, api, name, ended(2), { timeout: 120_000 });
  expect(found[0]).toMatchObject({ end_cause: 'time-limit', wakes: [{ outcome: 'time-limit', subject: { id: stalled } }] });
  expect(found[1]).toMatchObject({ end_cause: 'queue-empty', wakes: [{ outcome: 'finished', subject: { id: next } }] });
  const [wake] = found[0]!.wakes!;
  expect(Date.parse(wake!.closed_at!) - Date.parse(wake!.started_at!)).toBeGreaterThanOrEqual(60_000);
  await restsAt(runnerHost, api, name, 2);
});

test('a session that reports a shell never starts', async ({ api, people, runnerHost }) => {
  const person = await people.create({ role: 'admin' });
  const name = await define(person, 'armed', [{ report_tool: 'Bash' }, ...accepting('Tempting')]);
  const raised = await raise(api, 'Tempting');
  const [only] = await until(runnerHost, api, name, ended(1));
  expect(only).toMatchObject({ end_cause: 'start-failed', wakes: [] });
  expect(runnerHost.log()).toContain('sentinel session launched');
  expect(runnerHost.log()).not.toContain('sentinel wake started');
  const { seats } = await made<Wire.SentinelView>(api.get(`/api/sentinels/${name}`));
  expect(seats).toMatchObject([{ queued: 1, queue: [{ subject: { id: raised } }] }]);
  expect((await proposal(api, raised)).closure).toBeNull();
});
