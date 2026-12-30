import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { KitSelect } from 'fleet/kit/select';
import { type RequestClientStub, meResponse, meTenant, settle, stubError, stubHubClient } from 'fleet/testing';
import { formatAbsolute } from 'fleet/core';
import { hubMeKey } from '../../../core/query-keys';
import { TenantContext } from '../../../core/auth/tenant-context';
import { provideTenantInterceptor } from '../../../core/auth/tenant.interceptor';
import { KeyForm } from '../key-form';
import { ActivatePage } from './activate-page';

const request = {
  request_id: 'dev_a', machine_name: 'Builder', address: '192.0.2.1',
  asked_at: '2026-01-01T00:00:00Z', expires_at: '2026-01-01T00:10:00Z',
};

describe('ActivatePage', () => {
  let stub: RequestClientStub;
  afterEach(() => {
    stub?.restore();
    sessionStorage.clear();
    localStorage.clear();
  });

  async function open(routes: Parameters<typeof stubHubClient>[0] = {}, tenant?: string) {
    stub = stubHubClient({
      'GET /api/me': () => meResponse(),
      'POST /api/auth/device/lookups': () => request,
      ...routes,
    });
    TestBed.configureTestingModule({ providers: [provideTanStackQuery(new QueryClient()), provideTenantInterceptor()] });
    if (tenant) TestBed.inject(TenantContext).enter(tenant);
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
    expect(root.textContent).toContain(formatAbsolute(request.asked_at));
    expect(root.textContent).toContain(formatAbsolute(request.expires_at));
    expect(grant().value()).toBe('');
    expect(approve().disabled).toBe(true);
    grant().value.set('session');
    fixture.detectChanges();
    expect(approve().disabled).toBe(false);
  });

  async function reviewInB() {
    const { root, fixture, grant } = await open({
      'GET /api/me': () => meResponse({ tenants: [meTenant({ tenant_id: 'a', name: 'Alpha' }), meTenant({ tenant_id: 'b', name: 'Beta' })] }),
      'GET /api/keys/choices': ({ headers }) => ({
        identities: [{ kind: 'identity', role: null, area: null, identity_id: headers['x-winter-tenant'], name: 'Builder' }],
        roles: [], default_days: 14, longest_days: 30,
      }),
      'POST /api/auth/device/requests/{request_id}/approval': () => undefined,
    }, 'a');
    grant().value.set('key');
    await settle(fixture);
    root.querySelector<HTMLElement>('[data-testid="device-tenant"]')!.click();
    await fixture.whenStable();
    document.querySelector<HTMLElement>('[role="option"][title="Beta"]')!.click();
    await settle(fixture);
    expect(stub.forRoute('/api/keys/choices').map(r => r.headers['x-winter-tenant'])).toEqual(['a', 'b']);
    expect(stub.forRoute('/api/auth/device/lookups')).toHaveLength(1);
    expect(TestBed.inject(TenantContext).current()).toBe('a');
    expect(root.textContent).toContain('Builder');
    return { root, fixture };
  }

  it('withdraws key approval when no membership remains', async () => {
    const { root, fixture } = await reviewInB();
    TestBed.inject(QueryClient).setQueryData(hubMeKey, meResponse({ tenants: [] }));
    await settle(fixture);
    expect(root.textContent).toContain('No tenant is available');
    expect(root.querySelector('app-key-form')).toBeNull();
  });

  for (const removed of [false, true]) {
    it(`approves the same request in ${removed ? 'A after B disappears' : 'B after A is renamed'}`, async () => {
      const { root, fixture } = await reviewInB();
      const a = meTenant({ tenant_id: 'a', name: removed ? 'Alpha' : 'Renamed' });
      const b = meTenant({ tenant_id: 'b', name: 'Beta' });
      TestBed.inject(QueryClient).setQueryData(hubMeKey, meResponse({ tenants: removed ? [a] : [a, b] }));
      await settle(fixture);
      const target = removed ? 'a' : 'b';
      expect(root.textContent).toContain(removed ? 'Tenant: Alpha' : 'Beta');
      const form = fixture.debugElement.query(By.directive(KeyForm)).injector.get(KeyForm);
      const actor = form.choices().identities[0];
      expect(actor.identityId).toBe(target);
      form.submitted.emit({ name: 'build', actsAs: actor, expiresInDays: 14, replaces: null });
      await settle(fixture);
      expect(stub.forRoute('/api/auth/device/requests/dev_a/approval')[0].body).toMatchObject({
        grant: { kind: 'key', tenant_id: target, key: { acts_as: { identity_id: target } } },
      });
    });
  }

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
