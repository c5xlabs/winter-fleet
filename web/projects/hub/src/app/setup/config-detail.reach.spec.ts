import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { ViewportService } from 'fleet/viewport';
import { configChangeView, configChangesPage, operatorWithPermissions, OPERATOR_ME_RESPONSE, repositorySummary, stubError, stubHubClient, workSourceSummary } from 'fleet/testing';
import { hubConfigHistoryKey, hubConfigRecordKey, hubMeKey } from '../core/query-keys';
import { RepositoryDetail } from './repositories/repository-detail';
import { WorkSourceDetail } from './work-sources/work-source-detail';

describe('Setup record reach', () => {
  function configure() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    TestBed.configureTestingModule({ providers: [
      provideZonelessChangeDetection(), provideTanStackQuery(client),
      provideRouter([{ path: 'setup/work-sources/:key', component: WorkSourceDetail }, { path: 'setup/repositories/:key', component: RepositoryDetail }]),
    ] });
    return client;
  }

  it.each(['work-sources', 'repositories'])('withholds tenant history on a retained %s Overview', async noun => {
    let narrowed = false;
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    // Deliver the retained record after the new observer's fetching notification.
    const reply = <T>(record: T) => new Promise<T>(resolve => setTimeout(() => resolve(record), 0));
    const kind = noun === 'repositories' ? 'repository' : 'work_source';
    const stub = stubHubClient({
      'GET /api/me': () => OPERATOR_ME_RESPONSE,
      'GET /api/work-sources/{source}': () => reply(workSourceSummary({ work_source_id: 'shared', name: 'Shared tracker', slug: 'shared' })),
      'GET /api/repositories/{repository}': () => reply(repositorySummary({ repository_id: 'shared', name: 'Shared repository', slug: 'shared' })),
      'GET /api/config/changes': async () => {
        if (!narrowed) return configChangesPage({ changes: [configChangeView({ record_kind: kind, record_key: 'shared', actor_name: 'Tenant editor' })] });
        await held;
        return configChangesPage({ changes: [] });
      },
      'GET /api/forges': () => ({ forges: [] }),
      'GET /api/credentials': () => ({ credentials: [], bindings: [], forge_bindings: [] }),
    });
    const client = configure();
    try {
      const harness = await RouterTestingHarness.create(`/setup/${noun}/shared`);
      const queryKey = hubConfigHistoryKey(kind, 'shared');
      const overview = () => {
        harness.detectChanges();
        const text = harness.routeNativeElement?.textContent ?? '';
        return [text.includes('Shared '), text.includes('Tenant editor'), client.isFetching({ queryKey })];
      };
      await expect.poll(overview).toEqual([true, true, 0]);
      narrowed = true;
      const refresh = client.invalidateQueries({ queryKey });
      client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
      await expect.poll(overview).toEqual([true, false, 1]);
      release();
      await refresh;
      await expect.poll(overview).toEqual([true, false, 0]);
    } finally {
      release();
      stub.restore();
    }
  });

  it.each(['work-sources', 'repositories'])('hides revoked %s detail before the 404', async noun => {
    let narrowed = false;
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    const stub = stubHubClient({
      'GET /api/me': () => operatorWithPermissions([...OPERATOR_ME_RESPONSE.permissions, 'config:edit']),
      'GET /api/work-sources/{source}': async () => {
        if (!narrowed) return workSourceSummary({ work_source_id: 'private', name: 'Private tracker', slug: 'private' });
        await held;
        return stubError(404, { detail: 'not found' });
      },
      'GET /api/repositories/{repository}': async () => {
        if (!narrowed) return repositorySummary({ repository_id: 'private', name: 'Private repository', slug: 'private' });
        await held;
        return stubError(404, { detail: 'not found' });
      },
      'GET /api/config/changes': () => configChangesPage({ changes: [] }),
      'GET /api/forges': () => ({ forges: [] }),
      'GET /api/credentials': () => ({ credentials: [], bindings: [], forge_bindings: [] }),
    });
    const client = configure();
    try {
      TestBed.inject(ViewportService).setOverride('desktop');
      const harness = await RouterTestingHarness.create(`/setup/${noun}/private`);
      const text = () => {
        harness.detectChanges();
        return harness.routeNativeElement?.textContent;
      };
      await expect.poll(text).toContain('Private ');
      const edit = noun === 'repositories' ? 'admin-repository-edit' : 'admin-work-source-edit';
      harness.routeNativeElement!.querySelector<HTMLElement>(`[data-testid="${edit}"]`)!.click();
      const field = () => {
        harness.detectChanges();
        return document.querySelector<HTMLInputElement>(`[data-testid="${edit}-field-name"]`)?.value;
      };
      await expect.poll(field).toContain('Private ');
      narrowed = true;
      const queryKey = hubConfigRecordKey(noun, 'private');
      const refresh = client.invalidateQueries({ queryKey });
      client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { winter: ['fleet:view'] } } });
      await expect.poll(text).not.toContain('Private ');
      const during = field();
      expect(client.isFetching({ queryKey })).toBe(1);
      release();
      await refresh;
      await expect.poll(() => client.isFetching({ queryKey })).toBe(0);
      expect(text()).not.toContain('Private ');
      expect([during, field()]).toEqual([undefined, undefined]);
    } finally {
      release();
      stub.restore();
    }
  });
});
