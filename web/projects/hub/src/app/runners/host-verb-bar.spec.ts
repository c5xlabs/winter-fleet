import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideTanStackQuery, QueryClient } from '@tanstack/angular-query-experimental';
import { provideFlags } from 'fleet/shell';
import { settle } from 'fleet/testing';

import { HostVerbBar } from './host-verb-bar';
import { NO_HOST_VERBS } from './host-verbs.model';

describe('HostVerbBar', () => {
  async function enrolled(agentAccess: boolean): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideFlags({ queryKey: ['flags'], queryFn: async () => ({ flags: { 'agent-access': agentAccess }, overridden: [] }) }),
      ],
    });
    const fixture = TestBed.createComponent(HostVerbBar);
    fixture.componentRef.setInput('hostId', 'h1');
    fixture.componentRef.setInput('hostName', 'build-box');
    fixture.componentRef.setInput('verbs', { ...NO_HOST_VERBS, canAdd: true, enrolled: { hostId: 'h1', token: 'example-token' } });
    await settle(fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('says beside the enrolled token what the machine is trusted with', async () => {
    const dialog = (await enrolled(true)).querySelector('[data-testid="host-token-dialog"]');

    expect(dialog?.querySelector('[data-testid="host-token"]')?.textContent).toBe('example-token');
    expect(dialog?.querySelector('[data-testid="host-trust-notice"]')?.textContent?.replace(/\s+/g, ' ')).toContain(
      'trusted with the access of any work it runs, no matter whose it is',
    );
  });

  it('shows the token alone with agent access off', async () => {
    const el = await enrolled(false);

    expect(el.querySelector('[data-testid="host-token"]')?.textContent).toBe('example-token');
    expect(el.querySelector('[data-testid="host-trust-notice"]')).toBeNull();
  });
});
