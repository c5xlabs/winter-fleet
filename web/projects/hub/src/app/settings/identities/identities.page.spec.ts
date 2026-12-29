import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { OPERATOR_ME_RESPONSE, settle, stubHubClient } from 'fleet/testing';
import { IdentitiesPage } from './identities.page';

describe('IdentitiesPage', () => {
  it('removes only after confirmation and refreshes the listing', async () => {
    let removed = false;
    const stub = stubHubClient({
      'GET /api/me': () => OPERATOR_ME_RESPONSE,
      'GET /api/projects': () => ({ projects: [] }),
      'GET /api/roles': () => [],
      'GET /api/identities': () => removed ? [] : [{
        name: 'Release helper', identity_id: 'id_1', used_by: [], usable: false,
        grant: {
          role: { role_id: 'r1', name: 'Guest' }, area: { kind: 'tenant' },
          revocable: true, assignable_role_ids: [],
        },
      }],
      'DELETE /api/identities/{identity_id}': (_, { identity_id }) => {
        removed = identity_id === 'id_1';
      },
    });
    try {
      TestBed.configureTestingModule({
        providers: [provideZonelessChangeDetection(), provideTanStackQuery(new QueryClient())],
      });
      const fixture = TestBed.createComponent(IdentitiesPage);
      await settle(fixture);
      const root: HTMLElement = fixture.nativeElement;
      root.querySelector<HTMLElement>('[data-testid="identity-remove"]')!.click();
      await settle(fixture);
      expect(removed).toBe(false);
      document.querySelector<HTMLElement>('[data-testid="identity-remove-dialog-confirm"]')!.click();
      await settle(fixture);
      expect(removed).toBe(true);
      expect(root.textContent).toContain('No automation identities yet.');
    } finally {
      stub.restore();
    }
  });
});
