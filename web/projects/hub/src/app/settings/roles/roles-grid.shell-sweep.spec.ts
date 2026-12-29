import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { page } from 'vitest/browser';
import { RolesGrid } from './roles-grid';
import { manyRoles, verbs } from './roles.builders';

describe('Roles grid', () => {
  const cases = [1280, 390, 320].flatMap(width => ['dark', 'light'].map(theme => ({ width, theme })));
  it.each(cases)('keeps permission labels visible through the final role at $width in $theme', async ({ width, theme }) => {
    await page.viewport(width, 800);
    TestBed.configureTestingModule({ imports: [RolesGrid], providers: [provideZonelessChangeDetection()] });
    const fixture = TestBed.createComponent(RolesGrid);
    fixture.componentRef.setInput('state', 'ready');
    fixture.componentRef.setInput('roles', manyRoles());
    fixture.componentRef.setInput('verbs', verbs);
    fixture.componentRef.setInput('manager', true);
    const root = fixture.nativeElement as HTMLElement;
    // Exercise the board tokens and their light-surface counterparts without changing the app-wide palette.
    root.style.colorScheme = theme;
    if (theme === 'light') {
      root.style.setProperty('--surface-resting', 'Canvas');
      for (const role of ['--c-body', '--c-name', '--c-meta']) root.style.setProperty(role, 'CanvasText');
    }
    document.body.appendChild(root);
    await fixture.whenStable();
    const grid = root.querySelector<HTMLElement>('[data-testid="roles-grid"]')!;
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
    expect(root.scrollWidth).toBeLessThanOrEqual(root.clientWidth);
    expect(grid.scrollWidth).toBeGreaterThan(grid.clientWidth);
    grid.scrollLeft = grid.scrollWidth;
    await new Promise(resolve => requestAnimationFrame(resolve));
    const header = grid.querySelector('tbody th')!;
    const style = getComputedStyle(header);
    expect(style.backgroundColor).not.toBe('rgba(0, 0, 0, 0)');
    expect(style.color).not.toBe(style.backgroundColor);
    expect(getComputedStyle(header.querySelector('span')!).color).not.toBe(style.backgroundColor);
    const label = header.getBoundingClientRect();
    const last = grid.querySelector('tbody td:last-child input')!.getBoundingClientRect();
    expect(label.left).toBeGreaterThanOrEqual(0);
    expect(last.left).toBeGreaterThan(label.right);
    expect(last.right).toBeLessThanOrEqual(width);
  });
});
