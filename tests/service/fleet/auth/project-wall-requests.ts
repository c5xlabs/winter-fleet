// The request the wall's walk sends each route the hub declares. A route the hub gains fails the walk until it has an
// entry here.

/**
 * One request. `{name}` in a query or a body, and each path parameter, takes the record of that name a `Records` holds.
 * A request that names a record is sent three times: naming the person's own, the other project's, and one never minted;
 * one that names several is sent again with each of them alone swapped. An `also_` name holds the same record as the one
 * it is named for, so that a request can name two of a kind.
 * A write is sent for the person's own only where `own` says so, so a walk leaves the store as it found it.
 */
export interface Ask {
  query?: Record<string, string>;
  body?: unknown;
  headers?: Record<string, string>;
  /** The record a path parameter takes when it is not the one of its own name. */
  ids?: Record<string, string>;
  /** What naming the person's own records, or none, answers: `200` for a read and a refusal for a write, unless given. */
  own?: number;
  /** The person's own records alone are named: the refusal is the one their own record earns. */
  only?: 'own';
  /** A record it names that is the tenant's, which the person may name beside their own project: any member can be granted it. */
  tenants?: string;
  /** Asked in a second session of the person's, which it ends. */
  spare?: true;
  /** The answer holds nothing of any project, so the tenant's admin is shown nothing of the other one in it either. */
  blank?: true;
  /** What differs between any two answers: a random part of a sign-in. */
  varies?: RegExp;
}

/** The live stream, which the test holds open across the other project's work rather than asking once. */
export const STREAM = 'GET /api/events/stream';

const SPAN = { since: '{since}', until: '{until}' };
/** A read of the tenant's own records, which a grant in one project does not reach. */
const TENANTS: Ask = { own: 403 };
const HUBS: Ask = { own: 403 };
/** A runner's route, which takes a runner's token and no session. */
const RUNNERS: Ask = { own: 401 };
const BLANK: Ask = { blank: true };
/** A route behind a flag that is off. */
const DARK: Ask = { own: 404 };
const EXIT = { body: { finding_ids: ['{finding_id}'], note: 'n' } };
const RUN = { ids: { chunk_id: 'run' } };
const HUB_ITEM = { ids: { source: 'hub' } };
const ICON = { media_type: 'image/png', data: 'iVBORw0KGgo=' };
const CHECK = { slug: 'extra', command: 'make extra' };
const FIRST = { headers: { 'If-Match': '1' } };
const PAIR = { body: { finding_ids: ['{finding_id}', '{superseded}'], note: 'n' } };
const EXITS = [EXIT, PAIR];
const LISTED = { body: { chunk_ids: ['{ready}'] } };
const RESTING = { body: { chunk_ids: ['{resting}'] } };
const GRAPH = { definition_yaml: '{"name":"mine","entry":"a","nodes":{}}' };
const RETIRED = { query: { include_retired: 'true' } };
/** A sentinel by its id and by its name: a project's own, and the one whose identity reaches the whole tenant. */
const sentinels = (ask: Ask): Ask[] =>
  ['sentinel', 'sentinel_name', 'wide', 'wide_name'].map((sentinel) => ({ ...ask, ids: { sentinel } }));
/** A runner's call about a wake it holds. */
const HELD: Ask = { ids: { wake_id: 'wake' } };
const DEFINITION = {
  name: '{sentinel_name}', lifetime_scope: 'project', acts_as: '{keeper_name}', wake: ['garden.proposal.raised'],
  session: { model: ['advanced'] }, instructions: 'Watch.',
};
const LEASED = { route_token: 'rt', epoch: 1 };

const checks = (owner: string): Record<string, Ask> => ({
  [`GET ${owner}/checks`]: {},
  [`POST ${owner}/checks`]: { body: CHECK, ...FIRST },
  [`PUT ${owner}/checks/{slug}`]: { body: { slug: '{check}', command: 'make other' }, ids: { slug: 'check' }, ...FIRST },
  [`DELETE ${owner}/checks/{slug}`]: { ids: { slug: 'check' }, ...FIRST },
});

const placements = (chunk: string): Ask[] => [
  { kind: 'front' },
  { kind: 'after', anchor_chunk_id: `{also_${chunk}}` },
  { kind: 'before', anchor_chunk_id: `{also_${chunk}}` },
].map((placement) => ({ body: { chunk_id: `{${chunk}}`, placement } }));

