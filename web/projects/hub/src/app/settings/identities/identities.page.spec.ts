import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { OPERATOR_ME_RESPONSE, settle, stubError, stubHubClient } from 'fleet/testing';
import { IdentitiesPage } from './identities.page';

const reads = {
  'GET /api/me': () => OPERATOR_ME_RESPONSE,
  'GET /api/roles/projects': () => [],
  'GET /api/roles': () => [],
};

describe('IdentitiesPage', () => {
  it('removes only after confirmation and refreshes the listing', async () => {
    let removed = false;
    const stub = stubHubClient({
      ...reads,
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

  it('keeps sibling removals independent and names every use on a late refusal', async () => {
    let release!: () => void;
    const blocked = new Promise<void>(resolve => { release = resolve; });
    let rows = ['Release helper', 'Other helper'].map(name => ({
      name, identity_id: name.split(' ')[0], used_by: [], usable: false,
      grant: {
        role: { role_id: 'r1', name: 'Guest' }, area: { kind: 'tenant' as const },
        revocable: true, assignable_role_ids: [],
      },
    }));
    const stub = stubHubClient({
      ...reads,
      'GET /api/identities': () => rows,
      'DELETE /api/identities/{identity_id}': async (_, { identity_id }) => {
        if (identity_id === 'Release') {
          await blocked;
          return stubError(409, {
            type: 'urn:blizzard:problem:identity-in-use', detail: 'In use',
            users: [{ kind: 'key', id: 'a', name: 'Build' }, { kind: 'key', id: 'b', name: 'Deploy' }],
          });
        }
        rows = rows.filter(row => row.identity_id !== identity_id);
        return undefined;
      },
    });
    try {
      TestBed.configureTestingModule({
        providers: [provideZonelessChangeDetection(), provideTanStackQuery(new QueryClient())],
      });
      const fixture = TestBed.createComponent(IdentitiesPage);
      await settle(fixture);
      const root: HTMLElement = fixture.nativeElement;
      const button = (id: string) => root.querySelector<HTMLButtonElement>(
        `[data-identity-id="${id}"] [data-testid="identity-remove"]`,
      )!;
      const remove = async (id: string) => {
        button(id).click();
        const confirm = () => document.querySelector<HTMLElement>('[data-testid="identity-remove-dialog-confirm"]');
        await vi.waitFor(() => {
          fixture.detectChanges();
          expect(confirm()).not.toBeNull();
        });
        confirm()!.click();
        fixture.detectChanges();
      };
      await remove('Release');
      await vi.waitFor(() => expect(button('Release').disabled).toBe(true));
      await remove('Other');
      await vi.waitFor(() => {
        fixture.detectChanges();
        expect(root.textContent).not.toContain('Other helper');
      });
      expect(button('Release').disabled).toBe(true);
      release();
      await settle(fixture);
      expect(root.textContent).toContain('Still used by key: Build, key: Deploy.');
      expect(root.querySelector('[data-testid="identity-row"]')?.textContent).toContain('Release helper');
      expect(button('Release').disabled).toBe(false);
    } finally {
      release();
      stub.restore();
    }
  });
});
