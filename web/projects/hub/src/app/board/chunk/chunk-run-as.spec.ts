import { provideZonelessChangeDetection } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { vi } from 'vitest';
import { KitSelect } from 'fleet/kit/select';
import { provideFlags } from 'fleet/shell';
import { domainChunkDetail, graphSummaryView, graphView, type RequestClientStub, stubError, stubHubClient } from 'fleet/testing';
import { ChunkRunAs } from './chunk-run-as';

const builder = { kind: 'builder', identity: null };
const identity = { kind: 'identity', identity: { identity_id: 'id_1', name: 'deployer' } };
const REFUSAL = {
  type: 'urn:blizzard:problem:may-not-run-as', title: 'May not run as', status: 403, instance: '/api/chunks/ch_a',
  detail: 'You may not run work as deployer.', area: 'fleet', verb: 'run-as',
} as const;

const chunk = (chunkId: string) =>
  domainChunkDetail({ chunk_id: chunkId, graph_id: 'gr_build', project_id: 'p1', runAs: builder, runAsEditable: true });

describe('ChunkRunAs', () => {
  let stub: RequestClientStub;
  let refuse: (chunkId: string) => void;
  afterEach(() => stub.restore());

  /** Mounts on `ch_a`; each change stays in flight until `refuse` is called with its chunk. */
  async function mount() {
    const held = new Map<string, () => void>();
    refuse = (chunkId) => held.get(chunkId)?.();
    stub = stubHubClient({
      'GET /api/run-as-choices': () => [identity, builder],
      'GET /api/graphs': () => [graphSummaryView({ name: 'build', graph_id: 'gr_build' })],
      'GET /api/graphs/{graph_id}': () => graphView({ graph_id: 'gr_build', name: 'build' }),
      'PATCH /api/chunks/{chunk_id}': async (_request, { chunk_id }) => {
        await new Promise<void>((resolve) => held.set(chunk_id, resolve));
        return stubError(403, REFUSAL);
      },
    });
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': true }, overridden: [] }) }),
      ],
    });
    const fixture = TestBed.createComponent(ChunkRunAs);
    show(fixture, 'ch_a');
    await eventually(fixture, () => expect(select(fixture)).toBeDefined());
    return fixture;
  }

  /** Renders until `check` passes; `whenStable()` would wait out the change held in flight. */
  const eventually = (fixture: ComponentFixture<ChunkRunAs>, check: () => void) =>
    vi.waitFor(() => {
      fixture.detectChanges();
      check();
    }, { interval: 5 });

  function show(fixture: ComponentFixture<ChunkRunAs>, chunkId: string) {
    fixture.componentRef.setInput('detail', chunk(chunkId));
    fixture.detectChanges();
  }

  const select = (fixture: ComponentFixture<ChunkRunAs>): KitSelect | undefined =>
    fixture.debugElement.query(By.directive(KitSelect))?.injector.get(KitSelect);

  /** Picks the identity, and waits for the control to be withheld and the request to reach the hub. */
  async function pickIdentity(fixture: ComponentFixture<ChunkRunAs>, chunkId: string) {
    const control = select(fixture)!;
    control.value.set(control.options().find((option) => option.label.includes('deployer'))!.value);
    await eventually(fixture, () => {
      expect(select(fixture)).toBeUndefined();
      expect(stub.forRoute(`/api/chunks/${chunkId}`, 'PATCH')).toHaveLength(1);
    });
  }

  const errorLine = (fixture: ComponentFixture<ChunkRunAs>): string | undefined =>
    (fixture.nativeElement as HTMLElement).querySelector('[data-testid="chunk-run-as-error"]')?.textContent?.trim();

  it('shows the hub\'s reason for a refused change, on the refused chunk alone', async () => {
    const fixture = await mount();
    expect(errorLine(fixture)).toBeUndefined();
    await pickIdentity(fixture, 'ch_a');
    refuse('ch_a');
    await eventually(fixture, () => {
      expect(errorLine(fixture)).toBe(REFUSAL.detail);
      expect(select(fixture)).toBeDefined();
    });

    show(fixture, 'ch_b');
    expect(errorLine(fixture)).toBeUndefined();
  });

  it('withholds the control only on a chunk whose own change is in flight, and shows each its own refusal', async () => {
    const fixture = await mount();
    await pickIdentity(fixture, 'ch_a');

    show(fixture, 'ch_b');
    await eventually(fixture, () => expect(select(fixture)).toBeDefined());
    await pickIdentity(fixture, 'ch_b');

    show(fixture, 'ch_a');
    expect(select(fixture)).toBeUndefined();

    refuse('ch_a');
    await eventually(fixture, () => {
      expect(errorLine(fixture)).toBe(REFUSAL.detail);
      expect(select(fixture)).toBeDefined();
    });

    show(fixture, 'ch_b');
    expect(select(fixture)).toBeUndefined();
    expect(errorLine(fixture)).toBeUndefined();
    refuse('ch_b');
    await eventually(fixture, () => expect(errorLine(fixture)).toBe(REFUSAL.detail));
  });
});
