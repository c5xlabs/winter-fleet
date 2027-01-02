import { provideZonelessChangeDetection } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { Router, provideRouter } from '@angular/router';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';

import { eventView, meResponse, settle, type RequestClientStub, stubHubClient } from 'fleet/testing';
import { hubEventsKey, hubMeKey } from '../core/query-keys';
import { EventDetailPage } from './event-detail-page';
import { EventsPanel } from './events-panel';

const EVENTS = [
  eventView({
    id: 2,
    recorded_at: '2026-07-16T00:00:02Z',
    severity: 'critical',
    kind: 'escalation-opened',
    runner_id: 'rn_02',
    chunk_id: 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB',
    message: 'Runner escalated: build failed three times',
  }),
  eventView({
    id: 1,
    recorded_at: '2026-07-16T00:00:01Z',
    severity: 'info',
    kind: 'lease-minted',
    runner_id: 'rn_01',
    message: 'Lease minted',
  }),
];

/** The select's popup renders into a CDK overlay on `document.body`, not the fixture. */
const inOverlay = (testid: string) => document.body.querySelector<HTMLElement>(`[data-testid="${testid}"]`);

async function openSelect(fixture: ComponentFixture<unknown>, testid: string) {
  (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(`[data-testid="${testid}"]`)?.click();
  await settle(fixture);
}

describe('EventsPanel', () => {
  let stub: RequestClientStub;

  const render = async (events: ReturnType<typeof eventView>[] = EVENTS, url = '/events', actors = [
    { actor: 'agents', kind: 'agent', name: 'Agents' },
    { actor: 'identity:aid_1', kind: 'identity', name: 'Reviewer' },
  ]) => {
    stub = stubHubClient({
      'GET /api/me': () => meResponse(),
      'GET /api/hosts': () => ({ hosts: [] }),
      'GET /api/events/actors': () => actors,
      'GET /api/events': () => ({ events, next_cursor: null }),
    });
    await TestBed.configureTestingModule({
      imports: [EventsPanel],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([{ path: 'events', component: EventsPanel }]),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
      ],
    }).compileComponents();
    await TestBed.inject(Router).navigateByUrl(url);
    const fixture = TestBed.createComponent(EventsPanel);
    await settle(fixture);
    return fixture;
  };

  afterEach(() => stub.restore());

  const projectOnly = meResponse({ permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
  const detailUrl = `/events/2?at=${EVENTS[0].recorded_at}&kind=${EVENTS[0].kind}&eventChunk=${EVENTS[0].chunk_id}`;

  async function routed(url: string, client: QueryClient) {
    TestBed.configureTestingModule({ providers: [
      provideZonelessChangeDetection(), provideTanStackQuery(client),
      provideRouter([{ path: 'events', component: EventsPanel }, { path: 'events/:eventId', component: EventDetailPage }]),
    ] });
    const harness = await RouterTestingHarness.create(url);
    await settle(harness.fixture);
    return harness;
  }

  it('finds the shared event past a page of ties without querying the withheld runner', async () => {
    stub = stubHubClient({
      'GET /api/me': () => projectOnly,
      'GET /api/events': ({ search }) => ({ events: new URLSearchParams(search).has('cursor')
        ? [{ ...EVENTS[0], runner_id: null }]
        : Array.from({ length: 200 }, (_, i) => ({ ...EVENTS[0], runner_id: null, id: i + 3, message: 'Other' })),
        next_cursor: 'older' }),
    });
    const harness = await routed(`${detailUrl}&runner=rn_02`, new QueryClient());
    expect(harness.routeNativeElement?.textContent).toContain(EVENTS[0].message);
    const reads = stub.forRoute('/api/events', 'GET').map(r => new URLSearchParams(r.search));
    expect(reads).toHaveLength(2);
    for (const params of reads) {
      expect(params.has('runner_id')).toBe(false);
      expect(params.get('chunk_id')).toBe(EVENTS[0].chunk_id);
      expect(params.get('kind')).toBe(EVENTS[0].kind);
      expect(params.get('since')).toBe(EVENTS[0].recorded_at);
      expect(params.get('until')).toBe('2026-07-16T00:00:02.001Z');
    }
    expect(reads[1].get('cursor')).toBe('older');
  });

  it.each(['/events', detailUrl])('withholds broader cached data while narrowed %s loads', async (url) => {
    const client = new QueryClient();
    let narrowed = false;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    stub = stubHubClient({
      'GET /api/me': () => meResponse(),
      'GET /api/hosts': () => ({ hosts: [] }),
      'GET /api/events/actors': () => [],
      'GET /api/events': async () => {
        if (narrowed) await pending;
        return { events: narrowed ? [] : EVENTS, next_cursor: null };
      },
    });
    const harness = await routed(url, client);
    expect(harness.routeNativeElement?.textContent).toContain(EVENTS[0].message);
    narrowed = true;
    client.setQueryData(hubMeKey, projectOnly);
    await expect.poll(() => {
      harness.detectChanges();
      return harness.routeNativeElement?.textContent;
    }).not.toContain(EVENTS[0].message);

    expect(harness.routeNativeElement?.innerHTML).not.toContain('rn_02');
    release();
    await settle(harness.fixture);
  });

  it.each(['panel', 'detail'])('scopes a shared runner selection to current tenant reach on the %s', async (page) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    stub = stubHubClient({
      'GET /api/me': () => projectOnly,
      'GET /api/hosts': () => ({ hosts: [] }),
      'GET /api/events/actors': () => [],
      'GET /api/events': () => ({ events: EVENTS, next_cursor: null }),
    });
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([{ path: 'events', component: EventsPanel }, { path: 'events/:eventId', component: EventDetailPage }]),
        provideTanStackQuery(client),
      ],
    });
    const path = page === 'panel' ? '/events' : '/events/2';
    await TestBed.inject(Router).navigateByUrl(`${path}?runner=rn_02&severity=critical`);
    const fixture = page === 'panel' ? TestBed.createComponent(EventsPanel) : TestBed.createComponent(EventDetailPage);
    const root = fixture.nativeElement as HTMLElement;
    const filter = () => root.querySelector('[data-testid="events-runner-filter"]');
    const link = page === 'panel' ? 'events-open' : 'event-detail-back';
    const href = () => root.querySelector(`[data-testid="${link}"]`)?.getAttribute('href');
    const reads = () => stub.forRoute('/api/events', 'GET').map((read) => new URLSearchParams(read.search));

    fixture.detectChanges();
    expect(filter()).toBeNull();
    await settle(fixture);
    expect(filter()).toBeNull();
    expect(href()).toContain('severity=critical');
    expect(href()).not.toContain('runner=');
    expect(reads().some((params) => params.get('severity') === 'critical')).toBe(true);
    expect(reads().some((params) => params.has('runner_id'))).toBe(false);

    client.setQueryData(hubMeKey, meResponse());
    await settle(fixture);
    if (page === 'panel') expect(filter()).not.toBeNull();
    expect(href()).toContain('runner=rn_02');
    expect(reads().some((params) => params.get('runner_id') === 'rn_02')).toBe(true);

    client.setQueryData(hubMeKey, projectOnly);
    await settle(fixture);
    expect(filter()).toBeNull();
    expect(href()).not.toContain('runner=');
    const before = reads().length;
    await client.refetchQueries({ queryKey: hubEventsKey, type: 'active' });
    expect(reads().length).toBeGreaterThan(before);
    expect(reads().slice(before).some((params) => params.has('runner_id'))).toBe(false);
  });

  it('reads GET /api/events and renders the feed it gets back', async () => {
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;

    expect(stub.forRoute('/api/events', 'GET').length).toBeGreaterThan(0);
    expect(el.querySelectorAll('[data-testid="events-row"]')).toHaveLength(2);
  });

  it('rests on an empty state when the hub reports no events', async () => {
    const fixture = await render([]);
    const el = fixture.nativeElement as HTMLElement;

    expect(el.querySelector('[data-testid="events-empty"]')).not.toBeNull();
    expect(el.querySelectorAll('[data-testid="events-row"]')).toHaveLength(0);
  });

  it('renders attribution and a chunk link only where supplied', async () => {
    const act = {
      act_id: 'act_1', key_id: null, wake_id: null, conversation_id: null, call_id: null, turn_seq: null, at: '2026-07-16T00:00:00Z', kind: 'chunk.pause', verb: null,
      via: 'agent' as const, via_name: 'Scout', identity: { identity_id: 'aid_1', name: 'Reviewer' },
      person: { user_id: 'u_1', name: 'Alex' }, subject: { kind: 'chunk' as const, id: 'ch_1', name: 'Release notes' },
    };
    const fixture = await render([
      eventView({ id: 3, kind: 'act', chunk_id: 'ch_1', act }),
      eventView({ id: 2, kind: 'act', chunk_id: null, act: { ...act, act_id: 'act_2', identity: null, person: null } }),
      EVENTS[1],
    ]);
    const [named, agent, ordinary] = (fixture.nativeElement as HTMLElement).querySelectorAll('[data-testid="events-row"]');
    expect(named.textContent).toContain('chunk.pause · Release notes');
    expect(named.textContent).toContain('Scout as Reviewer for Alex');
    expect(named.querySelector('[data-testid="events-chunk"]')?.getAttribute('href')).toContain('ch_1');
    expect(agent.textContent).toContain('Scout');
    expect(agent.textContent).not.toMatch(/ as | for /);
    expect(agent.querySelector('[data-testid="events-chunk"]')).toBeNull();
    expect(ordinary.textContent).toContain(EVENTS[1].message);
    expect(ordinary.textContent).not.toContain('Scout');
  });

  it('keeps an active shared actor clearable with no choices, then hides the filter', async () => {
    const fixture = await render([], '/events?actor=agents&severity=info', []);
    const root = fixture.nativeElement as HTMLElement;
    const filter = () => root.querySelector('[data-testid="events-actor-filter"]');
    const clear = () => root.querySelector<HTMLElement>('[data-testid="events-clear-actor"]');
    expect(filter()).toBeNull();
    expect(TestBed.inject(Router).url).toContain('actor=agents');
    expect(clear()).not.toBeNull();
    clear()?.click();
    await settle(fixture);
    expect(TestBed.inject(Router).url).toBe('/events?severity=info');
    expect(clear()).toBeNull();
    expect(filter()).toBeNull();
  });

  it('links a row to its chunk independently', async () => {
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[data-testid="events-chunk"]')?.getAttribute('href')).toContain('ch_01KXKVVF1J3D6H6VYZ3XYN3YAB');
  });

  it('restores an actor from a shared address, changes it and clears it beside the other filters', async () => {
    const fixture = await render(EVENTS, '/events?actor=agents&severity=info&chunk=ch_1');
    const router = TestBed.inject(Router);
    const params = () => router.parseUrl(router.url).queryParams;
    const reads = () => stub.forRoute('/api/events', 'GET').map(r => new URLSearchParams(r.search))
      .filter(p => p.get('chunk_id') === 'ch_1' && p.get('severity') === 'info');
    expect(reads().at(-1)?.get('actor')).toBe('agents');
    await openSelect(fixture, 'events-actor-filter');
    expect(inOverlay('events-actor-filter-agents')?.getAttribute('aria-selected')).toBe('true');
    const identity = inOverlay('events-actor-filter-identity:aid_1');
    expect(identity?.textContent).toContain('Reviewer');
    identity?.click();
    await settle(fixture);
    expect(params()['actor']).toBe('identity:aid_1');
    expect(reads().at(-1)?.get('actor')).toBe('identity:aid_1');
    await openSelect(fixture, 'events-actor-filter');
    inOverlay('events-actor-filter-all')?.click();
    await settle(fixture);
    expect(params()).toEqual({ severity: 'info', chunk: 'ch_1' });
    expect(reads().at(-1)?.has('actor')).toBe(false);
  });

  it('re-queries the hub when the severity filter changes', async () => {
    const fixture = await render();
    const before = stub.forRoute('/api/events', 'GET').length;

    await openSelect(fixture, 'events-severity-filter');
    inOverlay('events-filter-critical')?.click();
    await settle(fixture);

    const after = stub.forRoute('/api/events', 'GET').length;
    expect(after).toBeGreaterThan(before);
  });

  it('derives runner filter options from the feed and re-queries when a runner is chosen', async () => {
    // The fixture carries two distinct runners (rn_01/rn_02), so the runner filter row shows.
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[data-testid="events-runner-filter"]')).not.toBeNull();
    const before = stub.forRoute('/api/events', 'GET').length;

    await openSelect(fixture, 'events-runner-filter');
    inOverlay('events-runner-filter-rn_02')?.click();
    await settle(fixture);

    // The feed query (keyed on the runner filter) re-reads; the severity-only options
    // query does not, so the runner options stay put.
    const after = stub.forRoute('/api/events', 'GET').length;
    expect(after).toBeGreaterThan(before);
    await openSelect(fixture, 'events-runner-filter');
    expect(inOverlay('events-runner-filter-rn_02')).not.toBeNull();
  });

  it('builds no blank runner option from an escalation row, which names no runner', async () => {
    // A row with `runner_id: null` must not become a
    // label-less chip whose value collides with the "All" reset sentinel.
    const WITH_ESCALATION = [
      eventView({ id: -1, recorded_at: '2026-07-16T00:00:03Z', severity: 'critical', kind: 'needs-human', runner_id: null, chunk_id: 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB', message: 'chunk needs a human' }),
      ...EVENTS,
    ];
    const fixture = await render(WITH_ESCALATION);

    await openSelect(fixture, 'events-runner-filter');
    const chips = [...document.body.querySelectorAll('[role="listbox"] [role="option"]')];
    expect(chips.map((c) => c.textContent?.trim())).toEqual(['Runners', 'R-01', 'R-02']);
    // Only the reset reads as selected — no empty-valued option shares its sentinel.
    expect(chips.filter((c) => c.getAttribute('aria-selected') === 'true')).toHaveLength(1);
    expect(inOverlay('events-runner-filter-all')?.getAttribute('aria-selected')).toBe('true');
  });

  it.each([
    ['runner', 'rn_02', 'runner_id'],
    ['chunk', 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB', 'chunk_id'],
  ] as const)('offers the lone %s option alongside unscoped events and sends the selected filter', async (filter, id, param) => {
    const fixture = await render([
      EVENTS[0],
      eventView({ id: 3, runner_id: null, chunk_id: null, message: 'Hub-wide event' }),
    ]);
    await openSelect(fixture, `events-${filter}-filter`);
    const option = inOverlay(`events-${filter}-filter-${id}`);
    expect(option).not.toBeNull();
    option!.click();
    await settle(fixture);

    expect(TestBed.inject(Router).parseUrl(TestBed.inject(Router).url).queryParams[filter]).toBe(id);
    expect(stub.forRoute('/api/events', 'GET').some((read) => new URLSearchParams(read.search).get(param) === id)).toBe(true);
  });

  it('builds no blank runner option from a real, hub-authored event_log row either', async () => {
    // Distinct from the escalation case above: this is a real `event_log` row (a positive
    // id, not a projection) that itself carries `runner_id: null` — a hub-authored event
    // names no runner (blizzard-context:/domain/operations.md). Same stripping rule, same
    // reset-sentinel hazard, a different source row.
    const WITH_HUB_AUTHORED = [
      eventView({ id: 3, recorded_at: '2026-07-16T00:00:03Z', severity: 'info', kind: 'work-item-closed', runner_id: null, chunk_id: 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB', message: 'closed' }),
      ...EVENTS,
    ];
    const fixture = await render(WITH_HUB_AUTHORED);

    await openSelect(fixture, 'events-runner-filter');
    const chips = [...document.body.querySelectorAll('[role="listbox"] [role="option"]')];
    expect(chips.map((c) => c.textContent?.trim())).toEqual(['Runners', 'R-01', 'R-02']);
    expect(chips.filter((c) => c.getAttribute('aria-selected') === 'true')).toHaveLength(1);
    expect(inOverlay('events-runner-filter-all')?.getAttribute('aria-selected')).toBe('true');
  });

  it('derives chunk filter options from the feed and re-queries when a chunk is chosen', async () => {
    // A feed spanning two distinct chunks (plus a runner-scoped, chunk-less event to prove
    // the null chunk_id is stripped from the universe rather than becoming an empty chip).
    const TWO_CHUNKS = [
      eventView({ id: 3, recorded_at: '2026-07-16T00:00:03Z', severity: 'critical', kind: 'worker-lost', runner_id: 'rn_01', chunk_id: 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB', message: 'lost a' }),
      eventView({ id: 2, recorded_at: '2026-07-16T00:00:02Z', severity: 'warning', kind: 'attempt-failed', runner_id: 'rn_01', chunk_id: 'ch_01KXKVVF1J3D6H6VYZ3XYN3ZZZ', message: 'retried b' }),
      eventView({ id: 1, recorded_at: '2026-07-16T00:00:01Z', severity: 'info', kind: 'lease-minted', runner_id: 'rn_01', message: 'minted' }),
    ];
    const fixture = await render(TWO_CHUNKS);
    const el = fixture.nativeElement as HTMLElement;
    // Two distinct chunks → the chunk filter shows, one option per chunk plus "All".
    expect(el.querySelector('[data-testid="events-chunk-filter"]')).not.toBeNull();
    await openSelect(fixture, 'events-chunk-filter');
    expect(inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYN3YAB')).not.toBeNull();
    expect(inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYN3ZZZ')).not.toBeNull();
    const before = stub.forRoute('/api/events', 'GET').length;

    inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYN3ZZZ')?.click();
    await settle(fixture);

    const after = stub.forRoute('/api/events', 'GET').length;
    expect(after).toBeGreaterThan(before);
  });

  it('initialises the chunk filter from ?chunk= and sends it to the hub as chunk_id', async () => {
    const fixture = await render(EVENTS, '/events?chunk=ch_01KXKVVF1J3D6H6VYZ3XYN3YAB');

    const reads = stub.forRoute('/api/events', 'GET');
    expect(reads.some((r) => new URLSearchParams(r.search).get('chunk_id') === 'ch_01KXKVVF1J3D6H6VYZ3XYN3YAB')).toBe(true);
    await openSelect(fixture, 'events-chunk-filter');
    expect(inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYN3YAB')?.getAttribute('aria-selected')).toBe('true');
  });

  it('shows a ?chunk= id absent from the options feed as the active chip', async () => {
    const fixture = await render(EVENTS, '/events?chunk=ch_01KXKVVF1J3D6H6VYZ3XYNOLD0');

    await openSelect(fixture, 'events-chunk-filter');
    expect(inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYNOLD0')?.getAttribute('aria-selected')).toBe('true');
  });

  it('writes a chunk chip toggle to the URL, and drops ?chunk= when cleared', async () => {
    const fixture = await render(EVENTS, '/events?chunk=ch_01KXKVVF1J3D6H6VYZ3XYNOLD0');
    const router = TestBed.inject(Router);

    await openSelect(fixture, 'events-chunk-filter');
    inOverlay('events-chunk-filter-ch_01KXKVVF1J3D6H6VYZ3XYN3YAB')?.click();
    await settle(fixture);
    await fixture.whenStable();
    expect(router.url).toBe('/events?chunk=ch_01KXKVVF1J3D6H6VYZ3XYN3YAB');

    await openSelect(fixture, 'events-chunk-filter');
    inOverlay('events-chunk-filter-all')?.click();
    await settle(fixture);
    await fixture.whenStable();
    expect(router.url).toBe('/events');
  });
});
