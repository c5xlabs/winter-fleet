import { Component, provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { injectMeQuery } from './me.query';
import { enableCadenceApiCadencesCadenceIdEnablePost, listProjectsApiProjectsGet, meApiMeGet } from 'fleet/hub-api';
import {
  meResponse, settle, type RequestClientStub,
  stubError,
  stubHubClient,
} from 'fleet/testing';
import { provideAuthInterceptor } from './auth.interceptor';

@Component({ selector: 'app-test-empty', template: '' })
class Empty {}

@Component({ selector: 'app-test-reach', template: '' })
class ReachHost {
  readonly me = injectMeQuery();
}

describe('provideAuthInterceptor (issue #93)', () => {
  let stub: RequestClientStub;
  afterEach(() => {
    stub.restore();
    sessionStorage.clear();
  });

  it('routes to /login on a 401 response from any hub call', async () => {
    stub = stubHubClient({
      'GET /api/me': () => stubError(401, { detail: 'not authenticated' }),
    });

    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([
          { path: '', component: Empty },
          { path: 'login', component: Empty },
        ]),
        provideTanStackQuery(new QueryClient()),
        provideAuthInterceptor(),
      ],
    });
    const router = TestBed.inject(Router); // forces the environment injector (and its ENVIRONMENT_INITIALIZERs) to run
    await router.navigateByUrl('/');

    await meApiMeGet({ throwOnError: false });
    // `redirectToLogin` fires `router.navigateByUrl` without awaiting it — give the
    // navigation a couple of ticks to actually land.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(router.url).toBe('/login');
  });

  it.each(['permission-required', 'cadence-admission-refused'])('refreshes reach after %s and preserves the problem', async (reason) => {
    const problem = { type: `urn:blizzard:problem:${reason}`, detail: 'Access refused' };
    let revoked = false;
    stub = stubHubClient({
      'GET /api/me': () => meResponse({ permissions: revoked ? [] : ['fleet:view'] }),
      'GET /api/projects': () => stubError(403, problem),
      'POST /api/cadences/{cadence_id}/enable': () => stubError(403, problem),
    });
    const client = new QueryClient();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideTanStackQuery(client), provideAuthInterceptor()],
    });
    const fixture = TestBed.createComponent(ReachHost);
    await settle(fixture);
    expect(fixture.componentInstance.me.data()?.reach.tenant).toEqual(['fleet:view']);
    revoked = true;
    const result = reason === 'permission-required'
      ? await listProjectsApiProjectsGet({ throwOnError: false })
      : await enableCadenceApiCadencesCadenceIdEnablePost({ path: { cadence_id: 'cad_a' }, body: {}, throwOnError: false });
    expect(result.error).toEqual(problem);
    await settle(fixture);
    expect(fixture.componentInstance.me.data()?.reach.tenant).toEqual([]);
  });

  it('leaves a successful response untouched', async () => {
    stub = stubHubClient({
      'GET /api/me': () => ({
        user_id: 'u',
        username: 'u',
        display_name: 'u',
        role: 'contributor',
        permissions: [],
        tenants: [],
        hub_admin: false, public_url: null,
        assignable_roles: [],
        grants: [],
        reach: { tenant: [], projects: {} },
        sign_in: true,
      }),
    });

    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([
          { path: '', component: Empty },
          { path: 'login', component: Empty },
        ]),
        provideTanStackQuery(new QueryClient()),
        provideAuthInterceptor(),
      ],
    });
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/');

    const { data } = await meApiMeGet({ throwOnError: false });

    expect(data?.username).toBe('u');
    expect(router.url).toBe('/');
  });
});
