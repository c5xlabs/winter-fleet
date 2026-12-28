import { ChangeDetectionStrategy, Component, provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { vi } from 'vitest';

import { LIVE_COVERED_POLL_BACKSTOP_MS } from 'fleet/shell';
import { gardenCadenceErrandView, gardenCadenceView, type RequestClientStub, settle, stubHubClient } from 'fleet/testing';
import { injectHubCadenceErrandsQuery, injectHubCadencesQuery } from './cadences.query';
import { HUB_PROJECT_FILTER } from '../../core/project-filter';

@Component({
  selector: 'app-test-cadences-query-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: '',
})
class TestCadencesQueryHost {
  readonly cadenceId = signal<string | null>(null);
  readonly cadences = injectHubCadencesQuery();
  readonly errands = injectHubCadenceErrandsQuery(() => this.cadenceId());
}

describe('cadences queries', () => {
  let stub: RequestClientStub;
  afterEach(() => {
    stub?.restore();
    vi.useRealTimers();
  });

  function mount(lens: string | null, awaiting = () => false) {
    const cadence = (slug: string) => {
      const wire = gardenCadenceView({ slug });
      return awaiting() ? { ...wire, awaiting_person: { since: '2026-07-01T12:00:00Z', person: null } } : wire;
    };
    stub = stubHubClient({
      'GET /api/cadences': () => [cadence('tenant')],
      'GET /api/projects/{project}/cadences': () => [cadence('evening')],
      'GET /api/cadences/{cadence_id}/errands': () => [gardenCadenceErrandView()],
    });
    TestBed.configureTestingModule({
      imports: [TestCadencesQueryHost],
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient()),
        { provide: HUB_PROJECT_FILTER, useValue: signal(lens).asReadonly() },
      ],
    });
    return TestBed.createComponent(TestCadencesQueryHost);
  }

  it.each([null, 'acme'])('refreshes the mounted waiting marker without an event (lens: %s)', async (lens) => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    let awaiting = false;
    const fixture = mount(lens, () => awaiting);
    const marker = () => fixture.componentInstance.cadences.data()?.[0].awaitingPerson;
    await settle(fixture);
    expect(marker()).toBe(false);

    for (const next of [true, false]) {
      awaiting = next;
      await vi.advanceTimersByTimeAsync(LIVE_COVERED_POLL_BACKSTOP_MS);
      await settle(fixture);
      expect(marker()).toBe(next);
    }
    fixture.destroy();
  });

  it("reads the lensed project's cadences, retired ones included", async () => {
    const fixture = mount('acme');
    await settle(fixture);

    expect(fixture.componentInstance.cadences.data()?.map((c) => c.slug)).toEqual(['evening']);
    expect(fixture.componentInstance.cadences.data()?.[0].id).toBe('cad_evening');
    const calls = stub.forRoute('/api/projects/acme/cadences', 'GET');
    expect(calls).toHaveLength(1);
    expect(calls[0].search).toBe('?include_retired=true');
  });

  it("reads the tenant's cadences on All", async () => {
    const fixture = mount(null);
    await settle(fixture);

    expect(fixture.componentInstance.cadences.data()?.map((c) => c.slug)).toEqual(['tenant']);
  });

  it('reads no errands until a cadence is named, then that cadence’s', async () => {
    const fixture = mount('acme');
    await settle(fixture);
    expect(stub.forRoute('/api/cadences/cad_evening/errands', 'GET')).toHaveLength(0);

    fixture.componentInstance.cadenceId.set('cad_evening');
    await settle(fixture);

    expect(fixture.componentInstance.errands.data()).toHaveLength(1);
    expect(stub.forRoute('/api/cadences/cad_evening/errands', 'GET')).toHaveLength(1);
  });
});
