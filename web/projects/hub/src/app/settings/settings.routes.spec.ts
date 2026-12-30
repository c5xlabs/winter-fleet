import { Component, provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { provideFlags } from 'fleet/shell';
import { type RequestClientStub, meResponse, meTenant, stubHubClient } from 'fleet/testing';
import { hubFlagsRead } from '../core/flags.query';
import { provideProjectLens } from '../core/project-lens';
import { SETTINGS_ROUTES } from './settings.routes';

@Component({ selector: 'app-route-target', template: '' })
class Target {}

describe('access settings deep links', () => {
  let stub: RequestClientStub;
  afterEach(() => stub.restore());

  async function open(path: string, enabled: boolean, manager: boolean | 'project') {
    const permissions: ReturnType<typeof meResponse>['permissions'] = manager ? ['user:manage'] : ['fleet:view'];
    stub = stubHubClient({
      'GET /api/flags': () => ({ flags: { 'project-access': path !== 'keys' && enabled, 'access-keys': path === 'keys' && enabled }, overridden: [] }),
      'GET /api/me': () => meResponse({
        permissions, tenants: [meTenant({ permissions })],
        reach: manager === 'project' ? { tenant: [], projects: { core: ['user:manage'] } } : { tenant: permissions, projects: {} },
      }),
    });
    const children = SETTINGS_ROUTES[0].children!.map(({ path, canActivate }) => ({ path, canActivate, component: Target }));
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(), provideProjectLens(), provideFlags(hubFlagsRead),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideRouter([{ path: 'settings', children }, { path: '', component: Target }]),
      ],
    });
    const router = TestBed.inject(Router);
    await router.navigateByUrl(`/settings/${path}`);
    return router.url;
  }

  it('denies Keys to a project manager who can reach Roles', async () => {
    expect(await open('keys', true, 'project')).toBe('/settings/account');
  });

  it('allows project managers to inspect Roles', async () => {
    expect(await open('roles', true, 'project')).toBe('/settings/roles');
  });

  for (const path of ['roles', 'identities', 'keys']) {
    it(`hides ${path} even from managers with the flag off`, async () => {
      expect(await open(path, false, true)).toBe('/');
    });
    it(`opens ${path} for managers with the flag on`, async () => {
      expect(await open(path, true, true)).toBe(`/settings/${path}`);
    });
    it(`keeps viewers out of ${path}`, async () => {
      expect(await open(path, true, false)).toBe('/settings/account');
    });
  }
});
