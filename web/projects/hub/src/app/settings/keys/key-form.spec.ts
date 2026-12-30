import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { KitSelect } from 'fleet/kit/select';
import { KeyForm } from './key-form';
import type { KeyChoices, KeyView, NewKey } from './keys.domain';

const choices: KeyChoices = {
  defaultDays: 30, longestDays: 90,
  grants: [{ kind: 'person', roleId: 'r', role: 'Reader', area: 'Winter', projectId: 'p' }],
  identities: [{ kind: 'identity', identityId: 'i', name: 'Nightly' }],
};

function render(replacing: KeyView | null = null) {
  const fixture = TestBed.createComponent(KeyForm);
  fixture.componentRef.setInput('choices', choices);
  fixture.componentRef.setInput('replacing', replacing);
  const submitted: NewKey[] = [];
  fixture.componentInstance.submitted.subscribe(key => submitted.push(key));
  fixture.detectChanges();
  const root: HTMLElement = fixture.nativeElement;
  const select = fixture.debugElement.query(By.directive(KitSelect)).injector.get(KitSelect);
  const submit = root.querySelector<HTMLButtonElement>('[data-testid="key-submit"]')!;
  function fill(id: string, value: string) {
    const input = root.querySelector<HTMLInputElement>(`[data-testid="${id}"]`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }
  return { fixture, submitted, select, submit, fill };
}

describe('KeyForm', () => {
  it('offers exactly the supplied grants and identities and bounds the lifetime', () => {
    const { select, fill, submit, submitted } = render();
    expect(select.options().map(option => option.label)).toEqual(['Reader · Winter', 'Identity: Nightly']);
    select.value.set(select.options()[1].value);
    fill('key-name', ' Nightly ');
    for (const invalid of ['0', '2.5', '91']) {
      fill('key-days', invalid);
      expect(submit.disabled).toBe(true);
    }
    fill('key-days', '90');
    submit.click();
    expect(submitted).toEqual([{ name: 'Nightly', actsAs: choices.identities[0], expiresInDays: 90, replaces: null }]);
  });

  it('preserves edits across refreshes and blocks submission if the hub withdraws the selection', () => {
    const { fixture, submit, submitted, select, fill } = render({
      id: 'old', name: 'Monitor', hint: '1234', person: 'Sam', actsAs: choices.grants[0],
      state: 'live', createdAt: '2026-01-01', expiresAt: '2026-02-01', lastUsedAt: null,
    });
    submit.click();
    expect(submitted).toEqual([{ name: 'Monitor', actsAs: choices.grants[0], expiresInDays: 30, replaces: 'old' }]);
    select.value.set(select.options()[1].value);
    fill('key-days', '14');
    fixture.componentRef.setInput('choices', {
      ...choices, defaultDays: 60, grants: [...choices.grants, { ...choices.grants[0], roleId: 'new' }],
    });
    fixture.detectChanges();
    submit.click();
    expect(submitted[1]).toEqual({ name: 'Monitor', actsAs: choices.identities[0], expiresInDays: 14, replaces: 'old' });
    fixture.componentRef.setInput('choices', { ...choices, identities: [] });
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
  });
});
