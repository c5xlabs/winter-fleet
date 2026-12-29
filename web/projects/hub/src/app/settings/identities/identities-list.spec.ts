import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { GrantLabel } from '../grant-label';
import { identity } from './identities.builders';
import { IdentitiesList } from './identities-list';

describe('IdentitiesList', () => {
  it('shows the shared grant and what acts as the identity, withholding refused actions', () => {
    TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection()] });
    const fixture = TestBed.createComponent(IdentitiesList);
    fixture.componentRef.setInput('rows', [identity({ users: ['Key: Nightly'], assignable: [], revocable: false })]);
    fixture.componentRef.setInput('roles', []);
    fixture.componentRef.setInput('areas', []);
    fixture.detectChanges();
    const grant = fixture.debugElement.query(By.directive(GrantLabel)).injector.get(GrantLabel);
    expect([grant.role(), grant.area()]).toEqual(['Contributor', 'Winter']);
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('Key: Nightly');
    expect(root.querySelector('[data-testid="identity-remove"], [data-testid="identity-edit"]')).toBeNull();
  });
});