export const REQUESTS: Record<string, Ask | Ask[]> = {
  // Sign-in, and what is public
  'GET /api/health': BLANK,
  'GET /api/ready': BLANK,
  'GET /api/flags': BLANK,
  'GET /api/me': BLANK,
  'GET /api/verbs': BLANK,
  'GET /api/auth/providers': BLANK,
  'GET /api/auth/jwks.json': BLANK,
  'GET /api/auth/authorize': { query: { client: '{runner_id}', redirect_uri: 'http://127.0.0.1:1/callback', state: 's' }, own: 400 },
  'GET /api/auth/{name}/authorize': { ids: { name: 'provider' }, own: 307, varies: /state=[^&"]+|nonce=[^&"]+|code_challenge=[^&"]+/g },
  'GET /api/auth/{name}/callback': { ids: { name: 'provider' }, query: { code: 'c', state: 's' }, own: 400 },
  'POST /api/auth/logout': { spare: true, own: 204 },
  'POST /api/auth/cli/token': { body: { code: 'c', code_verifier: 'v', redirect_uri: 'http://127.0.0.1:1/' } },
  'POST /api/auth/device/code': { body: {} },
  'POST /api/auth/device/token': { body: {} },
  'POST /api/auth/device/lookups': { body: { user_code: 'AAAA-AAAA' } },
  'POST /api/auth/device/requests/{request_id}/approval': { ids: { request_id: 'chunk_id' }, body: { grant: { kind: 'session' } } },
  'POST /api/auth/device/requests/{request_id}/denial': { ids: { request_id: 'chunk_id' } },
  'POST /api/auth/rotate-signing-key': {},

  // Events and activity
  'GET /api/events': [{}, { query: { chunk_id: '{chunk_id}' } }, { query: { actor: 'agents' }, blank: true }],
  'GET /api/events/actors': BLANK,
  'GET /api/activity': { query: { since: '{since}' } },

  // Chunks and their order
  'GET /api/chunks': [{}, { query: { awaiting_person: 'true' }, blank: true }],
  'POST /api/chunks': [{ body: { tokens: ['{source}:1'] } }, { body: { tokens: ['{held}'] }, only: 'own', own: 409 }],
  'GET /api/chunk-counts': [{}, { query: { done_since: '{since}' } }],
  'GET /api/chunks/{chunk_id}': [{}, RUN, { ids: { chunk_id: 'resting' } }, { ids: { chunk_id: 'asking' } }, { ids: { chunk_id: 'gated' } }],
  'PATCH /api/chunks/{chunk_id}': { body: {} },
  'DELETE /api/chunks/{chunk_id}': [{ body: {} }, { ids: { chunk_id: 'needed' }, body: {}, only: 'own', own: 409 }],
  'GET /api/chunks/{chunk_id}/acts': [{}, { ids: { chunk_id: 'resting' } }],
  'GET /api/chunks/{chunk_id}/close-diagnostic': {},
  'POST /api/chunks/{chunk_id}/complete': { body: {} },
  'POST /api/chunks/{chunk_id}/demote': {},
  'POST /api/chunks/{chunk_id}/dependencies': [{ body: { prerequisite_chunk_id: '{ready}' } }, { ids: { chunk_id: 'resting' }, body: { prerequisite_chunk_id: '{ready}' } }],
  'POST /api/chunks/{chunk_id}/dependencies/release': [{ body: { prerequisite_chunk_id: '{ready}' } }, { ids: { chunk_id: 'resting' }, body: { prerequisite_chunk_id: '{also_resting}' } }],
  'POST /api/chunks/{chunk_id}/detach': {},
  'GET /api/chunks/{chunk_id}/flow-submissions': {},
  'GET /api/chunks/{chunk_id}/flow-submissions/{submission_id}/turns': {},
  'POST /api/chunks/{chunk_id}/group': [{ body: { merge_chunk_ids: ['{ready}'] } }, { ids: { chunk_id: 'ready' }, body: { merge_chunk_ids: ['{also_ready}'] } }],
  'GET /api/chunks/{chunk_id}/landing-facts': {},
  'POST /api/chunks/{chunk_id}/pause': { body: {} },
  'GET /api/chunks/{chunk_id}/pm-items': {},
  'POST /api/chunks/{chunk_id}/promote': {},
  'POST /api/chunks/{chunk_id}/requeues': {},
  'POST /api/chunks/{chunk_id}/restart': { body: {} },
  'POST /api/chunks/{chunk_id}/resume': { body: {} },
  'POST /api/chunks/{chunk_id}/stop': { body: {} },
  'GET /api/chunks/{chunk_id}/transcripts': {},
  'GET /api/chunks/{chunk_id}/transcripts/{segment_id}': {},
  'GET /api/chunks/{chunk_id}/work-items': {},
  'GET /api/work-items': { query: { chunk_id: '{chunk_id}' } },
  'GET /api/queue': {},
  'PUT /api/queue': [{ ...LISTED, own: 200 }, { body: { chunk_ids: ['{ready}', '{also_ready}'] } }],
  'POST /api/queue/position': [{ body: { chunk_id: '{ready}', after_chunk_id: null } }, { body: { chunk_id: '{ready}', after_chunk_id: '{also_ready}' } }],
  'POST /api/queue/placement': placements('ready'),
  'GET /api/backlog': {},
  'PUT /api/backlog': [{ ...RESTING, own: 200 }, { body: { chunk_ids: ['{resting}', '{also_resting}'] } }],
  'POST /api/backlog/position': [{ body: { chunk_id: '{resting}', after_chunk_id: null } }, { body: { chunk_id: '{resting}', after_chunk_id: '{also_resting}' } }],
  'POST /api/backlog/placement': placements('resting'),
  'GET /api/flows': [{}, { query: { active: 'true' } }],
  'GET /api/flows/{flow_id}': {},
  'GET /api/flows/{flow_id}/record': {},
  'GET /api/decisions': {},
  'POST /api/decisions/{decision_id}/resolutions': { body: { choice: 'approve' } },
  'GET /api/questions': {},
  'POST /api/questions': {
    body: { question_id: 'qn_asked', chunk_id: '{chunk_id}', runner_id: '{runner_id}', epoch: 1, question: 'q', asked_at: '{since}' },
  },
  'POST /api/questions/{question_id}/answers': { body: { answer: 'a' } },

  // The garden
  'GET /api/findings': [{}, { query: { include_gone: 'true' } }, { query: { scope: '{scope}' } }, { query: { routine: '{routine_slug}' } }],
  'GET /api/findings/classes': {},
  'GET /api/findings/{finding_id}': [{}, { ids: { finding_id: 'superseded' } }],
  'POST /api/findings/confirm-gone': EXITS,
  'POST /api/findings/not-a-finding': EXITS,
  'POST /api/findings/reopen': EXITS,
  'POST /api/findings/resolve': EXITS,
  'POST /api/findings/wont-fix': EXITS,
  'POST /api/findings/supersede': { body: { ...EXIT.body, superseded_by: '{superseded}' } },
  'GET /api/garden-proposals': {},
  'POST /api/garden-proposals': { body: { class: 'c', title: 't', body: 'b', findings: ['{finding_id}'] } },
  'GET /api/garden-proposals/{proposal_id}': {},
  'PATCH /api/garden-proposals/{proposal_id}': { body: {} },
  'POST /api/garden-proposals/{proposal_id}/accept': { body: {} },
  'POST /api/garden-proposals/{proposal_id}/attach': [{ body: { findings: [] } }, { body: { findings: ['{superseded}'] } }],
  'POST /api/garden-proposals/{proposal_id}/detach': [{ body: { findings: [] } }, { body: { findings: ['{superseded}'] } }],
  'POST /api/garden-proposals/{proposal_id}/pass': { body: { reason: 'r' } },
  'GET /api/runs': { query: SPAN },
  'GET /api/runs/{chunk_id}': RUN,
  'GET /api/scopes': {},
  'POST /api/scopes': { body: { slug: '{scope}' }, only: 'own', own: 201 },
  'GET /api/scopes/{slug}': { ids: { slug: 'scope' } },
  'PATCH /api/scopes/{slug}': { ids: { slug: 'scope' }, body: {} },
  'POST /api/scopes/{slug}/enable': { ids: { slug: 'scope' }, body: {} },
  'POST /api/scopes/{slug}/retire': { ids: { slug: 'scope' }, body: {} },
  'GET /api/scopes/{slug}/routines': { ids: { slug: 'scope' } },
  'GET /api/routines': [{}, RETIRED],
  'POST /api/routines': { body: { slug: 'extra', graph_name: 'nowhere', default_scope_slug: 's' } },
  'GET /api/routines/proposal-counts': { query: SPAN },
  'GET /api/routines/trend': { query: { ...SPAN, routine: '{routine_slug}', introduced_boundary: '{since}' } },
  'GET /api/routines/{routine_id}': {},
  'PATCH /api/routines/{routine_id}': { body: {} },
  'GET /api/routines/{routine_id}/baselines': {},
  'POST /api/routines/{routine_id}/enable': { body: {} },
  'POST /api/routines/{routine_id}/retire': { body: {} },
  'POST /api/routines/{routine_id}/run': { body: {} },
  'GET /api/routines/{routine_id}/scopes': {},
  'PUT /api/routines/{routine_id}/scopes/{scope_slug}': { ids: { scope_slug: 'scope' } },
  'DELETE /api/routines/{routine_id}/scopes/{scope_slug}': { ids: { scope_slug: 'scope' } },
  'GET /api/routines/{routine_id}/sweeps': { query: SPAN },
  'GET /api/cadences': [{}, RETIRED],
  'GET /api/cadences/{cadence_id}': {},
  'PATCH /api/cadences/{cadence_id}': { body: {} },
  'GET /api/cadences/{cadence_id}/errands': {},
  'POST /api/cadences/{cadence_id}/enable': { body: {} },
  'POST /api/cadences/{cadence_id}/retire': { body: {} },

  // Sentinels. A change to one takes a verb held across the tenant, so the person is refused it for their own too.
  'GET /api/sentinels': {},
  'PUT /api/sentinels': [{ body: DEFINITION, own: 403 }, { query: { dry_run: 'true' }, body: DEFINITION, own: 403 }],
  'GET /api/sentinels/{sentinel}': sentinels({}),
  'DELETE /api/sentinels/{sentinel}': sentinels({ own: 403 }),
  'GET /api/sentinels/{sentinel}/definition': sentinels({}),
  'PUT /api/sentinels/{sentinel}/definition': sentinels({ body: DEFINITION, ...FIRST, own: 403 }),
  'POST /api/sentinels/{sentinel}/pause': sentinels({ own: 403 }),
  'POST /api/sentinels/{sentinel}/resume': sentinels({ own: 403 }),
  'POST /api/sentinels/{sentinel}/wakes': [
    ...sentinels({ body: { project: '{project}' }, own: 403 }),
    { body: { again: '{wake}' }, own: 403 },
    { ids: { sentinel: 'wide' }, body: { again: '{wide_wake}' }, own: 403 },
  ],
  'GET /api/sentinels/{sentinel}/conversations': [
    ...sentinels({}), { query: { q: 'watched' } }, { query: { cursor: '{conversation_id}' } },
  ],
  'GET /api/sentinels/{sentinel}/notes': sentinels({ query: { project: '{project}' } }),
  'PUT /api/sentinels/{sentinel}/notes': sentinels({ query: { project: '{project}' }, body: { text: 'mine', revision: 1 }, own: 403 }),
  'GET /api/sentinels/reports': [
    {}, ...['sentinel', 'sentinel_name', 'wide', 'wide_name'].map((name) => ({ query: { sentinel: `{${name}}` } })),
    { query: { about: 'chunk:{chunk_id}' } }, { query: { about: 'proposal:{proposal_id}' } }, { query: { cursor: '{report_id}' } },
  ],
  // Only a sentinel sends one, by its conversation's own token.
  'POST /api/sentinels/reports': { body: { text: 'told', about: { kind: 'chunk', id: '{chunk_id}' } }, own: 401 },
  'GET /api/sentinels/conversations/{conversation_id}': [{}, { query: { from_seq: '1' } }],

  // Analytics, spend and time
  'GET /api/analytics/counts/agent-types': {},
  'GET /api/analytics/counts/files': {},
  'GET /api/analytics/counts/nodes': [{}, { query: { by_name: 'true' } }],
  'GET /api/analytics/counts/skills': {},
  'GET /api/analytics/durations/graphs': {},
  'GET /api/analytics/durations/nodes': {},
  'GET /api/analytics/events': {},
  'GET /api/analytics/events/ndjson': {},
  'GET /api/analytics/outcomes/nodes': {},
  'GET /api/analytics/spend/chunks': {},
  'GET /api/analytics/spend/chunks/ndjson': {},
  'GET /api/analytics/spend/graphs': {},
  'GET /api/analytics/spend/models': {},
  'GET /api/analytics/spend/nodes': {},
  'POST /api/analytics/re-derive': { body: { chunk_id: '{chunk_id}', limit: 1 } },
  'GET /api/spend': { query: SPAN },
  'GET /api/env-timeline': { query: { since: '{since}' }, own: 403 },
  'GET /api/env-timeline/step': { query: { chunk_id: '{chunk_id}' }, own: 403 },
  'GET /api/env-timeline/step/transcript': { query: { chunk_id: '{chunk_id}', node_id: '{node}', epoch: '1' }, own: 403 },

  // Projects, and what each links
  'GET /api/projects': {},
  'POST /api/projects': { body: { slug: 'extra', name: 'Extra' } },
  'GET /api/projects/{project}': [{}, { ids: { project: 'slug' } }],
  'PATCH /api/projects/{project}': [{ body: {} }, { body: { slug: '{taken}' }, only: 'own', own: 409 }],
  ...checks('/api/projects/{project}'),
  ...checks('/api/projects/{project}/repository-links/{repository}'),
  'GET /api/projects/{project}/source-links': {},
  'PUT /api/projects/{project}/source-links/{source}': {},
  'POST /api/projects/{project}/source-links/{source}/retire': {},
  'GET /api/projects/{project}/repository-links': {},
  'PUT /api/projects/{project}/repository-links/{repository}': {},
  'PATCH /api/projects/{project}/repository-links/{repository}': { body: { base_branch: null } },
  'POST /api/projects/{project}/repository-links/{repository}/retire': {},
  'PUT /api/projects/{project}/landing-order': { body: { repositories: ['{repository}'] } },
  'POST /api/projects/{project}/landing-order/position': { body: { repository: '{repository}', unranked: true } },
  'GET /api/projects/{project}/cadences': [{}, RETIRED],
  'POST /api/projects/{project}/cadences': { body: { slug: 'extra', spacing: '1d' } },
  'GET /api/projects/{project}/findings': {},
  'GET /api/projects/{project}/findings/classes': {},
  'GET /api/projects/{project}/garden-proposals': {},
  'POST /api/projects/{project}/garden-proposals': [{ body: { class: 'c', title: 't', body: 'b', findings: [] } }, { body: { class: 'c', title: 't', body: 'b', findings: ['{finding_id}'] } }],
  'GET /api/projects/{project}/routines': [{}, RETIRED],
  'POST /api/projects/{project}/routines': { body: { slug: 'extra', graph_name: 'wall-sweep', default_scope_slug: 's' } },
  'GET /api/projects/{project}/run-as-default-graph': DARK,
  'GET /api/projects/{project}/runs': { query: SPAN },
  'GET /api/projects/{project}/runs/{chunk_id}': RUN,
  'GET /api/projects/{project}/scopes': {},
  'POST /api/projects/{project}/scopes': { body: { slug: 'extra' } },
  'GET /api/projects/{project}/scopes/{slug}': { ids: { slug: 'scope' } },
  'PATCH /api/projects/{project}/scopes/{slug}': { ids: { slug: 'scope' }, body: {} },
  'POST /api/projects/{project}/scopes/{slug}/enable': { ids: { slug: 'scope' }, body: {} },
  'POST /api/projects/{project}/scopes/{slug}/retire': { ids: { slug: 'scope' }, body: {} },
  'GET /api/projects/{project}/scopes/{slug}/routines': { ids: { slug: 'scope' } },
  'GET /api/ingest-run-as-choices': DARK,
  'GET /api/run-as-choices': { query: { project: '{project}' }, own: 404 },

  // Work sources, repositories, and the rest of the tenant's own records
  'GET /api/work-sources': [{}, RETIRED],
  'POST /api/work-sources': { body: { slug: 'extra', provider: 'github', locator: 'blizzard/extra' } },
  'GET /api/work-sources/{source}': {},
  'PATCH /api/work-sources/{source}': { body: {} },
  'POST /api/work-sources/{source}/enable': {},
  'POST /api/work-sources/{source}/retire': {},
  'GET /api/work-sources/{source}/items': [HUB_ITEM, { own: 409 }],
  'POST /api/work-sources/{source}/items': { ...HUB_ITEM, query: { project: '{project}' }, body: { title: 't', body: 'b' } },
  'GET /api/work-sources/{source}/items/{ref}': HUB_ITEM,
  'PATCH /api/work-sources/{source}/items/{ref}': { ...HUB_ITEM, body: {} },
  'DELETE /api/work-sources/{source}/items/{ref}': HUB_ITEM,
  'GET /api/repositories': [{}, RETIRED],
  'POST /api/repositories': { body: { slug: 'extra', owner: 'blizzard', repo: 'extra', base_branch: 'main' } },
  'GET /api/repositories/{repository}': {},
  'PATCH /api/repositories/{repository}': { body: {} },
  'POST /api/repositories/{repository}/enable': {},
  'POST /api/repositories/{repository}/retire': {},
  ...checks('/api/repositories/{repository}'),
  'GET /api/forges': TENANTS,
  'POST /api/forges': { body: { slug: 'extra', kind: 'github', api_base: 'https://extra.example' } },
  'GET /api/forges/{forge}': TENANTS,
  'PATCH /api/forges/{forge}': { body: {} },
  'POST /api/forges/{forge}/enable': {},
  'POST /api/forges/{forge}/retire': {},
  'GET /api/credentials': TENANTS,
  'POST /api/credentials': { body: { slug: 'extra', forge: '{forge}', binding: 'github.token', secret: '{secret}' } },
  'GET /api/credentials/{credential}': TENANTS,
  'PATCH /api/credentials/{credential}': { body: {} },
  'POST /api/credentials/{credential}/checks': { body: {} },
  'POST /api/credentials/{credential}/enable': {},
  'POST /api/credentials/{credential}/retire': {},
  'GET /api/secrets': TENANTS,
  'POST /api/secrets': { body: { name: 'extra', value: 'v' } },
  'GET /api/secrets/{name}': { ids: { name: 'secret' }, own: 403 },
  'PUT /api/secrets/{name}/value': { ids: { name: 'secret' }, body: { value: 'v' } },
  'POST /api/secrets/{name}/enable': { ids: { name: 'secret' } },
  'POST /api/secrets/{name}/retire': { ids: { name: 'secret' } },
  'GET /api/settings': TENANTS,
  'PATCH /api/settings': { body: {} },
  'GET /api/subscriptions': TENANTS,
  'GET /api/urgencies': [{}, { query: { retired: 'true' } }],
  'POST /api/urgencies': { body: { slug: 'extra' } },
  'PUT /api/urgencies/order': { body: { urgencies: ['{urgency}'] } },
  'POST /api/urgencies/order/position': { body: { urgency: '{urgency}', after: null } },
  'GET /api/urgencies/{key}': { ids: { key: 'urgency' } },
  'PATCH /api/urgencies/{key}': { ids: { key: 'urgency' }, body: {} },
  'POST /api/urgencies/{key}/enable': { ids: { key: 'urgency' } },
  'GET /api/urgencies/{key}/icon': { ids: { key: 'urgency' }, blank: true },
  'POST /api/urgencies/{key}/retire': { ids: { key: 'urgency' } },
  'GET /api/graphs': BLANK,
  'POST /api/graphs': { body: GRAPH },
  'POST /api/graphs/sync': {},
  'GET /api/graphs/{graph_id}': { ids: { graph_id: 'graph' }, blank: true },
  'PATCH /api/graphs/{graph_id}': { ids: { graph_id: 'graph' }, body: {} },
  'POST /api/graphs/{graph_id}/enable': { ids: { graph_id: 'graph' } },
  'POST /api/graphs/{graph_id}/follow-latest': { ids: { graph_id: 'graph' }, body: { follow_latest: true } },
  'POST /api/graphs/{graph_id}/retire': { ids: { graph_id: 'graph' } },
  'GET /api/marks/graphs': BLANK,
  'GET /api/marks/icons/{digest}': { ids: { digest: 'icon' }, blank: true },
  'POST /api/sweeps/{name}/passes': { ids: { name: 'sweep' } },

  // The configuration export
  'GET /api/config/export': [{}, { query: { version: '3' } }],
  'GET /api/config/export/complete': {},
  'GET /api/config/export/full': {},
  'POST /api/config/apply': { body: { version: 3, projects: [{ slug: '{slug}', name: 'Extra' }] } },
  'GET /api/config/changes': [{}, { query: { record_kind: 'project', record_key: '{project}' } }],
  'GET /api/config/landing-policies': TENANTS,
  'GET /api/config/schema/{kind}': { ids: { kind: 'document' }, own: 403 },

  // People, roles, identities and keys
  'GET /api/members': {},
  'GET /api/users': {},
  'PUT /api/members/{user_id}': { ids: { user_id: 'member' }, body: { role: 'guest' } },
  'DELETE /api/members/{user_id}': { ids: { user_id: 'member' } },
  'PUT /api/members/{user_id}/grants/{area}': { ids: { user_id: 'member', area: 'project' }, body: { role_id: '{role}' }, tenants: 'member' },
  'DELETE /api/members/{user_id}/grants/{area}': { ids: { user_id: 'member', area: 'project' }, tenants: 'member' },
  'GET /api/members/{user_id}/work': { ids: { user_id: 'member' }, own: 403 },
  'POST /api/users/{user_id}/role': { ids: { user_id: 'member' }, body: { role: 'guest' } },
  'POST /api/handovers': { body: { from_user_id: '{member}', to_user_id: '{also_member}' } },
  'GET /api/invitations': TENANTS,
  'POST /api/invitations': { body: { email: 'extra@blizzard.test', role_id: '{role}', project_id: '{project}' } },
  'PATCH /api/invitations/{invitation_id}': { body: { role_id: '{role}' } },
  'POST /api/invitations/{invitation_id}/revocations': {},
  'GET /api/roles': {},
  'POST /api/roles': { body: { name: 'extra', verbs: ['fleet:view'] } },
  'GET /api/roles/projects': {},
  'GET /api/roles/verbs': BLANK,
  'PATCH /api/roles/{role_id}': { ids: { role_id: 'role' }, body: { name: 'extra' }, ...FIRST },
  'DELETE /api/roles/{role_id}': { ids: { role_id: 'role' } },
  'POST /api/roles/{role_id}/moves': { ids: { role_id: 'role' }, body: { to_role_id: '{role}' } },
  'GET /api/identities': {},
  'POST /api/identities': { body: { name: 'extra', role_id: '{role}', area: { kind: 'project', project_id: '{project}' } } },
  'PATCH /api/identities/{identity_id}': { body: { name: 'extra' } },
  'DELETE /api/identities/{identity_id}': {},
  'GET /api/identity-projects/{project}': {},
  'GET /api/keys': DARK,
  'POST /api/keys': { body: { name: 'extra', acts_as: { kind: 'identity', identity_id: '{identity_id}' } } },
  'GET /api/keys/choices': DARK,
  'GET /api/keys/self': DARK,
  'DELETE /api/keys/{key_id}': {},
  'GET /api/tenant/keys': DARK,

  // Runners and hosts
  'GET /api/runners': TENANTS,
  'POST /api/runners': { body: { name: 'extra' } },
  'GET /api/runners/{runner_id}': TENANTS,
  'POST /api/runners/{runner_id}/enrollments': {},
  'GET /api/runners/{runner_id}/next-claim': TENANTS,
  'POST /api/runners/{runner_id}/pause': { body: {} },
  'POST /api/runners/{runner_id}/reinstate': { body: {} },
  'POST /api/runners/{runner_id}/resume': { body: {} },
  'POST /api/runners/{runner_id}/retire': { body: {} },
  'POST /api/runners/{runner_id}/token-revocations': { body: {} },
  'GET /api/hosts': TENANTS,
  'POST /api/hosts': { body: { name: 'extra' } },
  'GET /api/hosts/{host_id}': TENANTS,
  'POST /api/hosts/{host_id}/adoptions': { body: { runner_ids: ['{runner_id}'] } },
  'POST /api/hosts/{host_id}/enrollments': {},
  'POST /api/hosts/{host_id}/move': { body: { front: true } },
  'POST /api/hosts/{host_id}/releases': { body: { runner_ids: ['{runner_id}'] } },
  'POST /api/hosts/{host_id}/retire': { body: {} },
  'POST /api/hosts/{host_id}/token-revocations': { body: {} },

  // The hub administrator's
  'GET /api/admin/events': HUBS,
  'POST /api/admin/graphs/sync': {},
  'GET /api/admin/hub-admins': HUBS,
  'PUT /api/admin/hub-admins/{user_id}': { ids: { user_id: 'member' } },
  'DELETE /api/admin/hub-admins/{user_id}': { ids: { user_id: 'member' } },
  'GET /api/admin/invariants': HUBS,
  'GET /api/admin/settings': HUBS,
  'PATCH /api/admin/settings': { body: {} },
  'POST /api/admin/settings/apply': { body: {} },
  'GET /api/admin/settings/changes': HUBS,
  'GET /api/admin/settings/export': HUBS,
  'POST /api/admin/sweeps/{name}/passes': { ids: { name: 'sweep' } },
  'GET /api/admin/tenants': HUBS,
  'POST /api/admin/tenants': { body: { name: 'extra' } },
  'PATCH /api/admin/tenants/{tenant_id}': { ids: { tenant_id: 'tenant' }, body: { name: 'extra' } },
  'DELETE /api/admin/tenants/{tenant_id}': { ids: { tenant_id: 'tenant' } },
  'POST /api/admin/tenants/{tenant_id}/carry-over': { ids: { tenant_id: 'tenant' }, body: { user_id: '{member}' } },
  'GET /api/egress/status': HUBS,
  'POST /api/egress/backfill': { body: SPAN },
  'POST /api/egress/reset': { body: { dataset: 'steps', to: '{since}' } },
  'GET /api/traces/status': HUBS,
  'POST /api/traces/replay': { body: SPAN },

  // The fleet's routes, which a person's session does not open
  'GET /api/fleet/identity': RUNNERS,
  'GET /api/fleet/summary': RUNNERS,
  'GET /api/fleet/scopes': RUNNERS,
  'GET /api/fleet/system-artifacts': RUNNERS,
  'GET /api/fleet/system-artifacts/{name}': { ids: { name: 'scope' }, own: 401 },
  'GET /api/fleet/queue/peek': RUNNERS,
  'POST /api/fleet/queue/peek': { body: {} },
  'GET /api/fleet/chunk-statuses': { query: { chunk_id: '{chunk_id}' }, own: 401 },
  'GET /api/fleet/questions/{question_id}': RUNNERS,
  'POST /api/fleet/routes': { body: { chunk_id: '{ready}', workspace_id: 'w', environment_ids: ['e'] } },
  'POST /api/fleet/events': { body: { facts: [] } },
  'POST /api/fleet/transcripts': { body: { records: [] } },
  'POST /api/fleet/sign-ins/confirm': { body: { user_id: '{member}' } },
  'GET /api/fleet/host': RUNNERS,
  'POST /api/fleet/host': { body: {} },
  'POST /api/fleet/host/events': { body: { facts: [] } },
  'PUT /api/fleet/host/mark/icon': { body: ICON },
  'POST /api/fleet/host/runners': { body: { name: 'extra' } },
  'POST /api/fleet/host/runners/{runner_id}/retire': { body: {} },
  'POST /api/fleet/runners': { body: { workspace_id: 'w' } },
  'GET /api/fleet/runners/{runner_id}': RUNNERS,
  'GET /api/fleet/runners/{runner_id}/decisions': RUNNERS,
  'POST /api/fleet/runners/{runner_id}/heartbeats': {},
  'PUT /api/fleet/runners/{runner_id}/mark/icon': { body: ICON },
  'GET /api/fleet/chunks/{chunk_id}': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/analytics/counts/agent-types': { query: SPAN, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/analytics/counts/files': { query: SPAN, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/analytics/counts/nodes': { query: SPAN, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/analytics/counts/skills': { query: SPAN, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/analytics/spend/graphs': { query: SPAN, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/analytics/spend/nodes': { query: SPAN, own: 401 },
  'POST /api/fleet/chunks/{chunk_id}/artifact-check': { body: { name: 'delta', content: 'x' } },
  'GET /api/fleet/chunks/{chunk_id}/artifacts': RUNNERS,
  'POST /api/fleet/chunks/{chunk_id}/check-plan': { body: { ...LEASED, lease_id: '{lease}', from_node_id: '{node}' } },
  'POST /api/fleet/chunks/{chunk_id}/completions': { body: { ...LEASED, choice: 'pass', from_node_id: '{node}' } },
  'POST /api/fleet/chunks/{chunk_id}/decisions': { body: { ...LEASED, from_node_id: '{node}' } },
  'GET /api/fleet/chunks/{chunk_id}/envelope': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/findings': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/findings/{finding_id}': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/garden/findings': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/garden/proposals': RUNNERS,
  'GET /api/fleet/chunks/{chunk_id}/garden/proposals/page': RUNNERS,
  'POST /api/fleet/chunks/{chunk_id}/hub-access': { body: { route_token: 'rt' } },
  'POST /api/fleet/chunks/{chunk_id}/hub-access/renewals': { body: { route_token: 'rt' } },
  'POST /api/fleet/chunks/{chunk_id}/hub-advance': {},
  'POST /api/fleet/chunks/{chunk_id}/pause': {},
  'GET /api/fleet/chunks/{chunk_id}/pm-items': RUNNERS,
  'POST /api/fleet/chunks/{chunk_id}/release': { body: { ...LEASED, reason: 'throttled' } },
  'POST /api/fleet/chunks/{chunk_id}/release-incomplete-binding': {
    body: { ...LEASED, route_id: 'r', workspace_id: 'w', environment_ids: ['e'], local_environment_ids: [], local_workspace_ids: [] },
  },
  'POST /api/fleet/chunks/{chunk_id}/release-throttled': { body: { ...LEASED, route_id: 'r' } },
  'POST /api/fleet/chunks/{chunk_id}/resume': {},
  'POST /api/fleet/chunks/{chunk_id}/route-token': {},
  'POST /api/fleet/chunks/{chunk_id}/route-token/recovery': { query: { route_id: 'r' } },
  'GET /api/fleet/chunks/{chunk_id}/transcript-segments': { query: { node_id: '{node}', epoch: '1' }, own: 401 },
  'GET /api/fleet/chunks/{chunk_id}/work-items': RUNNERS,
  'POST /api/fleet/sentinels/take': { body: {} },
  'POST /api/fleet/sentinels/conversations/{conversation_id}/renewals': { body: { version: 1 } },
  'POST /api/fleet/sentinels/conversations/{conversation_id}/wakes/{wake_id}/started': { ...HELD, body: { version: 1 } },
  'POST /api/fleet/sentinels/conversations/{conversation_id}/wakes/{wake_id}/closed': { ...HELD, body: { version: 1, outcome: 'finished' } },
  'POST /api/fleet/sentinels/conversations/{conversation_id}/turns': { body: { version: 1, from_seq: 0, turns: [] } },
  'POST /api/fleet/sentinels/conversations/{conversation_id}/end': { body: { version: 1, cause: 'queue-empty' } },
};
