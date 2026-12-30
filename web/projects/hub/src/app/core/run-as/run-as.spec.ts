import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { KitSelect } from 'fleet/kit/select';
import { provideFlags } from 'fleet/shell';
import {
  graphEdgeView, graphNodeView, graphSummaryView, graphView, type RequestClientStub, settle, stubHubClient,
} from 'fleet/testing';
import { RunAs } from './run-as';

const identity = { kind: 'identity', identity: { identity_id: 'id_1', name: 'builder' } };

describe('RunAs', () => {
  let stub: RequestClientStub;
  afterEach(() => stub?.restore());

  it('defaults off in an embedded view with no shell providers', () => {
    const fixture = TestBed.createComponent(RunAs);
    fixture.componentRef.setInput('projectId', 'p1');
    fixture.componentRef.setInput('graph', '');
    fixture.componentRef.setInput('current', identity);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent.trim()).toBe('');
  });

  async function mount({ enabled = true, editable = true, acts = true, graph = 'build' as string | readonly string[] } = {}) {
    stub = stubHubClient({
      'GET /api/run-as-choices': () => [identity, { kind: 'builder', identity: null }],
      'GET /api/projects/{project}/run-as-default-graph': () => ({
        name: 'first-item', steps: ['triage'], targets: ['not-minted', 'build'],
      }),
      'GET /api/graphs': () => [graphSummaryView(), graphSummaryView({ name: 'ship', graph_id: 'gr_ship' })],
      'GET /api/graphs/{graph_id}': (_, { graph_id }) => {
        const ship = graph_id === 'gr_ship';
        return graphView({
          graph_id, name: ship ? 'ship' : 'build',
          nodes: [graphNodeView({ name: ship ? 'publish' : 'compile', acts_on_hub: acts && ship })],
          edges: [
            graphEdgeView({ target_kind: 'graph', target_graph: 'not-minted' }),
            graphEdgeView({ target_kind: 'graph', target_graph: ship ? 'build' : 'ship' }),
          ],
        });
      },
    });
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': enabled }, overridden: [] }) }),
      ],
    });
    const fixture = TestBed.createComponent(RunAs);
    fixture.componentRef.setInput('projectId', 'p1');
    fixture.componentRef.setInput('graph', graph);
    fixture.componentRef.setInput('editable', editable);
    if (!editable || !enabled) fixture.componentRef.setInput('current', identity);
    const emitted: unknown[] = [];
    fixture.componentInstance.chosen.subscribe(value => emitted.push(value));
    await settle(fixture);
    return { fixture, emitted, el: fixture.nativeElement as HTMLElement };
  }

  it('offers only the project choices and emits only an explicit pick, distinguishing an identity named builder', async () => {
    const { fixture, emitted } = await mount();
    expect(stub.forRoute('/api/run-as-choices')[0].search).toBe('?project=p1');
    const select = fixture.debugElement.query(By.directive(KitSelect)).injector.get(KitSelect);
    expect(select.options().map(option => option.label)).toEqual(['Identity: builder', 'Builder']);
    expect(select.value()).toBe('builder');
    expect(emitted).toEqual([]);
    select.value.set(select.options()[0].value);
    expect(emitted).toEqual([{ kind: 'identity', identity_id: 'id_1' }]);
  });

  it('keeps root and downstream steps across unminted targets and follows cycles once', async () => {
    const { el } = await mount({ graph: '' });
    expect(stub.forRoute('/api/settings')).toHaveLength(0);
    expect(stub.forRoute('/api/projects/p1/run-as-default-graph')).toHaveLength(1);
    expect(el.textContent).toContain('first-item / triage');
    expect(el.textContent).toContain('ship / publish');
    expect(el.textContent).not.toContain('compile');
    expect(el.textContent).not.toContain('changes nothing');
    expect(stub.forRoute('/api/graphs/gr_build')).toHaveLength(1);
  });

  it('visits shared targets only once across the graphs of several chores', async () => {
    const { el } = await mount({ graph: ['build', 'ship'] });
    expect(el.textContent?.match(/ship \/ publish/g)).toHaveLength(1);
    expect(stub.forRoute('/api/graphs/gr_ship')).toHaveLength(1);
  });

  it('starts with the pinned mint of an existing chunk', async () => {
    const { el } = await mount({ graph: 'gr_build' });
    expect(el.textContent).toContain('ship / publish');
  });

  it('explains no effect when all reached graphs have no hub steps', async () => {
    const { el } = await mount({ acts: false });
    expect(el.textContent).toContain('changes nothing');
    expect(stub.forRoute('/api/settings')).toHaveLength(0);
  });

  it('does not claim no effect for an unresolved graph', async () => {
    const { el } = await mount({ graph: 'unknown' });
    expect(el.textContent).not.toContain('changes nothing');
    expect(el.textContent).toContain('Could not load');
  });

  it('shows the saved value alone without edit permission', async () => {
    const { el } = await mount({ editable: false });
    expect(el.textContent).toContain('Identity: builder');
    expect(el.querySelector('fleet-kit-select')).toBeNull();
    expect(stub.requests).toEqual([]);
  });

  it('renders and fetches nothing with agent access off', async () => {
    const { el } = await mount({ enabled: false, graph: '' });
    expect(el.textContent?.trim()).toBe('');
    expect(stub.requests).toEqual([]);
  });
});
