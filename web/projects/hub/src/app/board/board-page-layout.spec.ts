import { provideLocationMocks } from '@angular/common/testing';
import { provideFlags } from 'fleet/core';
import { ProjectLens } from '../core/project-lens';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';

import {
  chunkCountsView,
  chunkDetail,
  chunkSummary,
  decisionView,
  questionView,
  projectView,
  settle,
  fleetSpendView,
  OPERATOR_ME_RESPONSE,
  type RequestClientStub,
  stubError,
  stubHubClient,
  workItemEntry,
  workRefView,
} from 'fleet/testing';
import { hubBoardChunksKey, hubChunkCountsKey, hubFleetSpendKey, hubChunkKey, hubDecisionsKey, hubMeKey, hubQuestionsKey } from '../core/query-keys';
import { BoardPage } from './board-page';

const RUNNING = 'ch_01KXKVVF1J3D6H6VYZ3XYNZPRA';

const CHUNK = chunkSummary({
  chunk_id: RUNNING,
  graph_id: 'gr_1',
  status: 'running',
  current_node_id: 'nd_build',
  work_refs: [workRefView({ source: 'hub', ref: '1', label: 'hub#1', web_url: null })],
  graph_name: 'default',
  graph_progress: [],
});

/** The board's reads, each answered empty but for one running chunk and its one titled work item. */
const ROUTES: Parameters<typeof stubHubClient>[0] = {
  'GET /api/me': () => OPERATOR_ME_RESPONSE,
  'GET /api/chunks': () => ({ chunks: [CHUNK], next_cursor: null, board_done_policy: null }),
  'GET /api/chunks/{chunk_id}': () =>
    chunkDetail({
      ...CHUNK,
      graph_name: 'default',
      latest_epoch: 1,
      history: [],
      artifacts: [],
      open_prs: [],
      closed_prs: [],
      landed_repos: [],
    }),
  'GET /api/chunks/{chunk_id}/work-items': () => ({ items: [] }),
  'GET /api/work-items': () => ({
    chunks: { [RUNNING]: [workItemEntry({ source: 'hub', ref: '1', label: 'hub#1', title: 'Fix the lease', comments: [] })] },
  }),
  'GET /api/queue': () => ({ entries: [], next_cursor: null }),
  'GET /api/backlog': () => ({ entries: [], next_cursor: null }),
  'GET /api/questions': () => [],
  'GET /api/spend': () => fleetSpendView(),
  'GET /api/decisions': () => ({ decisions: [] }),
  'GET /api/chunk-counts': () => chunkCountsView(),
  'GET /api/runners': () => ({ runners: [] }),
  'GET /api/hosts': () => ({ hosts: [] }),
  'GET /api/projects': () => ({ projects: [] }),
  'GET /api/events': () => ({ events: [], next_cursor: null }),
  'GET /api/activity': () => ({ activity: [] }),
};

