import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import { chunkCountsView, configChangesPage, OPERATOR_ME_RESPONSE, stubHubClient } from 'fleet/testing';
import { hubChunkCountsKey, hubMeKey, hubProjectKey } from '../../core/query-keys';
import { ProjectLens } from '../../core/project-lens';
import { ProjectDetail } from './project-detail';

describe('Project overview reach', () => {
  it.each(['blizzard', 'winter'])('checks the mounted %s record before replacement reads return', async slug => {
    const id = `proj_${slug}`;
    const name = slug === 'winter' ? 'Winter' : 'Blizzard';
    let hold = false;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    const stub = stubHubClient({
      'GET /api/me': () => OPERATOR_ME_RESPONSE,
      'GET /api/projects/{project}': async () => {
        if (hold) await pending;
        return { project_id: id, slug, name, description: '', color: 'teal', revision: 3, created_at: '2026-10-01T00:00:00Z' };
      },
      'GET /api/chunk-counts': async () => {
        if (hold) await pending;
        return chunkCountsView({ done_since: 937 });
      },
      'GET /api/projects/{project}/source-links': () => ({ source_links: [] }),
      'GET /api/projects/{project}/repository-links': () => ({ repository_links: [] }),
      'GET /api/work-sources': () => ({ sources: [] }),
      'GET /api/repositories': () => ({ repositories: [] }),
      'GET /api/runners': () => ({ runners: [] }),
      'GET /api/config/changes': () => configChangesPage({ changes: [] }),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    TestBed.configureTestingModule({ providers: [
      provideZonelessChangeDetection(), provideTanStackQuery(client),
      provideRouter([{ path: 'setup/projects/:key', component: ProjectDetail }]),
      { provide: ProjectLens, useValue: { slug: () => null, link: (path: string) => path } },
    ] });
    try {
      const url = `/setup/projects/${id}`;
      const harness = await RouterTestingHarness.create(url);
      const overview = () => {
        harness.detectChanges();
        const text = harness.routeNativeElement?.textContent ?? '';
        return [text.includes(name), text.includes('937 done today')];
      };
      await expect.poll(overview).toEqual([true, true]);
      const served = () => !!harness.routeNativeElement?.querySelector('[data-testid="admin-projects-served-by"]');
      expect(served()).toBe(true);
      hold = true;
      const keys = [hubProjectKey(id), hubChunkCountsKey];
      const refresh = Promise.all(keys.map(queryKey => client.invalidateQueries({ queryKey })));
      client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { proj_winter: ['fleet:view'] } } });
      await expect.poll(() => {
        harness.detectChanges();
        return served();
      }).toBe(false);
      const visible = slug === 'winter';
      await expect.poll(overview).toEqual([visible, visible]);
      expect(TestBed.inject(Router).url).toBe(url);
      expect(client.isFetching({ queryKey: hubProjectKey(id), exact: true })).toBe(1);
      expect(client.isFetching({ queryKey: hubChunkCountsKey })).toBe(1);
      release();
      await refresh;
      expect(overview()).toEqual([visible, visible]);
    } finally {
      release();
      stub.restore();
    }
  });
});
