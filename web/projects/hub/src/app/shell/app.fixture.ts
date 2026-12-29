import { meResponse, meTenant, providerSummary, chunkCountsView, fleetSpendView, projectView } from 'fleet/testing';

/** Two projects for the lens selectors. */
const LENS_PROJECTS = ['zeta', 'blizzard'].map((slug) =>
  projectView({
    project_id: `proj_${slug}`,
    slug,
    name: slug[0].toUpperCase() + slug.slice(1),
    created_at: '2026-10-01T00:00:00Z',
  }),
);

/** The reads the shell and its board make at rest, each answering its empty shape — the board, rail and explorer iterate
 * theirs, and `BoardHeader` calls `.toFixed` on the spend's `cost_usd`. */
export const IDLE_BOARD = {
  'GET /api/health': () => ({ status: 'ok', service: 'blizzard-hub', version: '0.0.0', overridden: [] }),
  'GET /api/flags': () => ({ flags: {}, overridden: [] }),
  'GET /api/projects': () => ({ projects: LENS_PROJECTS }),
  'GET /api/chunk-counts': () =>
    chunkCountsView({ not_ready: 0, ready: 0, running: 0, delivering: 0, needs_human: 0, done: 0, terminal: 0, total: 0 }),
  'GET /api/chunks': () => ({ chunks: [], next_cursor: null, board_done_policy: null }),
  'GET /api/queue': () => ({ entries: [], next_cursor: null }),
  'GET /api/backlog': () => ({ entries: [], next_cursor: null }),
  'GET /api/questions': () => [],
  'GET /api/decisions': () => ({ decisions: [] }),
  'GET /api/activity': () => ({ activity: [] }),
  'GET /api/graphs': () => [],
  'GET /api/runners': () => ({ runners: [] }),
  'GET /api/hosts': () => ({ hosts: [] }),
  'GET /api/spend': () =>
    fleetSpendView({ cost_usd: 0, input_tokens: 0, output_tokens: 0, cache_read_tokens: 0, cache_create_tokens: 0 }),
};

/** A do-nothing EventSource so the live-update spine can open without a real stream. */
export class FakeEventSource {
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener(): void {
    /* no-op: the test never drives the stream */
  }
  close(): void {
    /* no-op */
  }
}

export const OIDC = [providerSummary({ name: 'oidc-co', display_name: 'Stub SSO', type: 'oidc' })];

/** A signed-in person holding no membership; specs add theirs through `tenants`. */
export const MEMBERLESS = meResponse({
  user_id: 'usr_1', username: 'newcomer', display_name: 'Newcomer',
  role: null,
  permissions: [],
  tenants: [],
  hub_admin: false, public_url: null,
  assignable_roles: [],
});
export const ACME_ADMIN = meTenant({
  tenant_id: 'ten_a', name: 'Acme', role: 'admin',
  permissions: ['fleet:view', 'user:manage'],
});
export const BETA_GUEST = meTenant({ tenant_id: 'ten_b', name: 'Beta', role: 'guest', permissions: ['fleet:view'] });
