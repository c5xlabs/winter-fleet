import { TestBed } from '@angular/core/testing';
import { GrantLabel } from './grant-label';

describe('GrantLabel', () => {
  it('keeps the area visible when a role is held in different projects', () => {
    const fixture = TestBed.createComponent(GrantLabel);
    fixture.componentRef.setInput('role', 'contributor');
    fixture.componentRef.setInput('area', 'winter');
    fixture.detectChanges();
    const label = fixture.nativeElement as HTMLElement;
    expect(label.textContent?.trim()).toBe('contributor · winter');
    fixture.componentRef.setInput('area', 'blizzard');
    fixture.detectChanges();
    expect(label.textContent?.trim()).toBe('contributor · blizzard');
  });
});
