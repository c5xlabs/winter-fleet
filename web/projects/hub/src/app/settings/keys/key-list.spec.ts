import { TestBed } from '@angular/core/testing';
import { KeyList } from './key-list';
import type { KeyView } from './keys.domain';

const key: KeyView = {
  id: 'one', name: 'Build', person: 'Sam', hint: '1234', state: 'expiring-soon',
  actsAs: { kind: 'identity', identityId: 'bot', name: 'Builder' },
  createdAt: '2026-01-01T00:00:00Z', expiresAt: '2026-01-11T00:00:00Z', lastUsedAt: null,
};

describe('KeyList', () => {
  it('shows the hub’s expiry warning and only allows actions on the active key', () => {
    const fixture = TestBed.createComponent(KeyList);
    fixture.componentRef.setInput('keys', [key, { ...key, id: 'two', state: 'ended' }]);
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('Expiring soon');
    expect(root.textContent).toContain('Ended');
    expect(root.querySelectorAll('button')).toHaveLength(2);
    const replaced: KeyView[] = [];
    fixture.componentInstance.replace.subscribe(row => replaced.push(row));
    root.querySelector<HTMLButtonElement>('[data-testid="key-replace"]')!.click();
    expect(replaced).toEqual([key]);
  });

  it('shows the owner and last use in the tenant list, with revoke only', () => {
    const fixture = TestBed.createComponent(KeyList);
    fixture.componentRef.setInput('tenant', true);
    fixture.componentRef.setInput('keys', [key]);
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('Sam');
    expect(root.textContent).toMatch(/Last used:\s+Never/);
    expect(root.querySelectorAll('button')).toHaveLength(1);
    const revoked: KeyView[] = [];
    fixture.componentInstance.revoke.subscribe(row => revoked.push(row));
    root.querySelector<HTMLButtonElement>('[data-testid="key-revoke"]')!.click();
    expect(revoked).toEqual([key]);
  });
});
