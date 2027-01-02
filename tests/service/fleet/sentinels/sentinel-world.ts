import { expect, type Person, type RunnerHost, type test, type Wire } from '../../../harness/fixtures';

type World = Parameters<Parameters<typeof test>[2]>[0];
type Api = World['api'];

/** One step a mock session plays; `{{…}}` in its texts reads the event or an earlier command's output. */
export type Step = { when?: Record<string, string> } & (
  | { say: string }
  | { winter: string[]; as?: string }
  | { stall: 'forever' }
  | { report_tool: string }
);

/** The host of a runner that serves every sentinel. None of them takes one of its agents. */
export const SERVING = {
  runnerSentinels: true,
  runnerConfig: { runner: [{ name: 'runner-local', sentinels: [{ serves: 'tenant' }, { serves: 'all-projects' }] }] },
};

/** A call the scenario needs to have worked, and its body. */
export async function made<T = Record<string, string>>(call: Promise<{ ok: boolean; status: number; body: unknown }>): Promise<T> {
  const answer = await call;
  expect(answer.ok, `${answer.status}: ${JSON.stringify(answer.body)}`).toBe(true);
  return answer.body as T;
}

/** Accepts the proposal the session was woken by, when its title is `title`. */
export const accepting = (title: string): Step[] => [
  { winter: ['garden-proposal', 'get', '{{wake.subject.id}}', '--json'], as: 'proposal' },
  { winter: ['garden-proposal', 'accept', '{{wake.subject.id}}', '--reason', 'Worth doing.', '--json'], when: { '{{proposal.title}}': title } },
];

/** A sentinel `person` answers for, woken by each proposal raised where its identity reaches. Gives its name. */
export async function define(
  person: Person,
  name: string,
  steps: Step[],
  { verbs = ['fleet:view', 'garden:triage'], project, limit }: { verbs?: string[]; project?: string; limit?: string } = {},
): Promise<string> {
  const { role_id } = await made(person.api.post('/api/roles', { data: { name: `${name}-role`, verbs } }));
  const area = project === undefined ? { kind: 'tenant' } : { kind: 'project', project_id: project };
  await made(person.api.post('/api/identities', { data: { name: `${name}-identity`, role_id, area } }));
  await made(person.api.put('/api/sentinels', { data: {
    name, lifetime_scope: project === undefined ? 'tenant' : 'project', acts_as: `${name}-identity`, wake: ['garden.proposal.raised'],
    session: { model: ['advanced'] }, ...(limit === undefined ? {} : { event_time_limit: limit }),
    instructions: `Look at each proposal.\n\n<behavior-script>\n${JSON.stringify(steps, null, 2)}\n</behavior-script>`,
  } }));
  return name;
}

export async function raise(api: Api, title: string, project?: string): Promise<string> {
  const route = project === undefined ? '/api/garden-proposals' : `/api/projects/${project}/garden-proposals`;
  return (await made(api.post(route, { data: { class: 'tidy', title, body: `${title}, in full.` } }))).proposal_id!;
}

export async function proposal(api: Api, id: string): Promise<Wire.GardenProposalView> {
  return made(api.get(`/api/garden-proposals/${id}`));
}

/** The sentinel's conversations, oldest first. */
export async function conversations(api: Api, name: string): Promise<Wire.ConversationView[]> {
  const found = await made<Wire.ConversationView[]>(api.get(`/api/sentinels/${name}/conversations`));
  return found.sort((a, b) => a.opened_at.localeCompare(b.opened_at));
}

/** What was said in a conversation and what its commands answered, as one text. */
export async function said(api: Api, conversation: Wire.ConversationView): Promise<string> {
  const { turns } = await made<Wire.ConversationReadView>(api.get(`/api/sentinels/conversations/${conversation.conversation_id}`));
  return turns.map(({ turn }) => [turn?.text, turn?.tool?.output].join('\n')).join('\n');
}

/**
 * Steps the host until the sentinel's conversations are as wanted. On a controlled clock, `clock` moves a second each
 * pass, so no two conversations open at one instant.
 */
export async function until(
  host: RunnerHost, api: Api, name: string, wanted: (found: Wire.ConversationView[]) => boolean,
  { timeout = 30_000, clock }: { timeout?: number; clock?: World['clock'] } = {},
): Promise<Wire.ConversationView[]> {
  let found: Wire.ConversationView[] = [];
  await expect.poll(async () => {
    await clock?.advance(1);
    await host.step();
    found = await conversations(api, name);
    return wanted(found) || JSON.stringify(found.map(({ end_cause, wakes }) => ({ end_cause, wakes: wakes.map((wake) => wake.outcome) })));
  }, { timeout }).toBe(true);
  return found;
}

export const ended = (count: number) => (found: Wire.ConversationView[]): boolean =>
  found.length === count && found.every((each) => each.ended_at !== null);

/** Steps the host some more and expects it to take nothing. */
export async function restsAt(host: RunnerHost, api: Api, name: string, count: number): Promise<void> {
  for (let pass = 0; pass < 3; pass++) expect((await host.step()).outcome).toBe('completed');
  expect(await conversations(api, name)).toHaveLength(count);
  const { seats } = await made<Wire.SentinelView>(api.get(`/api/sentinels/${name}`));
  expect((seats ?? []).map((seat) => seat.queued ?? 0).filter((queued) => queued > 0)).toEqual([]);
}
