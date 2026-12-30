import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { KitSelect } from 'fleet/kit/select';
import { type RequestClientStub, meResponse, settle, stubError, stubHubClient } from 'fleet/testing';
import { ActivatePage } from './activate-page';

const request = {
  request_id: 'dev_a', machine_name: 'Builder', address: '192.0.2.1',
  asked_at: '2026-01-01T00:00:00Z', expires_at: '2026-01-01T00:10:00Z',
};

describe('ActivatePage', () => {
  let stub: RequestClientStub;
  afterEach(() => stub?.restore());

  async function open(routes: Parameters<typeof stubHubClient>[0] = {}) {
    stub = stubHubClient({
      'GET /api/me': () => meResponse(),
      'POST /api/auth/device/lookups': () => request,
      ...routes,
    });
    TestBed.configureTestingModule({ providers: [provideTanStackQuery(new QueryClient())] });
    const fixture = TestBed.createComponent(ActivatePage);
    await settle(fixture);
    const root: HTMLElement = fixture.nativeElement;
    const code = root.querySelector<HTMLInputElement>('[data-testid="device-code"]')!;
    code.value = 'ABCD-2345';
    code.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    root.querySelector<HTMLButtonElement>('[data-testid="device-lookup"]')!.click();
    await settle(fixture);
    const approve = () => root.querySelector<HTMLButtonElement>('[data-testid="device-approve"]')!;
    const grant = () => fixture.debugElement.query(By.directive(KitSelect)).injector.get(KitSelect);
    return { root, fixture, approve, grant };
  }

  it('labels both unverified details and waits for explicit consent', async () => {
    const { root, fixture, approve, grant } = await open();
    for (const text of ['Only approve a code you requested yourself', 'What the machine says (unverified)', 'Builder', '192.0.2.1']) {
      expect(root.textContent).toContain(text);
    }
    expect(grant().value()).toBe('');
    expect(approve().disabled).toBe(true);
    grant().value.set('session');
    fixture.detectChanges();
    expect(approve().disabled).toBe(false);
  });

  it('shows the dead-code response at entry', async () => {
    const { root } = await open({ 'POST /api/auth/device/lookups': () => stubError(404, { detail: 'No live request matches this code.' }) });
    expect(root.textContent).toContain('No live request matches this code.');
  });

  for (const [status, detail] of [[409, 'Already decided.'], [403, 'Grant refused for this tenant.']] as const) {
    it(`shows ${detail} at approval`, async () => {
      const { root, fixture, approve, grant } = await open({
        'POST /api/auth/device/requests/{request_id}/approval': () => stubError(status, { detail }),
      });
      grant().value.set('session');
      fixture.detectChanges();
      approve().click();
      await settle(fixture);
      expect(root.textContent).toContain(detail);
    });
  }
});