describe('BoardPage layout and titles', () => {
  let stub: RequestClientStub;

  beforeEach(() => {
    stub = stubHubClient(ROUTES);
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideRouter([{ path: 'board', component: BoardPage }]),
        provideLocationMocks(),
      ],
    });
  });

  afterEach(() => stub.restore());

  async function open(url: string): Promise<{ el: HTMLElement; harness: RouterTestingHarness }> {
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl(url);
    const el = harness.fixture.nativeElement as HTMLElement;
    const selector = url.includes('layout=list') ? '[data-testid="board-list"]' : `[data-chunk="${RUNNING}"]`;
    await expect.poll(() => {
      harness.detectChanges();
      return !!el.querySelector(selector);
    }).toBe(true);
    return { el, harness };
  }

  it('opens the new-item chooser and default preview from a writable project board', async () => {
    stub.restore();
    stub = stubHubClient({
      ...ROUTES,
      'GET /api/me': () => ({ ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { pr_alpha: ['fleet:view', 'chunk:ingest'] } } }),
      'GET /api/projects': () => ({ projects: [projectView({ project_id: 'pr_alpha', slug: 'alpha' })] }),
      'GET /api/urgencies': () => ({ urgencies: [{ urgency_id: 'u_standard', name: 'Standard', slug: 'standard', default: true, retired: false, color: 'gray', emoji: null, icon: null, created_at: '2026-01-01T00:00:00Z', created_by: 'operator', open_chunks: 0, place: 1, revision: 1, retire_refusal: 'is_default' as const }] }),
      'GET /api/run-as-choices': () => [{ kind: 'builder', identity: null }],
      'GET /api/graphs': () => [],
      'GET /api/projects/{project}/run-as-default-graph': () => ({ name: 'first', steps: ['triage'], targets: [] }),
    });
    TestBed.configureTestingModule({ providers: [
      provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': true }, overridden: [] }) }),
      { provide: ProjectLens, useValue: { slug: signal('alpha') } },
    ] });
    const { el, harness } = await open('/board');
    el.querySelector<HTMLButtonElement>('[data-testid="new-hub-item"]')!.click();
    await settle(harness.fixture);
    expect(el.querySelector('[data-testid="run-as"]')?.textContent).toContain('Builder');
    expect(el.textContent).toContain('first / triage');
    expect(stub.forRoute('/api/run-as-choices')[0].search).toBe('?project=alpha');
  });

  it('keeps the new-item entry off the board without agent access', async () => {
    const { el } = await open('/board');
    expect(el.querySelector('[data-testid="new-hub-item"]')).toBeNull();
  });

  it('clears tenant counts and spend while narrower totals are pending', async () => {
    stub.restore();
    let narrowed = false;
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    stub = stubHubClient({
      ...ROUTES,
      'GET /api/chunk-counts': async () => {
        if (narrowed) await held;
        return chunkCountsView({ running: narrowed ? 12 : 937, delivering: 0 });
      },
      'GET /api/spend': async () => {
        if (narrowed) await held;
        return fleetSpendView({ cost_usd: narrowed ? 1.23 : 87.65 });
      },
    });
    const { el, harness } = await open('/board');
    const totals = () => {
      harness.detectChanges();
      return ['937', '87.65', '1.23'].map(value => el.textContent?.includes(value));
    };
    await expect.poll(totals).toEqual([true, true, false]);
    const client = TestBed.inject(QueryClient);
    narrowed = true;
    const keys = [hubChunkCountsKey, hubFleetSpendKey];
    const refresh = Promise.all(keys.map(queryKey => client.invalidateQueries({ queryKey })));
    client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
    try {
      await expect.poll(totals).toEqual([false, false, false]);
      for (const queryKey of keys) expect(client.isFetching({ queryKey })).toBeGreaterThan(0);
    } finally {
      release();
      await refresh;
    }
    await expect.poll(totals).toEqual([false, false, true]);
  });

  it('clears an open revoked dock before the replacement 404 arrives', async () => {
    stub.restore();
    let narrowed = false;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    stub = stubHubClient({
      ...ROUTES,
      'GET /api/chunks': () => ({ chunks: narrowed ? [] : [CHUNK], next_cursor: null, board_done_policy: null }),
      'GET /api/chunks/{chunk_id}': async () => {
        if (!narrowed) return chunkDetail({ ...CHUNK, project_id: 'proj_blizzard', project_name: 'Blizzard', current_node_name: 'private-approval-step' });
        await pending;
        return stubError(404, { detail: 'not found' });
      },
    });
    const { el, harness } = await open(`/board?chunk=${RUNNING}`);
    const dock = el.querySelector('app-chunk-detail')!;
    const rendered = () => {
      harness.detectChanges();
      return [dock.querySelector('[data-testid="detail-id"]')?.getAttribute('title'),
        dock.querySelector('[data-testid="detail-project"]')?.getAttribute('title'),
        dock.textContent?.includes('private-approval-step')];
    };
    await expect.poll(rendered).toEqual([RUNNING, 'Blizzard', true]);
    const client = TestBed.inject(QueryClient);
    narrowed = true;
    const queryKey = hubChunkKey(RUNNING);
    const refresh = client.invalidateQueries({ queryKey });
    client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
    try {
      await expect.poll(rendered).toEqual([undefined, undefined, false]);
      expect(client.isFetching({ queryKey })).toBe(1);
    } finally {
      release();
      await refresh;
    }
    await expect.poll(() => {
      harness.detectChanges();
      return dock.querySelector('[data-testid="chunk-not-found"]')?.textContent;
    }).toContain('NOTHING FOUND');
  });

  it('withholds revoked questions and gates while both replacement reads are pending', async () => {
    stub.restore();
    let narrowed = false;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    stub = stubHubClient({
      ...ROUTES,
      'GET /api/me': async () => {
        if (!narrowed) return OPERATOR_ME_RESPONSE;
        await new Promise(resolve => setTimeout(resolve, 0));
        return { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } };
      },
      'GET /api/questions': async () => {
        if (!narrowed) return [questionView({ chunk_id: RUNNING, question: 'Blizzard release question' })];
        await pending;
        return [];
      },
      'GET /api/decisions': async () => {
        if (!narrowed) return { decisions: [decisionView({ chunk_id: RUNNING, node_name: 'blizzard-approval' })] };
        await pending;
        return { decisions: [] };
      },
    });
    const { el, harness } = await open('/board');
    const rows = () => [el.querySelector('[data-testid="rail-question-text"]')?.textContent?.trim(),
      el.querySelector('[data-testid="rail-gate-node"]')?.getAttribute('title')];
    await expect.poll(() => {
      harness.detectChanges();
      return rows();
    }).toEqual(['Blizzard release question', 'blizzard-approval']);
    const client = TestBed.inject(QueryClient);
    narrowed = true;
    const keys = [hubQuestionsKey, hubDecisionsKey];
    const refresh = keys.map(queryKey => client.invalidateQueries({ queryKey }));
    await client.refetchQueries({ queryKey: hubMeKey });
    try {
      await expect.poll(() => {
        harness.fixture.detectChanges();
        return [!!el.querySelector('[data-testid="runner-panel"]'), ...rows()];
      }).toEqual([false, undefined, undefined]);
      expect(client.getQueryData(hubMeKey)).toMatchObject({ reach: { tenant: [] } });
      expect(keys.map(queryKey => client.isFetching({ queryKey }))).toEqual([1, 1]);
    } finally {
      release();
      await Promise.all(refresh);
    }
    await expect.poll(() => {
      harness.detectChanges();
      return keys.map(queryKey => client.isFetching({ queryKey }));
    }).toEqual([0, 0]);
    expect(rows()).toEqual([undefined, undefined]);
  });

  it('withholds revoked cards while the narrower board read is pending', async () => {
    stub.restore();
    const winter = { ...CHUNK, chunk_id: 'ch_winter', project_id: 'winter' };
    let narrowed = false;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    stub = stubHubClient({
      ...ROUTES,
      'GET /api/chunks': async () => {
        if (narrowed) await pending;
        const chunks = narrowed ? [winter] : [winter, { ...CHUNK, project_id: 'blizzard' }];
        return { chunks, next_cursor: null, board_done_policy: null };
      },
    });
    const { el, harness } = await open('/board');
    const card = () => el.querySelector(`[data-chunk="${RUNNING}"]`);
    expect(card()).not.toBeNull();
    const client = TestBed.inject(QueryClient);
    narrowed = true;
    const refresh = client.invalidateQueries({ queryKey: hubBoardChunksKey });
    client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
    try {
      await expect.poll(() => {
        harness.detectChanges();
        return card();
      }, { timeout: 1000 }).toBeNull();
      expect(client.isFetching({ queryKey: hubBoardChunksKey })).toBeGreaterThan(0);
      expect(el.textContent).not.toContain('Fix the lease');
    } finally {
      release();
      await refresh;
    }
    await expect.poll(() => {
      harness.detectChanges();
      return !!el.querySelector('[data-chunk="ch_winter"]');
    }).toBe(true);
  });

  it("reads the chunks' work items after the chunk list, and leads each card with its titles", async () => {
    const { el, harness } = await open('/board');
    await expect.poll(() => {
      harness.detectChanges();
      return el.querySelector(`[data-chunk="${RUNNING}"] [data-testid="chunk-title"]`)?.textContent?.trim();
    }).toBe('Fix the lease');
    const paths = stub.requests.map((request) => request.path);
    expect(paths.indexOf('/api/work-items')).toBeGreaterThan(paths.indexOf('/api/chunks'));
  });

  it('switches to the list layout through the URL, keeping the open chunk', async () => {
    const { el, harness } = await open(`/board?chunk=${RUNNING}`);

    el.querySelector<HTMLElement>('[data-testid="board-layout-list"]')!.click();
    const router = TestBed.inject(Router);
    await expect.poll(() => {
      harness.detectChanges();
      return router.parseUrl(router.url).queryParams;
    }).toEqual({ chunk: RUNNING, layout: 'list' });
    expect(el.querySelector('[data-testid="board-list"]')).not.toBeNull();
  });

  it('opens straight into the list layout from the URL', async () => {
    const { el } = await open('/board?layout=list');

    expect(el.querySelector('[data-testid="board-list"]')).not.toBeNull();
    expect(el.querySelector('[data-testid="board"]')).toBeNull();
  });
});
