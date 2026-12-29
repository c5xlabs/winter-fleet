import { provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query-experimental';
import type { InAppLink } from 'fleet/shell';
import {
  configChangesPage,
  credentialSummary,
  forgeDetail,
  OPERATOR_ME_RESPONSE,
  projectView,
  type RequestClientStub,
  repositoryLinkView,
  repositorySummary,
  secretView,
  settle,
  sourceLinkView,
  stubHubClient,
  workSourceSummary,
} from 'fleet/testing';

import { hubConfigChangesKey, hubConfigListKey, hubMeKey, hubProjectsKey } from '../core/query-keys';
import { ProjectLens, lensLink } from '../core/project-lens';
import { SETUP_SECTIONS } from '../core/sections.model';
import { SetupShell } from './setup-shell';

const PROJECTS = {
  projects: [
    projectView({ project_id: 'proj_b', slug: 'blizzard', name: 'Blizzard', description: '', revision: 1, created_at: '' }),
    projectView({ project_id: 'proj_w', slug: 'winter', name: 'Winter', description: '', revision: 1, created_at: '' }),
  ],
};
const SOURCES = {
  sources: [
    workSourceSummary({ name: 'hub', slug: 'hub', work_source_id: null, built_in: true }),
    workSourceSummary({ name: 'jira', slug: 'jira', work_source_id: 'wsrc_j' }),
    workSourceSummary({ name: 'gh', slug: 'gh', work_source_id: 'wsrc_g' }),
    workSourceSummary({ name: 'Unlinked', slug: 'other', work_source_id: 'wsrc_other' }),
  ],
};
const REPOSITORIES = {
  repositories: [
    repositorySummary({ name: 'core', slug: 'core', repository_id: 'repo_c' }),
    repositorySummary({ name: 'web', slug: 'web', repository_id: 'repo_w' }),
    repositorySummary({ name: 'Unlinked', slug: 'other', repository_id: 'repo_other' }),
  ],
};
const SECRETS = [secretView({ name: 'gh-token' })];
const URGENCY = { urgency_id: 'u_standard', name: 'Standard', slug: 'standard', default: true, retired: false, color: 'gray', emoji: null, icon: null, created_at: '2026-01-01T00:00:00Z', created_by: 'operator', open_chunks: 0, place: 1, revision: 1, retire_refusal: 'is_default' as const };

function lensOn(slug: string | null) {
  return {
    slug: signal(slug).asReadonly(),
    lensed: signal(slug !== null).asReadonly(),
    link: (link: InAppLink) => lensLink(link, slug),
  };
}

describe('SetupShell', () => {
  let stub: RequestClientStub;
  afterEach(() => stub?.restore());

  async function open(slug: string | null, permissions: typeof OPERATOR_ME_RESPONSE.permissions, total?: number, overrides: Parameters<typeof stubHubClient>[0] = {}) {
    stub = stubHubClient({
      'GET /api/me': () => {
        const tenants = OPERATOR_ME_RESPONSE.tenants.map((tenant) => ({ ...tenant, permissions }));
        return { ...OPERATOR_ME_RESPONSE, permissions, tenants, reach: { tenant: permissions, projects: { proj_w: ['fleet:view'] } } };
      },
      'GET /api/projects': () => PROJECTS,
      'GET /api/work-sources': () => SOURCES,
      'GET /api/repositories': () => REPOSITORIES,
      'GET /api/secrets': () => SECRETS,
      'GET /api/forges': () => ({ forges: [forgeDetail()] }),
      'GET /api/urgencies': () => ({
        urgencies: [URGENCY, { ...URGENCY, urgency_id: 'u_high', slug: 'high' }, { ...URGENCY, urgency_id: 'u_retired', slug: 'retired', retired: true }],
      }),
      'GET /api/credentials': () => ({ credentials: [credentialSummary(), credentialSummary({ credential_id: 'cred_b' })], bindings: [], forge_bindings: [] }),
      'GET /api/config/changes': () => configChangesPage({ total: total ?? (slug === null ? 42 : 7) }),
      'GET /api/projects/{project}/source-links': () => ({
        source_links: [
          sourceLinkView({ project_id: 'proj_w', name: 'hub', slug: 'hub', built_in: true, revision: null }),
          sourceLinkView({ project_id: 'proj_w', name: 'wsrc_j', slug: 'jira' }),
          sourceLinkView({ project_id: 'proj_w', name: 'wsrc_g', slug: 'gh' }),
          sourceLinkView({ project_id: 'proj_w', name: 'wsrc_other', slug: 'other', linked: false }),
          sourceLinkView({ project_id: 'proj_w', name: 'wsrc_retired', slug: 'retired' }),
        ],
      }),
      'GET /api/projects/{project}/repository-links': () => ({
        repository_links: [
          repositoryLinkView({ project_id: 'proj_w', name: 'core', repository_id: 'repo_c' }),
          repositoryLinkView({ project_id: 'proj_w', name: 'web', repository_id: 'repo_w' }),
          repositoryLinkView({ project_id: 'proj_w', name: 'Unlinked', repository_id: 'repo_other', linked: false }),
          repositoryLinkView({ project_id: 'proj_w', name: 'Retired', repository_id: 'repo_retired' }),
        ],
      }),
      ...overrides,
    });
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideTanStackQuery(new QueryClient({ defaultOptions: { queries: { retry: false } } })),
        provideRouter([{ path: 'setup', component: SetupShell }]),
        { provide: ProjectLens, useValue: lensOn(slug) },
      ],
    });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/setup');
    await settle(harness.fixture);
    return harness.routeNativeElement as HTMLElement;
  }

  const count = (el: HTMLElement, tab: string) =>
    el.querySelector(`[data-testid="setup-tab-${tab}"] .cnt`)?.textContent?.trim() ?? null;

  it('counts only reachable projects while the tenant list refreshes', async () => {
    let release!: (value: typeof PROJECTS) => void;
    const held = new Promise<typeof PROJECTS>(resolve => { release = resolve; });
    let narrowed = false;
    const el = await open(null, OPERATOR_ME_RESPONSE.permissions, undefined, { 'GET /api/projects': () => narrowed ? held : PROJECTS });
    expect(count(el, 'projects')).toBe('2');
    narrowed = true;
    const client = TestBed.inject(QueryClient);
    const filter = { queryKey: hubProjectsKey, exact: true };
    const refresh = client.invalidateQueries(filter);
    client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { proj_w: ['fleet:view'] } } });
    try {
      await expect.poll(() => count(el, 'projects')).toBe('1');
      expect(client.isFetching(filter)).toBe(1);
    } finally {
      release({ projects: [PROJECTS.projects[1]] });
      await refresh;
    }
    expect(count(el, 'projects')).toBe('1');
  });

  it('withholds source, repository and change totals until narrower reads return', async () => {
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    let narrowed = false;
    const el = await open(null, OPERATOR_ME_RESPONSE.permissions, undefined, {
      'GET /api/work-sources': async () => {
        if (!narrowed) return SOURCES;
        await held;
        return { sources: SOURCES.sources.slice(0, 2) };
      },
      'GET /api/repositories': async () => {
        if (!narrowed) return REPOSITORIES;
        await held;
        return { repositories: REPOSITORIES.repositories.slice(0, 1) };
      },
      'GET /api/config/changes': async () => {
        if (!narrowed) return configChangesPage({ total: 42 });
        await held;
        return configChangesPage({ total: 5 });
      },
    });
    const totals = () => ['projects', 'work-sources', 'repositories', 'changes'].map(tab => count(el, tab));
    expect(totals()).toEqual(['2', '4', '3', '42']);
    narrowed = true;
    const client = TestBed.inject(QueryClient);
    const keys = [hubConfigListKey('work-sources', false), hubConfigListKey('repositories', false), hubConfigChangesKey];
    const refresh = Promise.all(keys.map(queryKey => client.invalidateQueries({ queryKey })));
    client.setQueryData(hubMeKey, { ...OPERATOR_ME_RESPONSE, permissions: [], reach: { tenant: [], projects: { proj_w: ['fleet:view'] } } });
    try {
      await expect.poll(totals).toEqual(['1', null, null, null]);
      for (const queryKey of keys) expect(client.isFetching({ queryKey })).toBe(1);
    } finally {
      release();
      await refresh;
    }
    await expect.poll(totals).toEqual(['1', '2', '1', '5']);
  });

  it('omits tenant-only tabs and their reads for a project grant', async () => {
    const el = await open('winter', []);
    expect(el.querySelector('[data-testid="setup-tab-projects"]')).toBeTruthy();
    for (const key of ['forges', 'credentials', 'secrets']) {
      expect(el.querySelector(`[data-testid="setup-tab-${key}"]`)).toBeNull();
      expect(stub.forRoute(`/api/${key}`)).toHaveLength(0);
    }
  });

  it('renders one tab per Setup section, in order, and no Settings sections', async () => {
    const el = await open(null, [...OPERATOR_ME_RESPONSE.permissions, 'user:manage']);
    const tabs = [...el.querySelectorAll<HTMLElement>('[data-testid="setup-subnav"] [data-testid^="setup-tab-"]')];
    expect(tabs.map((tab) => tab.dataset['testid'])).toEqual(SETUP_SECTIONS.map((section) => `setup-tab-${section.key}`));
    expect(tabs.map((tab) => tab.textContent?.replace(/\d+/g, '').trim())).toEqual(SETUP_SECTIONS.map((section) => section.label));
    expect(tabs.map((tab) => tab.getAttribute('href'))).toEqual(SETUP_SECTIONS.map((section) => section.path));
    expect(el.querySelector('[data-testid="setup-tab-members"]')).toBeNull();
    expect(el.querySelector('[data-testid="setup-tab-hub-settings"]')).toBeNull();
  });

  it('counts what each tab holds, live urgencies only and Changes by the log\'s total', async () => {
    const el = await open(null, [...OPERATOR_ME_RESPONSE.permissions, 'user:manage']);
    expect(count(el, 'projects')).toBe('2');
    expect(count(el, 'work-sources')).toBe('4');
    expect(count(el, 'repositories')).toBe('3');
    expect(count(el, 'forges')).toBe('1');
    expect(count(el, 'credentials')).toBe('2');
    expect(count(el, 'secrets')).toBe('1');
    expect(count(el, 'urgencies')).toBe('2');
    expect(count(el, 'changes')).toBe('42');
  });

  it('shows a zero Changes total once the server answers', async () => {
    const el = await open(null, OPERATOR_ME_RESPONSE.permissions, 0);
    expect(count(el, 'changes')).toBe('0');
  });

  it('counts what the lensed project links', async () => {
    const el = await open(
      'winter',
      OPERATOR_ME_RESPONSE.permissions.filter((permission) => permission !== 'user:manage'),
    );
    expect(count(el, 'work-sources')).toBe('3');
    expect(count(el, 'repositories')).toBe('2');
    expect(new URLSearchParams(stub.forRoute('/api/work-sources')[0].search).get('include_retired')).toBe('false');
    expect(new URLSearchParams(stub.forRoute('/api/repositories')[0].search).get('include_retired')).toBe('false');
    expect(count(el, 'projects')).toBe('2');
    expect(count(el, 'changes')).toBe('7');
  });
});
